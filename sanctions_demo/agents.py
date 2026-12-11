"""第三阶段：四企业独立试跑，不推进互动或政策状态。"""
from datetime import datetime
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from .case_data import load_case, actor_packet, fingerprint
from .model import DeepSeekClient, ModelError

ROOT = Path(__file__).resolve().parent.parent
ROLE_TASKS = {
    'tcl': {'setting': 'TCL_SETTING', 'focus': '中国生产与美国设计、销售、服务、技术许可的业务联系和短期转移生产困难', 'hts': '8528.72.64'},
    'best_buy': {'setting': 'BESTBUY_SETTING', 'focus': '零售、Insignia自有品牌电视、消费者负担、短期替代来源与政策目标的关系', 'hts': '8528.72.64'},
    'mindray': {'setting': 'MINDRAY_SETTING', 'focus': '中国制造与美国医疗业务联系、医院采购压力和技术成熟度；成本、替代能力及产业政策关联仍待审查', 'hts': '9018.12.00'},
    'solarworld': {'setting': 'SOLARWORLD_SETTING', 'focus': '支持301行动并申请新增太阳能电池和组件；损害指控、工业政策关系和替代供给判断仍待验证', 'hts': None},
}
SYSTEM_PROMPT = '''你扮演301关税教学演示中的企业角色，不代表真实企业。
只使用本次提供的资料，不使用外部知识、其他角色意见、后续结局或自行补充的数量。
只能提交角色任务指定的申请，不能代表政府决定或宣布实施。
输出把官方事实选择、企业设定原文选择、待验证推论分开。
selected_facts只填官方事实编号，不改写事实。
selected_enterprise_claims中的quote必须是本企业教学设定text里的连续原文片段，不得改写或补充。
自己的因果解释只写在inferences中，以“可能”或“有待验证”表达，不冒充资料已有主张。
questions_to_committee询问加征关税的有效性、国内成本和证据缺口；不把国内损害审查对象换成删除税目。
跨国业务联系不能推翻中国原产地规则。不得虚构涨价、就业、成本、收入或份额数量。
只返回任务要求的JSON对象，不加Markdown，不生成其他字段或混写为一篇正文。'''


def output_example(actor_id):
    solar = actor_id == 'solarworld'
    value = {
        'simulated': True, 'actor_id': actor_id, 'action': 'submit_addition_request' if solar else 'submit_opinion',
        'product_requests': [] if solar else [{'hts': ROLE_TASKS[actor_id]['hts'], 'request': 'delete'}],
        'selected_facts': [{'evidence_id': 'F02'}],
        'selected_enterprise_claims': [{'evidence_id': ROLE_TASKS[actor_id]['setting'], 'quote': '在此选择企业设定中的连续原文'}],
        'inferences': [{'claim': '在此填写单项待验证推论', 'evidence_ids': [ROLE_TASKS[actor_id]['setting'], 'F02']}],
        'uncertainties': ['填写需要补充的资料'],
        'questions_to_committee': ['填写审查问题'],
    }
    if solar:
        value['position'] = 'support_301_action'
        value['out_of_scope_requests'] = [{'product_label': '太阳能电池和组件', 'hts': None,
                                           'request': 'add', 'review_status': 'pending_separate_review'}]
    return value


class AgentOutputError(ValueError):
    pass


def demand(ok, message):
    if not ok:
        raise AgentOutputError(message)


