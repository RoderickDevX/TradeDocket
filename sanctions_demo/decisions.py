"""USTR读取委员会回应后建议的单角色练习，不提交正式政策状态。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from .agents import AgentOutputError, demand, save_json
from .case_data import load_case, actor_packet, fingerprint
from .recommendations import (load_recommendation_context, validate_recommendation_output,
                              recommendation_reference_ids, relevant_response_ids)
from .model import DeepSeekClient, ModelError

ROOT = Path(__file__).resolve().parent.parent
RECOMMENDATION_TRIAL = 'committee_recommendation_trial_20261009_171428_965590'
OUTCOMES = ('retain', 'delete', 'needs_more_info')
SYSTEM_PROMPT = '''你扮演301教学演示中的美国贸易代表办公室USTR，不代表真实政府。
本次单角色练习读取企业初次意见、八题模拟回应及委员会回应后建议；这些不是已经完成的真实听证或已核实新材料。
逐产品自主选择retain（模拟保留）、delete（模拟删除）或needs_more_info（继续待补充），不预设方向。
委员会只能建议，USTR本次作模拟处置判断；可以采纳或偏离委员会建议，必须逐项解释理由。任务完成不等于三个产品都已作最终保留或删除决定。
分别考察调查目标与政策有效性、美国国内成本与替代来源、证据强弱；企业请求不自动成为决定，缺少量化资料也不自动意味着必须保留、删除或暂缓。
可靠定性材料也可能有证据价值；本轮回应仅澄清旧主张与缺口，没有新增核实材料。不得把回应或委员会推论升级成事实。
TCL与Best Buy有重合理由，也有生产及美国业务联系、零售及自有品牌等不同侧重。只对重合论据避免重复计证，不能把两家全部意见视为同一份证据。
车床没有本轮所选企业回应不等于历史没有意见或成本。F05仅支持程序，不证明技术与产业政策关联。F06是美方调查观点，不是中立裁决。
美国进口商在海关环节缴税的概括不能证明最终成本由谁承担。技术成熟、美国业务联系和短期转移困难不直接证明关税无效或改变中国原产地规则。
引用编号必须来自可见输入。每项evidence_ids必须写入对应C_REC_税目编号，有对应企业回应的税目还须写入至少一个相关R_编号。
太阳能申请编码未核对，范围外待另行审查；不能加入三个产品、批准新增、虚构编码或混用201措施。
不能编造新证据、涨价或就业数量、历史结局、实施日或真实征收；保留仅指本次模拟继续保留额外25%提案，删除指建议税目从模拟提案删除，均不表示关税已经实施。
只生成模拟处置字段，不更新正式状态，不调用其他角色。按规定返回完整JSON，理由简洁但明确。'''


def load_decision_context(case):
    samples, responses, provenance = load_recommendation_context(case)
    folder = ROOT/'records'/RECOMMENDATION_TRIAL
    record = json.loads((folder/'record.json').read_text(encoding='utf-8'))
    demand(record['case_fingerprint'] == fingerprint(case) and record['status'] == 'validated'
           and record['generation_attempted'] is True, '委员会建议资料版本或生成状态不符')
    demand(record['condition'] == 'baseline' and record['response']['finish_reason'] == 'stop',
           '须使用完整的基准建议样例')
    content = record['response']['content']
    value = validate_recommendation_output(content, case, samples, responses)
    demand(json.loads((folder/'recommendation.json').read_text(encoding='utf-8')) == value,
           '委员会建议整理文件与原始返回不符')
    previous = json.loads((folder/'input_provenance.json').read_text(encoding='utf-8'))
    demand(set(previous) == set(provenance), '委员会建议来源范围与当前材料不符')
    for key, source in provenance.items():
        demand(previous[key]['response_content_sha256'] == source['response_content_sha256'],
               '委员会建议依据的企业或问题样例版本发生变化')
    context = {'kind': 'unverified_simulated_recommendation_after_responses',
               'enterprise_responses_available': True, 'new_verified_evidence_added': False,
               'product_recommendations': [{'id': 'C_REC_'+p['hts'], **deepcopy(p)}
                                           for p in value['product_recommendations']],
               'cross_company_evidence_note': {'id': 'C_REC_CROSS', 'text': value['cross_company_evidence_note']},
               'lathe_evidence_note': {'id': 'C_REC_LATHE', 'text': value['lathe_evidence_note']},
               'solar_addition_review': {'id': 'C_REC_SOLAR', **deepcopy(value['solar_addition_review'])}}
    provenance['committee_recommendation'] = {'record': str(folder/'record.json'),
        'response_id': record['response']['id'],
        'response_content_sha256': hashlib.sha256(content.encode()).hexdigest()}
    return samples, responses, context, provenance


def decision_example(case, responses, context):
    recommendations = {p['hts']: p['recommendation'] for p in context['product_recommendations']}
    return {'simulated': True, 'actor_id': 'ustr', 'action': 'assess_after_recommendation',
            'proposal_explanation': '填写三个税目、拟议额外25%及尚未实施的说明',
            'product_decisions': [{'hts': p['hts'], 'outcome': '选择retain、delete或needs_more_info',
                'committee_recommendation': recommendations[p['hts']],
                'relationship_to_committee': '选择adopts或departs',
                'committee_response': '填写采纳或偏离委员会的理由',
                'rationale': '填写本次处置判断与资料限度',
                'policy_effectiveness': '填写政策目标与有效性分析',
                'domestic_costs': '填写美国成本与替代分析',
                'evidence_quality': '填写主张、推论与证据价值的区分',
                'reviewed_response_ids': relevant_response_ids(p['hts'], responses),
                'evidence_ids': ['F02', 'C_REC_'+p['hts']]+relevant_response_ids(p['hts'], responses)[:1],
                'remaining_gaps': ['填写仍缺什么；已可判断时允许为空']}
                for p in case['products']],
            'source_quality_notes': [{'evidence_id': 'C_REC_CROSS', 'note': '填写来源性质或论证限度'}],
            'solar_addition_handling': {'hts': None, 'status': 'pending_separate_review',
                'reason': '填写范围外申请仍需核对的内容',
                'evidence_ids': ['C_REC_SOLAR', 'R_solarworld_CQ8']},
            'all_products_resolved': '三个outcome均不为needs_more_info时填true，否则false',
            'policy_state_changed': False}


def decision_reference_ids(case, samples, responses, context):
    refs = recommendation_reference_ids(case, samples, responses)
    refs.update(p['id'] for p in context['product_recommendations'])
    refs.update(context[k]['id'] for k in ('cross_company_evidence_note', 'lathe_evidence_note', 'solar_addition_review'))
    return refs


def build_decision_request(case, samples, responses, context):
    demand(context.get('enterprise_responses_available') is True and len(responses) == 8
           and context.get('kind') == 'unverified_simulated_recommendation_after_responses',
           '决定任务须使用企业回应及回应后委员会建议')
    packet = actor_packet(case, 'ustr')
    packet['task_status'] = '读取保存的回应与建议，作逐产品模拟判断；不提交正式政策'
    packet['demo_rules'][-1] = '本次仅USTR单角色练习，不调用其他角色，不更新正式状态。'
    task = {'instruction': '独立审查委员会建议与企业回应，逐产品选择处置并解释采纳或偏离理由。允许继续待补充，不为结束演示强行保留或删除。',
            'actor_packet': packet, 'enterprise_trial_samples': deepcopy(samples),
            'response_trial_samples': deepcopy(responses), 'committee_recommendation_context': deepcopy(context),
            'output_schema_example': decision_example(case, responses, context),
            'field_rules': [
                'simulated、actor_id、action、policy_state_changed使用示例固定值，product_decisions恰好三个已核对税目，字段不得增删。',
                'outcome由模型选择retain、delete或needs_more_info；committee_recommendation照输入原样。两者相同时relationship_to_committee为adopts，否则departs。committee_response必须解释理由。',
                'proposal_explanation及每个正文字段非空，reviewed_response_ids覆盖示例中的对应回应；车床为空。',
                'remaining_gaps为0至4个具体非空字符串；选择needs_more_info时必须有至少一项。',
                '每个evidence_ids为1至8个可见编号，须含自身C_REC_税目编号；电视另须至少一项R_tcl_CQ1、R_tcl_CQ2、R_best_buy_CQ3、R_best_buy_CQ4；超声另须R_mindray_CQ5或R_mindray_CQ6。',
                'source_quality_notes为1至4项，只含evidence_id与note，分析来源或委员会概括限度，不是新增材料。',
                'solar_addition_handling保持示例编码与状态，evidence_ids须含C_REC_SOLAR及至少一个R_solarworld_CQ7或R_solarworld_CQ8。',
                'all_products_resolved是布尔值，严格由三个outcome计算；任何一项needs_more_info则为false。不得生成实施日、已征税、政府投票、新增税目或税率变化字段。',
            ]}
    return {'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                         {'role': 'user', 'content': json.dumps(task, ensure_ascii=False, indent=2)}],
            'max_tokens': 3600, 'temperature': 0.2, 'response_format': {'type': 'json_object'},
            'thinking': {'type': 'disabled'}}


def validate_decision_output(content, case, samples, responses, context):
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        raise AgentOutputError('USTR处置返回不是有效JSON') from None
    example = decision_example(case, responses, context)
    demand(isinstance(value, dict) and set(value) == set(example), 'USTR处置字段未知或缺失')
    for field in ('simulated', 'policy_state_changed'):
        demand(value[field] is example[field], '模拟标记或状态权限不符')
    demand(value['actor_id'] == 'ustr' and value['action'] == example['action'], '身份或动作不符')
    refs = decision_reference_ids(case, samples, responses, context)
    def text(s): demand(isinstance(s, str) and s.strip(), '处置正文为空')
    def citations(cites):
        demand(isinstance(cites, list) and 1 <= len(cites) <= 8
               and all(isinstance(r, str) and r in refs for r in cites), '处置引用未知材料')
    text(value['proposal_explanation'])
    recommendations = {p['hts']: p['recommendation'] for p in context['product_recommendations']}
    items = value['product_decisions']
    demand(isinstance(items, list) and len(items) == 3, '须有三个产品处置')
    codes = []
    for item in items:
        demand(isinstance(item, dict) and set(item) == set(example['product_decisions'][0]), '产品处置结构不符')
        code = item['hts']
        demand(isinstance(code, str) and code in recommendations, '税目未核对或超出范围')
        codes.append(code)
        demand(isinstance(item['outcome'], str) and item['outcome'] in OUTCOMES, '未知处置选项')
        demand(item['committee_recommendation'] == recommendations[code], '改写委员会建议')
        relationship = 'adopts' if item['outcome'] == recommendations[code] else 'departs'
        demand(item['relationship_to_committee'] == relationship, '未准确标明采纳或偏离')
        for field in ('committee_response', 'rationale', 'policy_effectiveness', 'domestic_costs', 'evidence_quality'):
            text(item[field])
        expected = relevant_response_ids(code, responses)
        supplied = item['reviewed_response_ids']
        demand(isinstance(supplied, list) and all(isinstance(r, str) for r in supplied)
               and len(supplied) == len(expected) and set(supplied) == set(expected), '回应遗漏或跨产品引用')
        citations(item['evidence_ids'])
        demand('C_REC_'+code in item['evidence_ids'], '未引用自身委员会建议')
        demand(not expected or bool(set(expected) & set(item['evidence_ids'])), '未引用对应企业回应')
        gaps = item['remaining_gaps']
        demand(isinstance(gaps, list) and len(gaps) <= 4, '证据缺口超过四项或格式错误')
        demand(item['outcome'] != 'needs_more_info' or len(gaps) >= 1, '待补充却没有具体缺口')
        for gap in gaps: text(gap)
    demand(set(codes) == set(recommendations), '税目重复或遗漏')
    resolved = all(item['outcome'] != 'needs_more_info' for item in items)
    demand(value['all_products_resolved'] is resolved, '将未决产品误报为全部决定完成')
    notes = value['source_quality_notes']
    demand(isinstance(notes, list) and 1 <= len(notes) <= 4, '来源质量说明须1至4项')
    for note in notes:
        demand(isinstance(note, dict) and set(note) == {'evidence_id', 'note'}, '来源说明结构不符')
        demand(isinstance(note['evidence_id'], str) and note['evidence_id'] in refs, '来源说明引用未知材料')
        text(note['note'])
    solar = value['solar_addition_handling']
    demand(isinstance(solar, dict) and set(solar) == set(example['solar_addition_handling']), '太阳能处置结构不符')
    demand(solar['hts'] is None and solar['status'] == 'pending_separate_review', '太阳能编码或批准越权')
    text(solar['reason']); citations(solar['evidence_ids'])
    demand('C_REC_SOLAR' in solar['evidence_ids'] and bool({'R_solarworld_CQ7', 'R_solarworld_CQ8'} & set(solar['evidence_ids'])),
           '未引用太阳能建议及回应')
    return value


def render_decision(value, case):
    labels = {'retain': '模拟保留提案', 'delete': '模拟删除提案税目', 'needs_more_info': '继续待补充'}
    lines = ['# USTR：读取委员会建议后的模拟处置', '',
             '本次为已保存角色样例的单角色练习，不代表真实政府决定，不更新正式政策或开始征税。', '',
             '## 提案说明', '', value['proposal_explanation'], '']
    for item in value['product_decisions']:
        name = next(p['label'] for p in case['products'] if p['hts'] == item['hts'])
        lines.extend([f"## {name}（{item['hts']}）：{labels[item['outcome']]}", '', item['rationale'], '',
                      '**委员会原建议**：'+labels[item['committee_recommendation']], '',
                      '**与委员会的关系**：'+('采纳' if item['relationship_to_committee'] == 'adopts' else '偏离')+'。'+item['committee_response'], ''])
        for field, label in [('policy_effectiveness', '政策有效性'), ('domestic_costs', '国内成本与替代'), ('evidence_quality', '证据质量')]:
            lines.extend(['**'+label+'**：'+item[field], ''])
        lines.extend(['仍缺少：', '']+(['- '+s for s in item['remaining_gaps']] or ['模型未列出剩余缺口。'])+
                     ['', '已审阅回应：'+(', '.join(item['reviewed_response_ids']) or '本轮没有所选车床企业回应'),
                      '', '引用：'+', '.join(item['evidence_ids']), ''])
    lines.extend(['## 来源质量说明', '']+['- '+n['evidence_id']+'：'+n['note'] for n in value['source_quality_notes']])
    lines.extend(['', '## 太阳能新增申请：待另行审查', '', value['solar_addition_handling']['reason'], '',
                  '引用：'+', '.join(value['solar_addition_handling']['evidence_ids']), '',
                  '## 本次处置状态', '', '三个产品'+('均已作保留或删除的模拟判断。' if value['all_products_resolved'] else '尚未全部作保留或删除的模拟判断，仍有待补充产品。'),
                  '', '本次输出仅保存为练习；正式状态、提案税率及征税状态未改变。'])
    return '\n'.join(lines)+'\n'


def run_decision(config):
    case = load_case(); samples, responses, context, provenance = load_decision_context(case)
    request = dict(model=config.model, **build_decision_request(case, samples, responses, context))
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    out = ROOT/'records'/('ustr_decision_trial_'+now.strftime('%Y%m%d_%H%M%S_%f')); out.mkdir(parents=True)
    save_json(out/'request.json', request); save_json(out/'input_provenance.json', provenance)
    (out/'完整输入.md').write_text('# USTR处置真实调用：完整输入\n\n'+'\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n', encoding='utf-8')
    record = {'stage': '第三开发阶段 USTR回应后模拟处置单角色试跑', 'actor_id': 'ustr',
              'time': now.isoformat(timespec='seconds'), 'case_fingerprint': fingerprint(case),
              'configuration': config.public(), 'status': 'prepared', 'generation_attempted': False,
              'model_calls_attempted': 0, 'policy_state_changed': False, 'workflow_started': False,
              'enterprise_responses_available': True, 'committee_recommendations_available': True,
              'new_verified_evidence_added': False, 'outcome_options': list(OUTCOMES)}
    save_json(out/'record.json', record)
    print(json.dumps({'progress': 'USTR处置完整输入已保存，准备真实调用', 'input': str(out/'完整输入.md')}, ensure_ascii=False), flush=True)
    started = time.monotonic()
    try:
        client = DeepSeekClient(config)
        if config.model not in client.available_models(): raise ModelError('型号不可用，未生成')
        record.update(status='calling', generation_attempted=True, model_calls_attempted=1); save_json(out/'record.json', record)
        data = client.generate(request)
        try:
            choice = data['choices'][0]
            response = {'id': data.get('id'), 'model': data.get('model'), 'content': choice['message']['content'],
                        'finish_reason': choice.get('finish_reason'), 'usage': data.get('usage', {})}
        except (KeyError, IndexError, TypeError, AttributeError): raise ModelError('响应结构不符') from None
        record['response'] = response; save_json(out/'response.json', response)
        (out/'模型原始返回.md').write_text('# USTR处置模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n', encoding='utf-8')
        if response['finish_reason'] != 'stop': raise AgentOutputError('返回未正常结束，原始结果保留')
        value = validate_decision_output(response['content'], case, samples, responses, context)
        save_json(out/'decision.json', value)
        (out/'回应后模拟处置.md').write_text(render_decision(value, case), encoding='utf-8')
        record.update(status='validated', all_products_resolved=value['all_products_resolved'],
            validation_scope='三税目、建议与回应引用、采纳或偏离一致性、未决标记、太阳能待审查及无正式状态变化；不证明语义正确或专家认可')
    except (ModelError, AgentOutputError) as e: record.update(status='failed', error=str(e))
    record['elapsed_seconds'] = round(time.monotonic()-started, 3); save_json(out/'record.json', record)
    return out, record
