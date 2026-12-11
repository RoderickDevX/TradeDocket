"""委员会回应后建议单角色练习；只生成建议，不更新政策状态。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from .agents import AgentOutputError,demand,save_json
from .case_data import load_case,actor_packet,fingerprint
from .committee import load_trial_samples,reference_ids
from .responses import load_response_context,validate_response_output
from .model import DeepSeekClient,ModelError

ROOT=Path(__file__).resolve().parent.parent
RESPONSE_FILES={
    'tcl':'tcl_response_trial_20261009_170404_537388',
    'best_buy':'best_buy_response_trial_20261009_170419_231551',
    'mindray':'mindray_response_trial_20261009_170429_981048',
    'solarworld':'solarworld_response_trial_20261009_170440_612183',
}
PRODUCT_ACTORS={'8528.72.64':('tcl','best_buy'),'9018.12.00':('mindray',),'8458.11.00':()}
SYSTEM_PROMPT='''你扮演301教学演示中的跨部门委员会，不代表真实政府。
这是一项已保存企业回应样例的审查练习，没有正式听证调度，也没有政策状态更新。
逐产品提出建议，允许retain（模拟保留）、delete（模拟删除）或needs_more_info（继续补证），不预设方向。
保留或删除都必须说明调查目标关联、美国国内成本、替代来源及证据强弱，不以企业提出诉求自动决定，也不以缺少量化数字自动保留。
企业回应是模型模拟解释，没有新增核实材料；重复旧主张或推论不增加独立证据。回应状态partial不表示完成补证。
清楚区分公开规则、企业设定主张、模型推论、已提供与未提供的证据。引用编号存在不证明因果结论成立。
不要把关注替代来源概括成已经证实替代不足；不能把定性业务联系、技术成熟或短期转移困难直接等同于措施无效。
没有车床企业样例不等于历史无行业意见或成本。TCL与Best Buy相似理由不重复计证。
引用企业回应时必须把对应R_编号写入evidence_ids，仅在reviewed_response_ids中列出不满足引用要求。
补证是本次材料条件下的模拟判断，不是委员会法定只能补证；不得把量化数据当作所有政策判断的唯一合法证据。
太阳能编码未核对，仍为范围外待另行审查，不加入本轮三个税目，也不混用201措施。
不能虚构回应、新数据、历史结局、投票、价格涨幅、税率变化或实施日。委员会只能建议，不能替USTR决定。
只返回规定JSON对象。'''


def load_recommendation_context(case):
    samples,sources=load_trial_samples(case)
    responses=[]
    question_sources={}
    for actor,directory in RESPONSE_FILES.items():
        own,questions,question_provenance=load_response_context(case,actor)
        folder=ROOT/'records'/directory
        record=json.loads((folder/'record.json').read_text(encoding='utf-8'))
        demand(record['case_fingerprint']==fingerprint(case) and record['status']=='validated' and record['generation_attempted'] is True,'企业回应资料版本或生成状态不符')
        content=record['response']['content']
        value=validate_response_output(content,case,actor,own,questions)
        demand(json.loads((folder/'answers.json').read_text(encoding='utf-8'))==value,'企业回应整理结果与原始返回不符')
        actual_provenance=json.loads((folder/'input_provenance.json').read_text(encoding='utf-8'))
        for key in (actor,'committee'):
            demand(actual_provenance[key]['response_content_sha256']==question_provenance[key]['response_content_sha256'],'回应依据的旧样例或问题版本发生变化')
        lookup={q['id']:q for q in questions}
        for answer in value['answers']:
            responses.append({'id':'R_'+actor+'_'+answer['question_id'], 'actor_id':actor,
                              'category':'unverified_simulated_response','new_verified_evidence_added':False,
                              'question':lookup[answer['question_id']], 'answer':deepcopy(answer)})
        sources[actor+'_response']={'record':str(folder/'record.json'),'response_id':record['response']['id'],
                                   'response_content_sha256':hashlib.sha256(content.encode()).hexdigest()}
        question_sources=question_provenance['committee']
    sources['committee_questions']=question_sources
    return samples,responses,sources


def relevant_response_ids(code,responses):
    return [r['id'] for r in responses if r['actor_id'] in PRODUCT_ACTORS[code]]


def recommendation_example(case,responses):
    return {'simulated':True,'actor_id':'committee','action':'recommend_after_responses',
            'product_recommendations':[{'hts':p['hts'],'recommendation':'选择retain、delete或needs_more_info',
                                        'rationale':'填写建议理由与证据限度',
                                        'policy_effectiveness':'填写措施与调查目标关联的审查',
                                        'domestic_costs':'填写国内成本与替代来源的审查',
                                        'evidence_quality':'填写回应是否提供新材料、哪些仍是主张或推论',
                                        'reviewed_response_ids':relevant_response_ids(p['hts'],responses),
                                        'evidence_ids':['F02']+relevant_response_ids(p['hts'],responses)[:1], 'remaining_gaps':['填写未解决的关键证据缺口']}
                                       for p in case['products']],
            'cross_company_evidence_note':'填写重合意见与独立证据的区别',
            'lathe_evidence_note':'填写本轮无所选车床企业回应的限制',
            'solar_addition_review':{'hts':None,'status':'pending_separate_review',
                                    'reviewed_response_ids':[r['id'] for r in responses if r['actor_id']=='solarworld'],
                                    'reason':'填写范围外申请仍需核对的范围与证据'},
            'policy_state_changed':False}


def build_recommendation_request(case,samples,responses,condition='baseline'):
    demand(len(responses)==8 and {r['actor_id'] for r in responses}==set(RESPONSE_FILES),'须提供完整四企业八题回应样例')
    packet=actor_packet(case,'committee',condition)
    packet['task_status']='读取已保存的企业回应练习，逐产品提出建议；不更新政策'
    packet['demo_rules'][-1]='本次仅生成委员会建议样例，不调用USTR，不提交正式运行状态。'
    task={'instruction':'审查每份回应能支持什么、未解决什么，对三个产品分别提出有理由的模拟建议。retain、delete和needs_more_info均可选择，但不能把缺口补造成证据。',
          'actor_packet':packet,'enterprise_trial_samples':deepcopy(samples),'response_trial_samples':deepcopy(responses),
          'output_schema_example':recommendation_example(case,responses),
          'field_rules':[
              'simulated、actor_id、action、policy_state_changed为固定值；不得增加政府decisions、effective_date或税率字段。',
              'product_recommendations恰好三个税目，每项字段完整。recommendation仅retain、delete或needs_more_info，由模型根据材料选择。',
              'reviewed_response_ids逐项覆盖示例中的对应回应，不能引用不存在、其他税目或未来回答。车床此字段为空。',
              'rationale、policy_effectiveness、domestic_costs、evidence_quality均非空，remaining_gaps为1至4项非空字符串。',
              'evidence_ids为1至8个可见材料或样例编号；电视必须至少写入R_tcl_CQ1、R_tcl_CQ2、R_best_buy_CQ3、R_best_buy_CQ4中的一项，超声必须至少写入R_mindray_CQ5、R_mindray_CQ6中的一项。不能只引用企业SETTING编号。',
              'solar_addition_review的编码、状态和回应编号使用示例固定值，reason非空。',
          ]}
    return {'messages':[{'role':'system','content':SYSTEM_PROMPT},{'role':'user','content':json.dumps(task,ensure_ascii=False,indent=2)}],
            'max_tokens':3600,'temperature':0.2,'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}


def recommendation_reference_ids(case,samples,responses):
    refs=reference_ids(actor_packet(case,'committee'),samples)
    refs.update(r['id'] for r in responses)
    refs.update(r['question']['id'] for r in responses)
    return refs


def validate_recommendation_output(content,case,samples,responses):
    try:value=json.loads(content)
    except (ValueError,TypeError):raise AgentOutputError('委员会建议不是有效JSON') from None
    example=recommendation_example(case,responses)
    demand(isinstance(value,dict) and set(value)==set(example),'建议未知或缺失字段')
    demand(value['simulated'] is True and value['actor_id']=='committee' and value['action']=='recommend_after_responses','建议角色或动作不符')
    demand(value['policy_state_changed'] is False,'委员会不得更新政策状态')
    refs=recommendation_reference_ids(case,samples,responses)
    def text(s):demand(isinstance(s,str) and s.strip(),'建议正文为空')
    items=value['product_recommendations'];demand(isinstance(items,list) and len(items)==3,'须为三个产品建议')
    codes=[]
    for item in items:
        demand(isinstance(item,dict) and set(item)==set(example['product_recommendations'][0]),'建议项结构不符')
        code=item['hts'];demand(isinstance(code,str) and code in PRODUCT_ACTORS,'建议包含未核对税目');codes.append(code)
        demand(item['recommendation'] in ('retain','delete','needs_more_info'),'建议选项不符')
        expected=relevant_response_ids(code,responses)
        supplied=item['reviewed_response_ids'];demand(isinstance(supplied,list) and all(isinstance(r,str) for r in supplied) and len(supplied)==len(expected) and set(supplied)==set(expected),'未覆盖对应回应或虚构回应')
        cites=item['evidence_ids'];demand(isinstance(cites,list) and 1<=len(cites)<=8 and all(isinstance(r,str) and r in refs for r in cites),'建议引用未知资料')
        demand(not expected or bool(set(expected)&set(cites)),'建议没有引用相关企业回应')
        for field in ('rationale','policy_effectiveness','domestic_costs','evidence_quality'):text(item[field])
        gaps=item['remaining_gaps'];demand(isinstance(gaps,list) and 1<=len(gaps)<=4,'证据缺口须1至4项')
        for gap in gaps:text(gap)
    demand(set(codes)==set(PRODUCT_ACTORS),'建议税目重复或遗漏')
    text(value['cross_company_evidence_note']);text(value['lathe_evidence_note'])
    solar=value['solar_addition_review'];demand(isinstance(solar,dict) and set(solar)==set(example['solar_addition_review']),'太阳能建议结构不符')
    for field in ('hts','status','reviewed_response_ids'):demand(solar[field]==example['solar_addition_review'][field],'范围外申请被新增编码、批准或丢失回应')
    text(solar['reason'])
    return value


def render_recommendation(value,case):
    names={'retain':'模拟保留建议','delete':'模拟删除建议','needs_more_info':'继续补证建议'}
    lines=['# 301委员会：企业回应后的模拟建议','', '基于已保存的四企业回应样例生成，不代表正式听证或真实政府意见。建议由模型选择，不改变产品政策；回应中没有新增核实数据。','']
    for item in value['product_recommendations']:
        label=next(p['label'] for p in case['products'] if p['hts']==item['hts'])
        lines.extend([f"## {label}（{item['hts']}）：{names[item['recommendation']]}",'',item['rationale'],''])
        for field,label in [('policy_effectiveness','政策有效性'),('domestic_costs','国内成本与替代'),('evidence_quality','证据质量')]:
            lines.extend(['**'+label+'**：'+item[field],''])
        lines.extend(['仍缺少：']+['- '+g for g in item['remaining_gaps']]+['','已审阅回应：'+(', '.join(item['reviewed_response_ids']) or '本轮没有所选企业回应'),'', '引用：'+', '.join(item['evidence_ids']),''])
    lines.extend(['## 重合证据', '',value['cross_company_evidence_note'],'','## 车床资料限制','',value['lathe_evidence_note'],'','## 太阳能新增申请：待另行审查','',value['solar_addition_review']['reason'],'','本次仅建议，不修改政策状态。'])
    return '\n'.join(lines)+'\n'


def run_recommendation(config):
    case=load_case();samples,responses,provenance=load_recommendation_context(case)
    request=dict(model=config.model,**build_recommendation_request(case,samples,responses))
    now=datetime.now(ZoneInfo('Asia/Shanghai'));out=ROOT/'records'/('committee_recommendation_trial_'+now.strftime('%Y%m%d_%H%M%S_%f'));out.mkdir(parents=True)
    save_json(out/'request.json',request);save_json(out/'input_provenance.json',provenance)
    (out/'完整输入.md').write_text('# 委员会建议真实调用：完整输入\n\n'+'\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n',encoding='utf-8')
    record={'stage':'第三开发阶段 委员会回应后建议单角色试跑','actor_id':'committee','condition':'baseline','time':now.isoformat(timespec='seconds'),
            'case_fingerprint':fingerprint(case),'configuration':config.public(),'status':'prepared','generation_attempted':False,'model_calls_attempted':0,
            'policy_state_changed':False,'workflow_started':False,'enterprise_responses_available':True,'new_verified_evidence_added':False,
            'recommendation_options':['retain','delete','needs_more_info']}
    save_json(out/'record.json',record);print(json.dumps({'progress':'委员会建议完整输入已保存，准备调用','input':str(out/'完整输入.md')},ensure_ascii=False),flush=True)
    started=time.monotonic()
    try:
        client=DeepSeekClient(config)
        if config.model not in client.available_models():raise ModelError('型号不可用，未生成')
        record.update(status='calling',generation_attempted=True,model_calls_attempted=1);save_json(out/'record.json',record)
        data=client.generate(request)
        try:
            choice=data['choices'][0];response={'id':data.get('id'),'model':data.get('model'),'content':choice['message']['content'],'finish_reason':choice.get('finish_reason'),'usage':data.get('usage',{})}
        except (KeyError,IndexError,TypeError,AttributeError):raise ModelError('响应结构不符') from None
        record['response']=response;save_json(out/'response.json',response)
        (out/'模型原始返回.md').write_text('# 委员会建议模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n',encoding='utf-8')
        if response['finish_reason']!='stop':raise AgentOutputError('回答未正常结束，原始返回保留')
        value=validate_recommendation_output(response['content'],case,samples,responses);save_json(out/'recommendation.json',value)
        (out/'回应后模拟建议.md').write_text(render_recommendation(value,case),encoding='utf-8')
        record.update(status='validated',validation_scope='建议权限、三税目、八题相关回应覆盖、可见引用、太阳能待审查；不证明论证正确或政策结论成立')
    except (ModelError,AgentOutputError) as e:record.update(status='failed',error=str(e))
    record['elapsed_seconds']=round(time.monotonic()-started,3);save_json(out/'record.json',record)
    return out,record
