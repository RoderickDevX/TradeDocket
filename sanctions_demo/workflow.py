"""第四阶段：LangGraph驱动本场真实互动，内存断点，不读取旧试跑结果。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from typing import TypedDict
from zoneinfo import ZoneInfo
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import InMemorySaver
from .agents import (demand, AgentOutputError, save_json, ROLE_TASKS, build_enterprise_request,
                     validate_enterprise_output, render_opinion)
from .case_data import load_case, initial_state, fingerprint
from .committee import build_committee_request, validate_committee_output, render_committee
from .responses import build_response_request, validate_response_output, render_response
from .recommendations import build_recommendation_request, validate_recommendation_output, render_recommendation
from .decisions import build_decision_request, validate_decision_output, render_decision
from .model import DeepSeekClient, ModelError

ROOT = Path(__file__).resolve().parent.parent
ACTORS = tuple(ROLE_TASKS)
STEPS = [(a, 'opinion') for a in ACTORS]+[('committee', 'questions')]+[(a, 'response') for a in ACTORS]+[('committee', 'recommendation'), ('ustr', 'decision')]
PHASES = {'opinion': '企业提交', 'questions': '提问与回应', 'response': '提问与回应',
          'recommendation': '委员会审查与建议', 'decision': 'USTR处置'}


class GraphState(TypedDict):
    demo: dict


def enterprise_sample(value):
    actor = value['actor_id']
    sample = {'actor_id': actor, 'label': '本场已接收的模拟企业意见，未经专家验证',
              'request': {'id': 'O_'+actor+'_REQUEST', 'action': value['action'], 'product_requests': deepcopy(value['product_requests'])},
              'enterprise_quotes': [], 'inferences': [], 'uncertainties': deepcopy(value['uncertainties'])}
    if actor == 'solarworld':
        sample['request'].update(position=value['position'], out_of_scope_requests=deepcopy(value['out_of_scope_requests']))
    for i, claim in enumerate(value['selected_enterprise_claims'], 1):
        sample['enterprise_quotes'].append({'id': f'O_{actor}_CLAIM{i}', 'quote': claim['quote'],
                                           'source_id': claim['evidence_id'], 'category': 'simulated_enterprise_quote'})
    for i, inf in enumerate(value['inferences'], 1):
        sample['inferences'].append({'id': f'O_{actor}_I{i}', 'text': inf['claim'],
                                    'evidence_ids': deepcopy(inf['evidence_ids']), 'category': 'unverified_simulated_inference'})
    return sample


def recommendation_context(value):
    return {'kind': 'unverified_simulated_recommendation_after_responses', 'enterprise_responses_available': True,
            'new_verified_evidence_added': False,
            'product_recommendations': [{'id': 'C_REC_'+p['hts'], **deepcopy(p)} for p in value['product_recommendations']],
            'cross_company_evidence_note': {'id': 'C_REC_CROSS', 'text': value['cross_company_evidence_note']},
            'lathe_evidence_note': {'id': 'C_REC_LATHE', 'text': value['lathe_evidence_note']},
            'solar_addition_review': {'id': 'C_REC_SOLAR', **deepcopy(value['solar_addition_review'])}}


def own_context(state, actor):
    own = next(s for s in state['samples'] if s['actor_id'] == actor)
    questions = [q for q in state['questions'] if q['target_actor'] == actor]
    return own, questions


def dependencies(state, actor, task):
    actions = state['action_log']
    if task == 'opinion': return []
    if task == 'questions': return [a['id'] for a in actions if a['task'] == 'opinion']
    if task == 'response': return [a['id'] for a in actions if a['task'] == 'questions' or (a['task'] == 'opinion' and a['actor_id'] == actor)]
    return [a['id'] for a in actions]


def build_live_request(case, state):
    index = state['next_index']; demand(0 <= index < len(STEPS), '当前没有可执行行动')
    actor, task = STEPS[index]
    if task == 'opinion': request = build_enterprise_request(case, actor)
    elif task == 'questions': request = build_committee_request(case, state['samples'])
    elif task == 'response': request = build_response_request(case, actor, *own_context(state, actor))
    elif task == 'recommendation': request = build_recommendation_request(case, state['samples'], state['response_samples'])
    else: request = build_decision_request(case, state['samples'], state['response_samples'], state['recommendation_context'])
    request = deepcopy(request)
    replacements = {
        '本次是单角色练习': '本次是当前教学推演',
        '本次单角色练习': '本次教学推演',
        '本次只使用所给背景及明确标为试跑的模拟企业样例': '本次只使用所给背景及本场已经接收的模拟企业意见',
        '本次只回应提供给本企业的委员会问题，输入是已保存的模拟样例': '本次只回应本场提供给本企业的委员会问题，输入是本场已接收的模拟意见',
        '这是一项已保存企业回应样例的审查练习，没有正式听证调度，也没有政策状态更新。': '这是本场企业回应后的模拟审查，由程序调度，委员会只建议而不能决定政策。',
        '不代表正式听证已经开始': '不代表真实政府听证',
        '没有企业答复': '本场尚未收到企业回应',
        '本次单角色练习读取企业初次意见': '本次教学推演读取本场企业初次意见',
        '只生成模拟处置字段，不更新正式状态，不调用其他角色。': '只生成模拟处置字段，程序核验通过后写入本场模拟状态；模型不能直接改写状态，也不代表真实政府决定。',
    }
    for old, new in replacements.items(): request['messages'][0]['content'] = request['messages'][0]['content'].replace(old, new)
    body = json.loads(request['messages'][1]['content'])
    packet = body['actor_packet']
    packet.update(stage=task, task_status='本场'+PHASES[task]+'：'+actor,
                  own_memory=deepcopy(state['actor_memories'][actor]))
    packet['demo_rules'][-1] = '当前为完整教学互动。角色只输出行动，程序核验后接收；仅USTR处置可更新本场模拟产品状态。'
    body['workflow_context'] = {'run_id': state['run_id'], 'step': index+1, 'phase': PHASES[task],
                                'input_action_ids': dependencies(state, actor, task),
                                'new_verified_evidence_added': False}
    if task == 'questions':
        body['instruction'] = '根据本场四企业已接收意见，每家提出恰好两个问题，共八题，并作逐产品初步审查。尚无企业回应，不作最终建议。'
        body['output_schema_example']['questions'] *= 2
        body['field_rules'].append('本场每家企业恰好两题，总共八题；这是教学流程设置，不是历史听证人数或法律要求。')
    request['messages'][1]['content'] = json.dumps(body, ensure_ascii=False, indent=2)
    return request


def validate_live_output(content, case, state):
    actor, task = STEPS[state['next_index']]
    if task == 'opinion': return validate_enterprise_output(content, case, actor)
    if task == 'questions':
        value = validate_committee_output(content, case, state['samples'])
        demand(len(value['questions']) == 8, '本场需要四企业各两题')
        return value
    if task == 'response': return validate_response_output(content, case, actor, *own_context(state, actor))
    if task == 'recommendation': return validate_recommendation_output(content, case, state['samples'], state['response_samples'])
    return validate_decision_output(content, case, state['samples'], state['response_samples'], state['recommendation_context'])


def apply_action(case, state, value, record_path):
    # 接收时再次检查，不能通过直接调用绕过角色、顺序或输出验证。
    validate_live_output(json.dumps(value, ensure_ascii=False), case, state)
    result = deepcopy(state); index = state['next_index']; actor, task = STEPS[index]
    event = {'id': state['run_id']+f':{index+1:02}', 'actor_id': actor, 'task': task,
             'action': value['action'], 'record': str(record_path),
             'input_action_ids': dependencies(state, actor, task)}
    if task == 'opinion':
        result['opinions'].append(deepcopy(value)); result['samples'].append(enterprise_sample(value))
        if actor == 'solarworld': result['out_of_scope_requests'] = deepcopy(value['out_of_scope_requests'])
        if len(result['opinions']) == 4: result['common_opinion_snapshot'] = deepcopy(result['samples'])
    elif task == 'questions':
        result['questions'] = [{'id': f'CQ{i}', **deepcopy(q)} for i, q in enumerate(value['questions'], 1)]
        result['reviews'].append(deepcopy(value))
    elif task == 'response':
        result['responses'].append(deepcopy(value)); lookup = {q['id']: q for q in state['questions']}
        for answer in value['answers']:
            result['response_samples'].append({'id': 'R_'+actor+'_'+answer['question_id'], 'actor_id': actor,
                'category': 'unverified_simulated_response', 'new_verified_evidence_added': False,
                'question': deepcopy(lookup[answer['question_id']]), 'answer': deepcopy(answer)})
    elif task == 'recommendation':
        result['reviews'].append(deepcopy(value)); result['recommendation_context'] = recommendation_context(value)
        for item in value['product_recommendations']:
            result['products'][item['hts']]['committee_recommendation'] = item['recommendation']
    else:
        result['decisions'].append(deepcopy(value))
        for item in value['product_decisions']:
            product = result['products'][item['hts']]
            product.update(ustr_decision=item['outcome'], remaining_gaps=deepcopy(item['remaining_gaps']))
            product['status'] = {'retain': 'retained_proposal', 'delete': 'removed_from_proposal', 'needs_more_info': 'pending_supplement'}[item['outcome']]
            product['additional_rate_pct'] = 0 if item['outcome'] == 'delete' else 25
        result['runtime_status'] = 'completed' if value['all_products_resolved'] else 'awaiting_evidence'
    if task != 'decision':
        demand(all(result['products'][code][field] == state['products'][code][field]
                   for code in state['products'] for field in ('status', 'additional_rate_pct', 'ustr_decision', 'effective_date', 'collecting_duty')),
               '非USTR行动改写了产品政策')
    demand(all(p['collecting_duty'] is False and p['effective_date'] is None for p in result['products'].values()), '模拟不能宣布真实征税')
    result['actor_memories'][actor].append({'action_id': event['id'], 'task': task, 'action': value['action']})
    result['action_log'].append(event); result['next_index'] += 1
    result.update(stage=task, stage_label=PHASES[task], current_actor=None)
    if task != 'decision': result['runtime_status'] = 'paused'
    return result


def render_live_result(value, case, state):
    actor, task = STEPS[state['next_index']]
    if task == 'opinion': text = render_opinion(value, case)
    elif task == 'questions': text = render_committee(value, case)
    elif task == 'response': text = render_response(value, case, own_context(state, actor)[1])
    elif task == 'recommendation': text = render_recommendation(value, case)
    else: text = render_decision(value, case)
    lines = text.splitlines()
    if task == 'opinion':
        lines = [line.replace('本次未提交互动程序，不改变政策状态。', '本场已接收企业申请，企业不能直接改写模拟清单。') for line in lines]
    if task == 'decision':
        lines[-1] = '程序接收后将处置写入本场模拟状态；不代表真实政策改变、税率实施或海关开始征收。'
    return '\n'.join([lines[0], '', '本场真实调用生成的模拟行动，按原始字段排版。已通过结构与权限检查，不代表真实企业或政府意见。', '']+lines[4:])+'\n'


class WorkflowSession:
    """内存检查点的逐步操作；日志保存不等于重启恢复或回放。"""
    def __init__(self, config, *, client=None, case=None, output_root=None):
        self.case = load_case() if case is None else deepcopy(case)
        self.config = config; self.client = client if client is not None else DeepSeekClient(config)
        self.available = False; self.busy = False; self.closed = False; self.attempts = {}
        now = datetime.now(ZoneInfo('Asia/Shanghai'))
        self.run_id = 'workflow_'+now.strftime('%Y%m%d_%H%M%S_%f')
        self.out = (output_root or ROOT/'records')/self.run_id; self.out.mkdir(parents=True)
        seed = initial_state(self.case)
        seed.update(run_id=self.run_id, started_at=now.isoformat(timespec='seconds'), run_started=True,
                    runtime_status='paused', model_configuration=config.public(), next_index=0,
                    samples=[], response_samples=[], recommendation_context=None)
        save_json(self.out/'case_snapshot.json', self.case)
        graph = StateGraph(GraphState); graph.add_node('advance_action', self._node)
        graph.add_edge(START, 'advance_action')
        graph.add_conditional_edges('advance_action', lambda s: 'next' if s['demo']['next_index'] < len(STEPS) else 'end',
                                    {'next': 'advance_action', 'end': END})
        self.graph = graph.compile(checkpointer=InMemorySaver(), interrupt_before=['advance_action'])
        self.graph_config = {'configurable': {'thread_id': self.run_id}, 'recursion_limit': 40}
        self.graph.invoke({'demo': seed}, self.graph_config)
        self.operations = []; self._save('started')

    @property
    def state(self): return deepcopy(self.graph.get_state(self.graph_config).values['demo'])

    def _save(self, operation):
        self.operations.append({'operation': operation, 'next_index': self.state['next_index'],
                                'model_calls': self.state['model_calls'], 'runtime_status': self.state['runtime_status']})
        save_json(self.out/'state.json', self.state)
        save_json(self.out/'operations.json', self.operations)
        self._report()

    def _report(self):
        state = self.state
        actor_labels = {a['id']: a['label'] for a in self.case['actors']}
        outcomes = {None: '尚无', 'retain': '模拟保留', 'delete': '模拟删除', 'needs_more_info': '待补充'}
        product_statuses = {'proposed': '拟议中', 'retained_proposal': '模拟保留提案', 'removed_from_proposal': '模拟删除提案税目', 'pending_supplement': '待补充材料'}
        runtime_labels = {'paused': '已保存断点，可继续', 'failed': '失败，停在当前行动',
                          'awaiting_evidence': '本轮已结束，等待新增核实材料', 'completed': '本轮已结束，三个产品均有模拟判断'}
        lines = ['# 完整多角色推演：运行过程', '', '这是一场新生成的教学推演，所有角色读取本场前序行动，没有拼接第三阶段旧样例。', '',
                 '当前状态：'+runtime_labels.get(state['runtime_status'], state['runtime_status'])+'；已接收行动：'+str(state['next_index'])+'/11；实际生成尝试：'+str(state['model_calls']), '',
                 '| 顺序 | 角色 | 环节 | 本场输入来源 | 查看结果 |', '| --- | --- | --- | --- | --- |']
        for i, action in enumerate(state['action_log'], 1):
            folder = Path(action['record']).parent
            lines.append(f"| {i} | {actor_labels[action['actor_id']]} | {PHASES[action['task']]} | {', '.join(a.rsplit(':',1)[-1] for a in action['input_action_ids']) or '起始资料及自身设定'} | [可读行动]({folder/'可读行动.md'}) · [输入]({folder/'完整输入.md'}) · [原始返回]({folder/'模型原始返回.md'}) |")
        lines.extend(['', '## 三个产品的本场模拟状态', '', '| 产品 | 委员会建议 | USTR处置 | 模拟状态 |', '| --- | --- | --- | --- |'])
        for code, p in state['products'].items():
            lines.append(f"| {p['label']} {code} | {outcomes[p['committee_recommendation']]} | {outcomes[p['ustr_decision']]} | {product_statuses[p['status']]} |")
        lines.extend(['', '范围外太阳能申请仍待另行审查；没有真实征税或实施日期。', '',
                      '待补充意味着证据不足，本轮结束后停止，不自动反复对话。失败输出保留且不接收，需显式重试。', '',
                      '暂停及继续使用本进程内的LangGraph检查点。当前记录供阅读，重启后恢复、回放和配对对照留给第五阶段。'])
        (self.out/'整场运行过程.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')

    def _node(self, graph_state):
        state = deepcopy(graph_state['demo']); index = state['next_index']; actor, task = STEPS[index]
        attempt = self.attempts.get(index, 0)+1; self.attempts[index] = attempt
        folder = self.out/f'{index+1:02}_{actor}_{task}_attempt{attempt}'; folder.mkdir()
        request = dict(model=self.config.model, **build_live_request(self.case, state))
        save_json(folder/'request.json', request)
        (folder/'完整输入.md').write_text('# 本场模型完整输入\n\n'+'\n\n'.join('## '+m['role']+'\n\n'+m['content'] for m in request['messages'])+'\n', encoding='utf-8')
        sources = [{'action_id': a['id'], 'record': a['record'], 'output_sha256': hashlib.sha256((Path(a['record']).parent/'output.json').read_bytes()).hexdigest()}
                   for a in state['action_log'] if a['id'] in dependencies(state, actor, task)]
        save_json(folder/'input_provenance.json', sources)
        record = {'run_id': self.run_id, 'step': index+1, 'actor_id': actor, 'task': task, 'attempt': attempt,
                  'case_fingerprint': fingerprint(self.case), 'configuration': self.config.public(),
                  'status': 'prepared', 'generation_attempted': False, 'input_action_ids': dependencies(state, actor, task)}
        save_json(folder/'record.json', record)
        print(json.dumps({'progress': '本场准备调用', 'step': index+1, 'actor': actor, 'task': task, 'input': str(folder/'完整输入.md')}, ensure_ascii=False), flush=True)
        started = time.monotonic()
        try:
            if not self.available:
                if self.config.model not in self.client.available_models(): raise ModelError('型号不可用，未生成')
                self.available = True
            record.update(status='calling', generation_attempted=True); save_json(folder/'record.json', record)
            state['model_calls'] += 1
            data = self.client.generate(request)
            try:
                choice = data['choices'][0]
                response = {'id': data.get('id'), 'model': data.get('model'), 'content': choice['message']['content'],
                            'finish_reason': choice.get('finish_reason'), 'usage': data.get('usage', {})}
            except (KeyError, IndexError, TypeError, AttributeError): raise ModelError('响应结构不符') from None
            record['response'] = response; save_json(folder/'response.json', response)
            (folder/'模型原始返回.md').write_text('# 本场模型原始返回\n\n```json\n'+str(response['content'])+'\n```\n', encoding='utf-8')
            if response['finish_reason'] != 'stop': raise AgentOutputError('返回被截断或未正常结束')
            value = validate_live_output(response['content'], self.case, state)
            result = apply_action(self.case, state, value, folder/'record.json')
            save_json(folder/'output.json', value)
            (folder/'可读行动.md').write_text(render_live_result(value, self.case, state), encoding='utf-8')
            record.update(status='accepted', policy_state_updated=(task == 'decision'))
        except (ModelError, AgentOutputError) as error:
            record.update(status='failed', error=str(error), policy_state_updated=False)
            result = deepcopy(state); result.update(runtime_status='failed', current_actor=actor)
            result['errors'].append({'step': index+1, 'actor_id': actor, 'error': str(error), 'record': str(folder/'record.json')})
        record['elapsed_seconds'] = round(time.monotonic()-started, 3); save_json(folder/'record.json', record)
        save_json(folder/'state_after.json', result)
        return {'demo': result}

    def advance(self, *, retry=False):
        demand(not self.busy, '已有调用正在进行，不可重复推进')
        demand(not self.closed and self.state['next_index'] < len(STEPS), '本场已停止，没有下一步')
        if self.state['runtime_status'] == 'failed':
            demand(retry, '失败后需要显式重试，不能跳过')
            demand(self.attempts.get(self.state['next_index'], 0) < 2, '同一环节最多两次尝试，本场停止')
        else: demand(not retry, '当前环节没有失败，不执行重试')
        self.busy = True
        try: self.graph.invoke(None, self.graph_config)
        finally: self.busy = False
        self._save('retry' if retry else 'advance')
        return self.state

    def pause(self):
        demand(not self.busy and not self.closed, '只能在已保存断点暂停')
        self._save('pause'); return self.state

    def close(self): self.closed = True; self._save('close')


def run_workflow(config):
    session = WorkflowSession(config)
    # 真实示范一次中途暂停和继续：暂停不产生调用、不重复已接收行动。
    session.advance(); session.pause()
    while session.state['next_index'] < len(STEPS) and session.state['runtime_status'] != 'failed':
        session.advance()
    session._save('stopped')
    return session.out, session.state


def workflow_console(config):
    session = WorkflowSession(config)
    print('逐步推演已建立。next：下一行动；pause：留在断点；status：查看进度；retry：显式重试失败行动；quit：退出。本进程结束后暂不支持恢复。', flush=True)
    while session.state['next_index'] < len(STEPS):
        try: command = input('操作：').strip().lower()
        except (EOFError, KeyboardInterrupt): command = 'quit'
        try:
            if command == 'quit': session.close(); break
            if command == 'next': session.advance()
            elif command == 'retry': session.advance(retry=True)
            elif command == 'pause': session.pause()
            elif command != 'status': print('请输入next、pause、status、retry或quit。', flush=True); continue
            print(json.dumps({'status': session.state['runtime_status'], 'accepted_actions': session.state['next_index'],
                              'model_calls': session.state['model_calls'], 'process': str(session.out/'整场运行过程.md')}, ensure_ascii=False), flush=True)
        except AgentOutputError as error: print(str(error), flush=True)
    return session.out, session.state