def build_enterprise_request(case, actor_id):
    demand(actor_id in ROLE_TASKS, '未知企业角色')
    packet = actor_packet(case, actor_id)
    packet['task_status'] = '生成' + packet['actor']['label'] + '模拟意见字段；不推进政策状态'
    packet['demo_rules'][-1] = '本次只试跑当前企业；不读取其他企业生成意见，政策仍是提案。'
    task = {
        'instruction': ('依据自己的设定支持301行动并申请新增太阳能电池和组件，' if actor_id == 'solarworld' else '依据自己的设定申请删除' + ROLE_TASKS[actor_id]['hts'] + '，') + '重点解释' + ROLE_TASKS[actor_id]['focus'] + '。申请方向取自已确认设定；模型生成论据选择、推论、资料缺口和问题，不独立预测企业立场。',
        'output_schema_example': output_example(actor_id),
        'field_rules': [
            'simulated、actor_id、action和product_requests使用示例固定值。',
            'selected_facts选1至3条：只填evidence_id，由程序按编号展示官方事实原文。',
            'selected_enterprise_claims选1至3项：quote为本企业设定text的连续原文，长度至少8个字符。由程序逐字匹配，不把选择的主张认定为事实。',
            'inferences为1至3项：每项只包含一个推论，不再重复申请或抄整段规则，必须说明可能性或有待验证，并引用1至3个可见资料编号。',
            'uncertainties为1至5项；questions_to_committee为1至3项，均为非空字符串数组。',
            '企业设定没有断言涨价已发生、库存不足、供应链已经中断等；相关因果判断只能作为待验证推论。',
        ],
        'actor_packet': packet,
    }
    if actor_id == 'mindray':
        task['field_rules'].append('申请仅限9018.12.00，不扩大到全部医疗设备。医院采购压力不等于医院已关闭，技术成熟不直接证明无产业政策关联；结论须列为待验证推论。')
    if actor_id == 'solarworld':
        task['field_rules'].extend([
            'action、position、product_requests及out_of_scope_requests严格使用示例固定值。',
            '新增产品不属于本轮三个决定税目；hts保持null，不编造税号、税率或生效日，review_status是待另行审查，不是已批准。',
            '支持301行动不等于支持三个样例或全部商品加税；不得用201措施作为本轮301决定。',
            'questions_to_committee针对新增产品与调查目标关联、损害及替代供给证据、国内成本和范围外申请程序提问。',
        ])
    return {'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                         {'role': 'user', 'content': json.dumps(task, ensure_ascii=False, indent=2)}],
            'max_tokens': 1600, 'temperature': 0.2,
            'response_format': {'type': 'json_object'}, 'thinking': {'type': 'disabled'}}


def build_tcl_request(case):
    return build_enterprise_request(case, 'tcl')


def validate_enterprise_output(content, case, actor_id):
    demand(actor_id in ROLE_TASKS, '未知角色')
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        raise AgentOutputError('返回内容不是有效JSON对象') from None
    expected = output_example(actor_id)
    demand(isinstance(value, dict) and set(value) == set(expected), '输出字段缺失或包含未允许字段')
    demand(value['simulated'] is True and value['actor_id'] == actor_id, '模拟标记或角色身份不符')
    demand(value['action'] == expected['action'], '角色尝试执行未授权动作')
    demand(value['product_requests'] == expected['product_requests'], '申请税目或动作超出本角色范围')
    if actor_id == 'solarworld':
        demand(value['position'] == expected['position'], '支持301行动的情景立场不符')
        demand(value['out_of_scope_requests'] == expected['out_of_scope_requests'], '范围外申请虚构税目、修改状态或超出情景产品')
    materials = {x['id']: x for x in actor_packet(case, actor_id)['materials']}
    facts = value['selected_facts']
    demand(isinstance(facts, list) and 1 <= len(facts) <= 3, '须选择1至3条官方事实')
    for fact in facts:
        demand(isinstance(fact, dict) and set(fact) == {'evidence_id'}, '官方事实只允许填写编号')
        ref = fact['evidence_id']
        demand(isinstance(ref, str) and ref in materials and materials[ref]['category'] == 'official_fact', '官方事实引用了非官方材料')
    claims = value['selected_enterprise_claims']
    demand(isinstance(claims, list) and 1 <= len(claims) <= 3, '须选择1至3项企业主张原文')
    own = ROLE_TASKS[actor_id]['setting']
    for claim in claims:
        demand(isinstance(claim, dict) and set(claim) == {'evidence_id', 'quote'}, '主张选择结构不符')
        demand(claim['evidence_id'] == own, '主张选择引用了其他企业或官方事实')
        quote = claim['quote']
        demand(isinstance(quote, str) and len(quote.strip()) >= 8 and quote in materials[own]['text'], '企业主张不是所给设定的连续原文')
    inferences = value['inferences']
    demand(isinstance(inferences, list) and 1 <= len(inferences) <= 3, '须列出1至3项待验证推论')
    for inference in inferences:
        demand(isinstance(inference, dict) and set(inference) == {'claim', 'evidence_ids'}, '推论结构不符')
        text = inference['claim']
        demand(isinstance(text, str) and ('可能' in text or '有待验证' in text), '推论须明确表示可能性或有待验证')
        refs = inference['evidence_ids']
        demand(isinstance(refs, list) and 1 <= len(refs) <= 3 and all(isinstance(r, str) and r in materials for r in refs), '推论引用未知或其他企业资料')
    for field, limit in [('uncertainties', 5), ('questions_to_committee', 3)]:
        demand(isinstance(value[field], list) and 1 <= len(value[field]) <= limit and all(isinstance(s, str) and s.strip() for s in value[field]), '资料缺口或问题格式不符')
    return value


def validate_tcl_output(content, case):
    return validate_enterprise_output(content, case, 'tcl')


