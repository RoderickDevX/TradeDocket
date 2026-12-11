"""USTR单角色任务：资料不足时要求委员会补充，不更新正式政策状态。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from .agents import AgentOutputError, demand, save_json
from .case_data import load_case, actor_packet, fingerprint
from .committee import load_trial_samples, validate_committee_output, reference_ids
from .model import DeepSeekClient, ModelError

ROOT = Path(__file__).resolve().parent.parent
COMMITTEE_TRIAL = 'committee_trial_20261009_164056_266892'
SYSTEM_PROMPT = '''你扮演301教学演示中的美国贸易代表办公室，不代表真实政府。
本次是单角色练习，输入包括明确标为模拟的企业样例和委员会初步审查，不代表正式听证已完成。
企业尚未回应，委员会没有最终建议。本次只能说明提案、回应初步审查并要求委员会补充，不能提前决定保留或删除。
USTR与委员会职责不同：委员会提问和建议，USTR负责行政模拟决定，但本次缺乏决定所需材料。
逐产品说明为什么当前资料不足、如何考虑调查目标、国内成本和替代证据，不能机械复制委员会所有表述。
委员会和企业模型推论不等于事实。特别区分：企业设定中的关注点、模拟推论的可能影响、已经公开的官方规则。
引用编号存在不意味着证据充分；F05是程序材料，不能证明医疗技术与产业政策关联。
企业短期转移困难或成熟技术都不能直接证明关税无效；美国业务联系不能改变中国原产地适用规则。
不能把车床缺少所选样例说成历史无企业意见或无成本。相似企业论据不能重复计证。
太阳能编码未核对，只能待另行审查，不批准新增或混用201措施。
不引入外部知识、历史结局、未给出的答复、实施日期、虚构数量或真实征税行为。
只输出任务规定的JSON对象。'''


def load_ustr_context(case):
    samples, sources = load_trial_samples(case)
    folder = ROOT/'records'/COMMITTEE_TRIAL
    record = json.loads((folder/'record.json').read_text(encoding='utf-8'))
    demand(record['case_fingerprint']==fingerprint(case), '委员会样例与资料版本不一致')
    demand(record['status']=='validated' and record['generation_attempted'] is True, '委员会样例没有有效生成记录')
    content = record['response']['content']
    review = validate_committee_output(content, case, samples)
    demand(json.loads((folder/'preliminary_review.json').read_text(encoding='utf-8'))==review, '委员会整理文件与原始返回不符')
    context={'kind':'unverified_simulated_preliminary_review', 'enterprise_responses_available':False,
             'final_recommendations_available':False, 'product_reviews':[],
             'cross_company_evidence_note': {'id':'C_CROSS_COMPANY','text':review['cross_company_evidence_note']},
             'lathe_evidence_note':{'id':'C_LATHE_GAP','text':review['lathe_evidence_note']},
             'solar_addition_review':{'id':'C_SOLAR_PENDING', **review['solar_addition_review']}}
    for product in review['product_reviews']:
        context['product_reviews'].append({'id':'C_REVIEW_'+product['hts'],**product})
    sources['committee']={'record':str(folder/'record.json'),'response_id':record['response']['id'],
                          'response_content_sha256':hashlib.sha256(content.encode()).hexdigest()}
    return samples,context,sources


def ustr_example(case):
    return {'simulated':True,'actor_id':'ustr','action':'request_supplement',
            'proposal_explanation':'说明提案范围、拟议25%和当前未实施状态',
            'product_assessments':[{'hts':p['hts'],'outcome':'needs_more_info',
                                    'reason':'填写当前为何不足以决定',
                                    'committee_response':'填写如何回应委员会初步审查，不把它当最终建议',
                                    'required_information':['填写具体补证项'],
                                    'evidence_ids':['F02','C_REVIEW_'+p['hts']]}
                                   for p in case['products']],
            'source_quality_notes':[{'evidence_id':'C_REVIEW_8528.72.64','note':'填写来源性质或支持力度的问题'}],
            'next_step':{'target_actor':'committee','instruction':'填写交由委员会组织核查、回应与审查的任务'},
            'solar_addition_handling':{'hts':None,'status':'pending_separate_review','reason':'填写为什么仍需单独核对范围与证据'},
            'policy_state_changed':False}


def ustr_reference_ids(case,samples,context):
    refs=reference_ids(actor_packet(case,'ustr'),samples)
    refs.update(p['id'] for p in context['product_reviews'])
    refs.update(context[key]['id'] for key in ('cross_company_evidence_note','lathe_evidence_note','solar_addition_review'))
    return refs


def build_ustr_request(case,samples,context):
    demand(context.get('enterprise_responses_available') is False and context.get('final_recommendations_available') is False, '本入口只试跑材料不足的情形；不能冒充已完成审查的决定入口')
    packet=actor_packet(case,'ustr')
    packet['task_status']='读取初步模拟审查，要求补充；尚无企业答复或委员会最终建议'
    packet['demo_rules'][-1]='本次USTR单角色试跑，无最终政策决定，不修改正式状态。'
    task={'instruction':'说明提案并逐产品回应委员会初步审查，指出尚缺什么材料，交由委员会进一步核查。材料不足的状态由输入确定，不是假称模型自主预测了暂缓结论。',
          'actor_packet':packet,'enterprise_trial_samples':deepcopy(samples),'committee_trial_context':deepcopy(context),
          'output_schema_example':ustr_example(case),
          'field_rules':[
              'simulated、actor_id、action、policy_state_changed及next_step.target_actor严格使用示例值。',
              'product_assessments恰好三个税目，outcome保持needs_more_info；不得增加retain/delete决定、实施日期或税率变化字段。',
              'reason和committee_response均为非空字符串；required_information为1至4项具体非空字符串。',
              'evidence_ids为1至6个可见编号；每项至少引用自身对应的C_REVIEW税目编号，不能虚构回答来源。',
              'source_quality_notes为1至4项，只含evidence_id与note，区分企业设定、模型推论与初步审查。',
              'solar_addition_handling保持hts为null、status为pending_separate_review，不加入三个决定税目。',
          ]}
    return {'messages':[{'role':'system','content':SYSTEM_PROMPT},
                        {'role':'user','content':json.dumps(task,ensure_ascii=False,indent=2)}],
            'max_tokens':2200,'temperature':0.2,'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}


def validate_ustr_output(content,case,samples,context):
    try:value=json.loads(content)
    except (ValueError,TypeError):raise AgentOutputError('USTR返回不是有效JSON') from None
    example=ustr_example(case)
    demand(isinstance(value,dict) and set(value)==set(example), 'USTR输出未知或缺失字段')
    demand(value['simulated'] is True and value['actor_id']=='ustr' and value['action']=='request_supplement', 'USTR身份或本次动作不符')
    demand(value['policy_state_changed'] is False, '试跑不能修改政策状态')
    def text(s):demand(isinstance(s,str) and s.strip(), '正文或理由为空')
    text(value['proposal_explanation'])
    refs=ustr_reference_ids(case,samples,context)
    items=value['product_assessments']
    demand(isinstance(items,list) and len(items)==3, '须逐项处理三个已核对税目')
    codes=[]
    for item in items:
        demand(isinstance(item,dict) and set(item)==set(example['product_assessments'][0]), '逐产品输出包含未知字段')
        demand(isinstance(item['hts'],str), '税目必须为字符串');codes.append(item['hts'])
        demand(item['outcome']=='needs_more_info', '尚无答复及最终建议，不得提前决定')
        text(item['reason']);text(item['committee_response'])
        missing=item['required_information']
        demand(isinstance(missing,list) and 1<=len(missing)<=4, '补证项须为1至4项')
        for s in missing:text(s)
        cites=item['evidence_ids']
        demand(isinstance(cites,list) and 1<=len(cites)<=6 and all(isinstance(ref,str) and ref in refs for ref in cites), '引用不存在的来源')
        demand('C_REVIEW_'+item['hts'] in cites, '未回应对应产品的委员会初步审查')
    demand(set(codes)=={p['hts'] for p in case['products']}, '遗漏、重复或扩展了产品范围')
    notes=value['source_quality_notes']
    demand(isinstance(notes,list) and 1<=len(notes)<=4, '须说明1至4项来源质量问题')
    for note in notes:
        demand(isinstance(note,dict) and set(note)=={'evidence_id','note'}, '来源说明结构不符')
        demand(isinstance(note['evidence_id'],str) and note['evidence_id'] in refs, '来源说明引用未知材料');text(note['note'])
    step=value['next_step']
    demand(isinstance(step,dict) and set(step)=={'target_actor','instruction'} and step['target_actor']=='committee', '补证任务须交委员会');text(step['instruction'])
    solar=value['solar_addition_handling']
    demand(isinstance(solar,dict) and set(solar)=={'hts','status','reason'} and solar['hts'] is None and solar['status']=='pending_separate_review', '范围外申请越过核对或批准门槛');text(solar['reason'])
    return value


def render_ustr(value,case):
    lines=['# USTR：模拟说明与补充材料要求','', '输入为企业样例和委员会初步审查，没有企业答复或委员会最终建议。本次输出不作为最终决定，也不修改产品状态。','', '## 提案说明','',value['proposal_explanation'],'']
    for item in value['product_assessments']:
        label=next(p['label'] for p in case['products'] if p['hts']==item['hts'])
        lines.extend([f"## {label}（{item['hts']}）：需补充材料",'',item['reason'],'','**对委员会初步审查的回应**：'+item['committee_response'],'','**须补充**：'])
        lines.extend('- '+s for s in item['required_information'])
        lines.extend(['','引用：'+', '.join(item['evidence_ids']),''])
    lines.extend(['## 来源质量与推论边界',''])
    lines.extend('- '+note['evidence_id']+'：'+note['note'] for note in value['source_quality_notes'])
    lines.extend(['','## 交由委员会继续处理','',value['next_step']['instruction'],'','## 太阳能新增申请：待另行审查','',value['solar_addition_handling']['reason'],'','本次没有批准新增产品，政策状态未改变。'])
    return '\n'.join(lines)+'\n'


def run_ustr(config):
    case=load_case();samples,context,provenance=load_ustr_context(case)
    request=dict(model=config.model,**build_ustr_request(case,samples,context))
    now=datetime.now(ZoneInfo('Asia/Shanghai'))
    out=ROOT/'records'/('ustr_trial_'+now.strftime('%Y%m%d_%H%M%S_%f'));out.mkdir(parents=True)
    save_json(out/'request.json',request);save_json(out/'input_provenance.json',provenance)
    (out/'完整输入.md').write_text('# USTR真实调用：完整输入\n\n'+'\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n',encoding='utf-8')
    record={'stage':'第三开发阶段 USTR材料不足单角色试跑','actor_id':'ustr','time':now.isoformat(timespec='seconds'),
            'case_fingerprint':fingerprint(case),'configuration':config.public(),'status':'prepared',
            'generation_attempted':False,'model_calls_attempted':0,'policy_state_changed':False,'workflow_started':False,
            'enterprise_responses_available':False,'final_committee_recommendations_available':False}
    save_json(out/'record.json',record)
    print(json.dumps({'progress':'USTR输入已保存，准备真实调用','input':str(out/'完整输入.md')},ensure_ascii=False),flush=True)
    started=time.monotonic()
    try:
        client=DeepSeekClient(config)
        if config.model not in client.available_models():raise ModelError('型号不可用，未发起生成')
        record.update(status='calling',generation_attempted=True,model_calls_attempted=1);save_json(out/'record.json',record)
        data=client.generate(request)
        try:
            choice=data['choices'][0]
            response={'id':data.get('id'),'model':data.get('model'),'content':choice['message']['content'],
                      'finish_reason':choice.get('finish_reason'),'usage':data.get('usage',{})}
        except (KeyError,IndexError,TypeError,AttributeError):raise ModelError('响应结构不符') from None
        record['response']=response;save_json(out/'response.json',response)
        (out/'模型原始返回.md').write_text('# USTR模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n',encoding='utf-8')
        if response['finish_reason']!='stop':raise AgentOutputError('响应未正常结束，原始返回保留')
        value=validate_ustr_output(response['content'],case,samples,context)
        save_json(out/'supplement_request.json',value)
        (out/'说明与补充要求.md').write_text(render_ustr(value,case),encoding='utf-8')
        record.update(status='validated',validation_scope='结构、三税目、对应委员会引用、当前仅允许补证、无状态变化、太阳能范围；不判断语义或专家认可')
    except (ModelError,AgentOutputError) as e:record.update(status='failed',error=str(e))
    record['elapsed_seconds']=round(time.monotonic()-started,3);save_json(out/'record.json',record)
    return out,record
