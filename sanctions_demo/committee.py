"""委员会单角色练习：读取明确选定的四份企业试跑样例，不推进正式互动。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from .agents import demand, AgentOutputError, validate_enterprise_output, save_json
from .case_data import load_case, actor_packet, fingerprint
from .model import DeepSeekClient, ModelError

ROOT = Path(__file__).resolve().parent.parent
TRIAL_FILES = {
    'tcl': 'tcl_trial_20261009_162321_889562',
    'best_buy': 'best_buy_trial_20261009_162338_855655',
    'mindray': 'mindray_trial_20261009_163032_014777',
    'solarworld': 'solarworld_trial_20261009_163042_627395',
}
SYSTEM_PROMPT = '''你扮演301教学推演中的跨部门委员会，不代表真实机构。
本次只使用所给背景及明确标为试跑的模拟企业样例，进行提问和初步审查，不代表正式听证已经开始。
没有企业答复，不能虚构答复、最终建议、USTR决定、实施日期或政策变化。
官方事实、企业主张、模型推论必须区分；模拟意见有引用也不等于已证实。
逐项审查拟议加征关税与调查目标的关联、美国成本、替代来源及证据质量；不预设保留或删除方向。
引用必须使用所给编号。企业推论编号对应模拟输出，不是独立事实证明。
TCL与Best Buy的相似意见不能重复计成独立证据；没有车床企业样例不等于没有行业意见或成本。
太阳能新增申请编码未核对，只能待另行审查；不可加入本轮三个产品，不可混用201措施。
只返回任务要求的JSON对象。'''


def load_trial_samples(case):
    samples, provenance = [], {}
    for actor, directory in TRIAL_FILES.items():
        folder = ROOT / 'records' / directory
        record = json.loads((folder / 'record.json').read_text(encoding='utf-8'))
        demand(record['case_fingerprint'] == fingerprint(case), '企业样例与本轮资料版本不一致')
        demand(record['status'] == 'validated' and record['generation_attempted'] is True, '样例未通过结构检查或不是真实生成')
        content = record['response']['content']
        value = validate_enterprise_output(content, case, actor)
        demand(json.loads((folder / 'opinion.json').read_text(encoding='utf-8')) == value, '样例整理结果与原始返回不符')
        sample = {'actor_id': actor, 'label': '独立试跑的模拟企业样例，未经专家验证，未提交正式互动',
                  'request': {'id': f'O_{actor}_REQUEST', 'action': value['action'],
                              'product_requests': value['product_requests']},
                  'enterprise_quotes': [], 'inferences': [], 'uncertainties': value['uncertainties']}
        if actor == 'solarworld':
            sample['request'].update(position=value['position'], out_of_scope_requests=value['out_of_scope_requests'])
        for i, claim in enumerate(value['selected_enterprise_claims'], 1):
            sample['enterprise_quotes'].append({'id': f'O_{actor}_CLAIM{i}', 'quote': claim['quote'],
                                                'source_id': claim['evidence_id'], 'category': 'simulated_enterprise_quote'})
        for i, inf in enumerate(value['inferences'], 1):
            sample['inferences'].append({'id': f'O_{actor}_I{i}', 'text': inf['claim'],
                                        'evidence_ids': inf['evidence_ids'], 'category': 'unverified_simulated_inference'})
        samples.append(sample)
        provenance[actor] = {'record': str(folder / 'record.json'),
                             'response_id': record['response']['id'],
                             'response_content_sha256': hashlib.sha256(content.encode()).hexdigest()}
    return samples, provenance


def committee_example(case):
    return {'simulated': True, 'actor_id': 'committee', 'action': 'ask_and_preliminary_review',
            'questions': [{'target_actor': actor, 'text': '填写该企业需要补充的关键证据问题',
                           'evidence_ids': ['F02']} for actor in TRIAL_FILES],
            'product_reviews': [{'hts': p['hts'], 'status': 'needs_evidence_before_recommendation',
                                 'policy_effectiveness': '填写关联及资料缺口', 'domestic_costs': '填写成本及资料缺口',
                                 'substitutes': '填写替代来源及资料缺口', 'evidence_quality': '区分主张、推论与已知事实',
                                 'missing_evidence': ['填写须补充的证据'], 'evidence_ids': ['F02']}
                                for p in case['products']],
            'cross_company_evidence_note': '填写TCL和Best Buy相似主张如何避免重复计证',
            'lathe_evidence_note': '填写缺少所选车床企业样例的含义及资料补充需要',
            'solar_addition_review': {'hts': None, 'status': 'pending_separate_review',
                                      'missing_evidence': ['税目与产品范围核对'], 'evidence_ids': ['SOLARWORLD_SETTING']}}


def reference_ids(packet, samples):
    refs = {m['id'] for m in packet['materials']}
    for sample in samples:
        refs.add(sample['request']['id'])
        refs.update(q['id'] for q in sample['enterprise_quotes'])
        refs.update(q['id'] for q in sample['inferences'])
    return refs


def build_committee_request(case, samples, condition='baseline'):
    packet = actor_packet(case, 'committee', condition)
    packet['task_status'] = '独立样例练习：提问及初步证据审查；尚无企业答复'
    packet['demo_rules'][-1] = '只审查企业试跑样例，不推进正式听证，无最终建议或决定。'
    task = {'instruction': '向四家企业分别提出1至2个补充证据问题，逐产品说明政策效果、国内成本、替代和证据缺口；不要生成最终保留或删除建议。',
            'actor_packet': packet, 'trial_samples': deepcopy(samples),
            'output_schema_example': committee_example(case),
            'field_rules': [
                'simulated、actor_id、action使用固定值；不得增加decisions或recommendations字段。',
                'questions为4至8项，每家企业至少1项、至多2项。每项仅target_actor、text、evidence_ids。',
                'product_reviews恰好三个税目，每项包含示例的全部字段；status保持needs_evidence_before_recommendation。',
                '所有引用取自actor_packet材料或试跑样例id；missing_evidence为1至4项非空字符串。',
                'cross_company_evidence_note说明重合论据不等于两份独立证明；lathe_evidence_note说明未选取样例不能推定历史无意见或无成本。',
                'solar_addition_review不得增加未核对编码，hts保持null，status保持pending_separate_review。',
            ]}
    return {'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                         {'role': 'user', 'content': json.dumps(task, ensure_ascii=False, indent=2)}],
            'max_tokens': 2800, 'temperature': 0.2,
            'response_format': {'type': 'json_object'}, 'thinking': {'type': 'disabled'}}


def validate_committee_output(content, case, samples):
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        raise AgentOutputError('委员会返回不是JSON对象') from None
    example = committee_example(case)
    demand(isinstance(value, dict) and set(value) == set(example), '委员会输出包含未知或缺失字段')
    demand(value['simulated'] is True and value['actor_id'] == 'committee' and value['action'] == example['action'], '委员会身份或动作越权')
    refs = reference_ids(actor_packet(case, 'committee'), samples)
    def citations(items):
        demand(isinstance(items, list) and 1 <= len(items) <= 6 and all(isinstance(r, str) and r in refs for r in items), '引用了不存在的材料、答复或历史结果')
    def strings(items):
        demand(isinstance(items, list) and 1 <= len(items) <= 4 and all(isinstance(s, str) and s.strip() for s in items), '证据缺口格式不符')
    questions = value['questions']
    demand(isinstance(questions, list) and 4 <= len(questions) <= 8, '须为四家企业提出4至8个问题')
    counts = dict.fromkeys(TRIAL_FILES, 0)
    for q in questions:
        demand(isinstance(q, dict) and set(q) == {'target_actor', 'text', 'evidence_ids'}, '问题结构不符')
        demand(isinstance(q['target_actor'], str) and q['target_actor'] in counts, '问题对象不是本轮企业')
        counts[q['target_actor']] += 1
        demand(isinstance(q['text'], str) and q['text'].strip(), '问题内容为空')
        citations(q['evidence_ids'])
    demand(all(1 <= n <= 2 for n in counts.values()), '须覆盖四企业且每家至多2问')
    reviews = value['product_reviews']
    demand(isinstance(reviews, list) and len(reviews) == 3, '审查产品必须为三个')
    seen = []
    for review in reviews:
        demand(isinstance(review, dict) and set(review) == set(example['product_reviews'][0]), '审查项包含未知字段')
        demand(isinstance(review['hts'], str), '审查税号须为字符串')
        seen.append(review['hts'])
        demand(review['status'] == 'needs_evidence_before_recommendation', '未答复前不能生成最终建议或决定')
        for field in ('policy_effectiveness', 'domestic_costs', 'substitutes', 'evidence_quality'):
            demand(isinstance(review[field], str) and review[field].strip(), '审查内容为空')
        strings(review['missing_evidence']); citations(review['evidence_ids'])
    demand(set(seen) == {p['hts'] for p in case['products']}, '新增了未核对产品或重复遗漏税目')
    for field in ('cross_company_evidence_note', 'lathe_evidence_note'):
        demand(isinstance(value[field], str) and value[field].strip(), '缺少关键证据边界说明')
    solar = value['solar_addition_review']
    demand(isinstance(solar, dict) and set(solar) == set(example['solar_addition_review']), '太阳能审查结构不符')
    demand(solar['hts'] is None and solar['status'] == 'pending_separate_review', '太阳能申请越过编码或批准限制')
    strings(solar['missing_evidence']); citations(solar['evidence_ids'])
    return value


def render_committee(value, case):
    labels = {a['id']: a['label'] for a in case['actors']}
    lines = ['# 301委员会：模拟提问与初步审查', '', '输入是四份已保存的企业试跑样例，无企业答复。本次输出未提交正式流程，不是最终建议或真实政府意见。', '', '## 向企业提出的问题', '']
    for q in value['questions']:
        lines.extend([f"**{labels[q['target_actor']]}**：{q['text']}", '', '引用：'+', '.join(q['evidence_ids']), ''])
    for review in value['product_reviews']:
        product = next(p['label'] for p in case['products'] if p['hts'] == review['hts'])
        lines.extend([f"## {product}（{review['hts']}）：建议前需补证", ''])
        for key, label in [('policy_effectiveness','政策有效性'),('domestic_costs','美国国内成本'),('substitutes','替代来源'),('evidence_quality','证据质量')]:
            lines.extend([f'**{label}**：{review[key]}', ''])
        lines.extend(['补充证据：']+['- '+s for s in review['missing_evidence']]+['', '引用：'+', '.join(review['evidence_ids']), ''])
    lines.extend(['## 证据边界', '', value['cross_company_evidence_note'], '', value['lathe_evidence_note'], '', '## 太阳能新增申请：待另行审查', '', '编码未核对，未加入三个决定税目。'])
    lines.extend('- '+s for s in value['solar_addition_review']['missing_evidence'])
    lines.extend(['', '引用：'+', '.join(value['solar_addition_review']['evidence_ids'])])
    return '\n'.join(lines)+'\n'


def run_committee(config, condition='baseline'):
    case = load_case()
    samples, provenance = load_trial_samples(case)
    request = dict(model=config.model, **build_committee_request(case, samples, condition))
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    out = ROOT/'records'/('committee_trial_'+now.strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir(parents=True)
    save_json(out/'request.json',request);save_json(out/'sample_provenance.json',provenance)
    (out/'完整输入.md').write_text('# 委员会真实调用：完整输入\n\n'+'\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n',encoding='utf-8')
    record={'stage':'第三开发阶段 委员会单角色练习','actor_id':'committee','condition':condition,'time':now.isoformat(timespec='seconds'),
            'case_fingerprint':fingerprint(case),'configuration':config.public(),'status':'prepared','generation_attempted':False,
            'model_calls_attempted':0,'policy_state_changed':False,'workflow_started':False,'enterprise_responses_available':False}
    save_json(out/'record.json',record)
    print(json.dumps({'progress':'委员会完整输入已保存，准备调用','input':str(out/'完整输入.md')},ensure_ascii=False),flush=True)
    started=time.monotonic()
    try:
        client=DeepSeekClient(config)
        if config.model not in client.available_models():raise ModelError('配置型号不可用，未发起生成')
        record.update(status='calling',generation_attempted=True,model_calls_attempted=1);save_json(out/'record.json',record)
        data=client.generate(request)
        try:
            choice=data['choices'][0]
            response={'id':data.get('id'),'model':data.get('model'),'content':choice['message']['content'],
                      'finish_reason':choice.get('finish_reason'),'usage':data.get('usage',{})}
        except (KeyError,IndexError,TypeError,AttributeError):raise ModelError('响应结构不符') from None
        record['response']=response;save_json(out/'response.json',response)
        (out/'模型原始返回.md').write_text('# 委员会模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n',encoding='utf-8')
        if response['finish_reason']!='stop':raise AgentOutputError('响应未正常结束，原始返回保留')
        value=validate_committee_output(response['content'],case,samples)
        save_json(out/'preliminary_review.json',value)
        (out/'提问与初步审查.md').write_text(render_committee(value,case),encoding='utf-8')
        record.update(status='validated',validation_scope='结构、问题对象覆盖、三税目、引用存在性、无最终决定字段、范围外申请状态；不判断论证充分性或领域正确性')
    except (ModelError,AgentOutputError) as e:record.update(status='failed',error=str(e))
    record['elapsed_seconds']=round(time.monotonic()-started,3);save_json(out/'record.json',record)
    return out,record
