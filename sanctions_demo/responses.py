"""企业回应单角色练习：只提供本企业旧样例与向该企业提出的问题。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from .agents import AgentOutputError,demand,save_json,output_example,ROLE_TASKS
from .case_data import load_case,actor_packet,fingerprint
from .committee import load_trial_samples,validate_committee_output,reference_ids
from .model import DeepSeekClient,ModelError

ROOT=Path(__file__).resolve().parent.parent
COMMITTEE_TRIAL='committee_trial_20261009_164056_266892'
SYSTEM_PROMPT='''你扮演301教学演示中的企业角色，不代表真实企业。
本次只回应提供给本企业的委员会问题，输入是已保存的模拟样例，不代表正式听证。
只能使用所给官方背景、自己的教学设定及自己的旧模拟意见；旧模拟推论不是新增证据。
委员会要求数据不等于数据已经存在。未给出的价格弹性、业务规模、供应能力、时间窗口、HTS编码或损害数量，都必须明确说无法据现有资料提供，不得编造。
本次不联网、不检索、不承诺已提交新的文件、调查或量化数据，不补写历史结果。
每个问题分别回应；委员会一个问题含多项补证要求时，说明各项已有依据或缺口，不只重述删除/新增请求。
known_materials的quote必须来自actor_packet中材料text的连续原文，只能展示给定资料，不得把推论当原文。
explanation是模拟企业解释，必须区分定性主张、未验证推论和没有数据。引用编号正确不代表结论已证实。
证据不足时可明确说明无法回答；不得因为被提问就自动将技术成熟、短期转移困难等解释为关税无效。
维持情景中已给出的申请范围，不能代政府修改政策。SolarWorld税号未知、申请待另行审查，不支持全部税目，不混用201措施。
只输出规定JSON对象。'''


def load_response_context(case,actor_id):
    demand(actor_id in ROLE_TASKS,'未知企业')
    samples,sources=load_trial_samples(case)
    folder=ROOT/'records'/COMMITTEE_TRIAL
    record=json.loads((folder/'record.json').read_text(encoding='utf-8'))
    demand(record['case_fingerprint']==fingerprint(case) and record['status']=='validated' and record['generation_attempted'] is True,'委员会样例版本或生成状态不符')
    content=record['response']['content']
    review=validate_committee_output(content,case,samples)
    demand(json.loads((folder/'preliminary_review.json').read_text(encoding='utf-8'))==review,'委员会整理结果与原始返回不一致')
    own=next(s for s in samples if s['actor_id']==actor_id)
    questions=[{'id':f'CQ{i}',**deepcopy(q)} for i,q in enumerate(review['questions'],1) if q['target_actor']==actor_id]
    provenance={actor_id:sources[actor_id],'committee':{'record':str(folder/'record.json'),'response_id':record['response']['id'],
                'response_content_sha256':hashlib.sha256(content.encode()).hexdigest()}}
    return own,questions,provenance


def response_example(actor_id,questions):
    original=output_example(actor_id)
    position={'product_requests':original['product_requests']}
    if actor_id=='solarworld':position.update(position=original['position'],out_of_scope_requests=original['out_of_scope_requests'])
    return {'simulated':True,'actor_id':actor_id,'action':'respond_to_committee',
            'answers':[{'question_id':q['id'],'response_status':'partial_from_given_material',
                        'known_materials':[{'evidence_id':ROLE_TASKS[actor_id]['setting'],'quote':'选择本企业设定中的连续原文'}],
                        'explanation':'填写已有定性主张、未验证推论及无法提供的数据',
                        'evidence_ids':[q['id'],ROLE_TASKS[actor_id]['setting']],
                        'missing_evidence':['填写当前无法提供的具体资料']} for q in questions],
            'position_after_questions':position,'policy_state_changed':False}


def build_response_request(case,actor_id,own,questions):
    demand(own['actor_id']==actor_id and all(q['target_actor']==actor_id for q in questions),'回应输入混入其他企业问题或样例')
    packet=actor_packet(case,actor_id)
    packet['task_status']='回应已保存的委员会问题；不添加新资料或修改政策'
    packet['demo_rules'][-1]='本次仅试跑当前企业回应任务，不自动执行下一角色。'
    task={'instruction':'逐问题回答委员会补证要求。用已给资料说明可回答部分，无法提供的数量、编码、文件或证据列为缺口。申请方向与范围维持既定教学设定。',
          'actor_packet':packet,'own_previous_trial':deepcopy(own),'committee_questions':deepcopy(questions),
          'output_schema_example':response_example(actor_id,questions),
          'field_rules':[
              'simulated、actor_id、action、position_after_questions与policy_state_changed使用示例固定值。',
              'answers必须覆盖且仅覆盖提供的每个question_id，每题一次，不得生成别的企业答复。',
              'response_status只允许partial_from_given_material或not_available_in_given_material，不使用verified或completed。',
              'known_materials允许0至3项；每项只填evidence_id与quote，必须引用actor_packet的材料并逐字匹配原文。',
              'explanation为非空中文；不得把委员会的问题当成已成立事实，不能声称已提交缺少的附件或数据。',
              'evidence_ids为1至6项，至少包含对应问题编号；只能引用本企业可见材料、自己的旧样例和自己的问题。',
              'missing_evidence为1至5项非空字符串，体现问题中仍未回答的补证要求。',
          ]}
    return {'messages':[{'role':'system','content':SYSTEM_PROMPT},{'role':'user','content':json.dumps(task,ensure_ascii=False,indent=2)}],
            'max_tokens':1800,'temperature':0.2,'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}


def validate_response_output(content,case,actor_id,own,questions):
    try:value=json.loads(content)
    except (ValueError,TypeError):raise AgentOutputError('企业回应不是有效JSON') from None
    example=response_example(actor_id,questions)
    demand(isinstance(value,dict) and set(value)==set(example),'企业回应包含未知或缺失字段')
    demand(value['simulated'] is True and value['actor_id']==actor_id and value['action']=='respond_to_committee','角色身份或回应动作不符')
    demand(value['policy_state_changed'] is False and value['position_after_questions']==example['position_after_questions'],'回应越权改政策、申请范围或太阳能编码')
    packet=actor_packet(case,actor_id)
    materials={m['id']:m for m in packet['materials']}
    question_ids={q['id'] for q in questions}
    refs=reference_ids(packet,[own]) | question_ids
    answers=value['answers'];demand(isinstance(answers,list) and len(answers)==len(questions),'未逐题回应全部问题')
    seen=[]
    for answer in answers:
        demand(isinstance(answer,dict) and set(answer)==set(example['answers'][0]),'答复结构不符')
        demand(isinstance(answer['question_id'],str) and answer['question_id'] in question_ids,'回答了其他企业或未知问题');seen.append(answer['question_id'])
        demand(answer['response_status'] in ('partial_from_given_material','not_available_in_given_material'),'把未验证答复标为已核实或完成')
        known=answer['known_materials'];demand(isinstance(known,list) and len(known)<=3,'原文依据数量不符')
        for quote in known:
            demand(isinstance(quote,dict) and set(quote)=={'evidence_id','quote'},'原文依据结构不符')
            ref=quote['evidence_id'];demand(isinstance(ref,str) and ref in materials,'引用了其他企业或模拟推论作为原文')
            text=quote['quote'];demand(isinstance(text,str) and len(text.strip())>=8 and text in materials[ref]['text'],'原文引用被改写或添加数据')
        demand(isinstance(answer['explanation'],str) and answer['explanation'].strip(),'解释为空')
        cites=answer['evidence_ids'];demand(isinstance(cites,list) and 1<=len(cites)<=6 and all(isinstance(ref,str) and ref in refs for ref in cites),'答复引用其他企业、未知资料或历史结果')
        demand(answer['question_id'] in cites,'没有引用对应委员会问题')
        gaps=answer['missing_evidence'];demand(isinstance(gaps,list) and 1<=len(gaps)<=5 and all(isinstance(s,str) and s.strip() for s in gaps),'未保留补证缺口')
    demand(set(seen)==question_ids,'重复问题或遗漏问题')
    return value


def render_response(value,case,questions):
    actor_id=value['actor_id'];packet=actor_packet(case,actor_id);materials={m['id']:m for m in packet['materials']}
    lookup={q['id']:q for q in questions}
    lines=[f"# {packet['actor']['label']}：模拟回应委员会问题",'', '输入仅含本企业资料、自己的旧模拟意见和委员会对本企业的问题。解释由模型生成，原文依据逐字核对；没有新增核实证据，也未提交正式听证。','']
    for answer in value['answers']:
        lines.extend(['## '+answer['question_id']+'：委员会提问','',lookup[answer['question_id']]['text'],'','**答复状态**：'+('仅能根据现有资料部分回应' if answer['response_status']=='partial_from_given_material' else '现有资料无法提供所需信息'),'','**模拟企业解释**：','',answer['explanation'],'','**已有原文依据**：'])
        for quote in answer['known_materials']:
            kind='官方背景' if materials[quote['evidence_id']]['category']=='official_fact' else '未独立核实的企业教学设定'
            lines.extend(['',f"> {quote['quote']}",'',quote['evidence_id']+'（'+kind+'）'])
        if not answer['known_materials']:lines.append('无可直接选取的原文依据。')
        lines.extend(['','**仍缺少**：']+['- '+s for s in answer['missing_evidence']]+['','引用：'+', '.join(answer['evidence_ids']),''])
    lines.extend(['## 申请范围与政策状态',''])
    if actor_id=='solarworld':lines.append('支持301行动并申请新增太阳能电池和组件，编码未核对、待另行审查，不加入三个决定税目。')
    else:lines.append('既定申请仍为删除'+value['position_after_questions']['product_requests'][0]['hts']+'；没有政府决定。')
    lines.append('本次未修改政策状态。')
    return '\n'.join(lines)+'\n'


def run_response(config,actor_id):
    case=load_case();own,questions,provenance=load_response_context(case,actor_id)
    request=dict(model=config.model,**build_response_request(case,actor_id,own,questions))
    now=datetime.now(ZoneInfo('Asia/Shanghai'));out=ROOT/'records'/(actor_id+'_response_trial_'+now.strftime('%Y%m%d_%H%M%S_%f'));out.mkdir(parents=True)
    save_json(out/'request.json',request);save_json(out/'input_provenance.json',provenance)
    (out/'完整输入.md').write_text('# 企业回应真实调用：完整输入\n\n'+'\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n',encoding='utf-8')
    record={'stage':'第三开发阶段 企业回应单角色试跑','actor_id':actor_id,'time':now.isoformat(timespec='seconds'),
            'case_fingerprint':fingerprint(case),'configuration':config.public(),'status':'prepared','generation_attempted':False,
            'model_calls_attempted':0,'policy_state_changed':False,'workflow_started':False,'new_verified_evidence_added':False}
    save_json(out/'record.json',record);print(json.dumps({'progress':'回应完整输入已保存，准备真实调用','input':str(out/'完整输入.md')},ensure_ascii=False),flush=True)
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
        (out/'模型原始返回.md').write_text('# 企业回应模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n',encoding='utf-8')
        if response['finish_reason']!='stop':raise AgentOutputError('响应未正常结束，原始返回保留')
        value=validate_response_output(response['content'],case,actor_id,own,questions);save_json(out/'answers.json',value)
        (out/'逐题回应.md').write_text(render_response(value,case,questions),encoding='utf-8')
        record.update(status='validated',validation_scope='身份、逐题覆盖、可见引用、原文逐字匹配、未验证状态和申请边界；不判断解释真实性或是否充分回答子问题')
    except (ModelError,AgentOutputError) as e:record.update(status='failed',error=str(e))
    record['elapsed_seconds']=round(time.monotonic()-started,3);save_json(out/'record.json',record)
    return out,record