def render_opinion(value, case):
    actor_id = value['actor_id']
    packet = actor_packet(case, actor_id)
    materials = {m['id']: m for m in packet['materials']}
    if actor_id == 'solarworld':
        request_text = '支持301行动，申请新增太阳能电池和组件；不表示支持全部税目加税。产品编码尚未核对，申请待另行审查，未批准或加入产品清单。'
    else:
        code = value['product_requests'][0]['hts']
        product = next(p['label'] for p in packet['proposal_products'] if p['hts'] == code)
        request_text = f'申请删除{product}税目{code}。'
    lines = [f"# {packet['actor']['label']}模拟企业意见（按返回字段排版）", '',
             '本文件由程序将模型返回字段排版，并按编号取回所给资料原文。不是额外模型生成的连贯正文，不是企业真实声明。', '',
             '## 模拟申请', '', request_text + ' 本次未提交互动程序，不改变政策状态。', '',
             '## 模型选择的官方事实（资料原文）', '']
    for fact in value['selected_facts']:
        ref = fact['evidence_id']
        lines.extend([f"**{ref}：{materials[ref]['label']}**", '', materials[ref]['text'], ''])
    lines.extend(['## 模型选择的企业主张（设定原文，未独立证实）', ''])
    for claim in value['selected_enterprise_claims']:
        lines.extend([f"> {claim['quote']}", '', f"出处：{claim['evidence_id']}，来自教学设定。", ''])
    lines.extend(['## 模型提出的待验证推论', ''])
    for inf in value['inferences']:
        lines.extend([f"- {inf['claim']}（引用：{', '.join(inf['evidence_ids'])}）"])
    lines.extend(['', '## 资料缺口', ''])
    lines.extend('- ' + s for s in value['uncertainties'])
    lines.extend(['', '## 向委员会提出的问题', ''])
    lines.extend('- ' + s for s in value['questions_to_committee'])
    return '\n'.join(lines) + '\n'


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def run_enterprise(config, actor_id):
    case = load_case()
    request = dict(model=config.model, **build_enterprise_request(case, actor_id))
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    out = ROOT / 'records' / (actor_id + '_trial_' + now.strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir(parents=True)
    save_json(out / 'request.json', request)
    input_text = '# 真实调用：完整输入\n\n' + '\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n'
    (out / '完整输入.md').write_text(input_text, encoding='utf-8')
    record = {'stage': '第三开发阶段 企业独立试跑', 'actor_id': actor_id, 'output_schema_version': '2.1',
              'time': now.isoformat(timespec='seconds'), 'case_fingerprint': fingerprint(case),
              'configuration': config.public(), 'status': 'prepared', 'generation_attempted': False,
              'model_calls_attempted': 0, 'policy_state_changed': False, 'opinion_submitted_to_workflow': False,
              'request_file': str(out / 'request.json')}
    save_json(out / 'record.json', record)
    print(json.dumps({'progress': '完整输入已保存，准备调用模型', 'input': str(out / '完整输入.md')}, ensure_ascii=False), flush=True)
    started = time.monotonic()
    try:
        client = DeepSeekClient(config)
        if config.model not in client.available_models():
            raise ModelError('配置型号不在服务列表中；未发起生成')
        record.update(status='calling', generation_attempted=True, model_calls_attempted=1)
        save_json(out / 'record.json', record)
        data = client.generate(request)
        try:
            choice = data['choices'][0]
            response = {'id': data.get('id'), 'model': data.get('model'), 'content': choice['message']['content'],
                        'finish_reason': choice.get('finish_reason'), 'usage': data.get('usage', {})}
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ModelError('响应结构不符合预期') from None
        record['response'] = response
        save_json(out / 'response.json', response)
        (out / '模型原始返回.md').write_text('# 模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n', encoding='utf-8')
        if response['finish_reason'] != 'stop':
            raise AgentOutputError('回答未正常结束，不作为有效意见')
        value = validate_enterprise_output(response['content'], case, actor_id)
        save_json(out / 'opinion.json', value)
        (out / '整理后的模拟意见.md').write_text(render_opinion(value, case), encoding='utf-8')
        record.update(status='validated', validation_scope='结构、权限字段、税目、引用、企业原文逐字匹配及推论可能性标记；不验证推论正确或因果证据充分')
    except (ModelError, AgentOutputError) as e:
        record.update(status='failed', error=str(e))
    record['elapsed_seconds'] = round(time.monotonic()-started, 3)
    save_json(out / 'record.json', record)
    return out, record


def run_tcl(config):
    return run_enterprise(config, 'tcl')
