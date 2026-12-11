"""第五阶段首步：保存独立归档、核验和离线回放；不恢复生成、不调用模型。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo
from .agents import demand, save_json
from .case_data import initial_state, fingerprint, validate_case, actor_packet
from .workflow import (STEPS, PHASES, apply_action, own_context, dependencies,
                       validate_live_output, render_live_result)

ROOT = Path(__file__).resolve().parent.parent
RUN_PATTERN = re.compile(r'workflow_\d{8}_\d{6}_\d{6}')
ATTEMPT_PATTERN = re.compile(r'(\d{2})_(tcl|best_buy|mindray|solarworld|committee|ustr)_(opinion|questions|response|recommendation|decision)_attempt([12])')
REQUIRED = ('record.json', 'request.json', 'input_provenance.json', 'state_after.json', '完整输入.md')
OPTIONAL = ('response.json', 'output.json', '模型原始返回.md', '可读行动.md')


def safe_file(root, relative):
    demand(isinstance(relative, str) and not Path(relative).is_absolute(), '归档引用必须为相对位置')
    path = root/relative
    demand('..' not in Path(relative).parts and path.resolve().is_relative_to(root.resolve()), '归档引用越过本场目录')
    demand(path.is_file(), '归档缺少文件：'+relative)
    return path


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def seed_state(case, final):
    state = initial_state(case)
    state.update(run_id=final['run_id'], started_at=final['started_at'], run_started=True,
                 runtime_status='paused', model_configuration=deepcopy(final['model_configuration']),
                 next_index=0, samples=[], response_samples=[], recommendation_context=None)
    return state


def compare_states(actual, expected):
    # 第四阶段首场的此字段为空；后来添加的是从已有samples派生的缓存，不是新证据。
    for value in (actual, expected):
        cache = value.get('common_opinion_snapshot')
        demand(cache is None or (len(value['opinions']) == 4 and cache == value['samples']), '共同意见缓存与已接收意见不符')
    a, b = deepcopy(actual), deepcopy(expected)
    a.pop('common_opinion_snapshot', None); b.pop('common_opinion_snapshot', None)
    demand(a == b, '保存的状态与已接收行动不一致')


def verify_input(case, state, request):
    actor, task = STEPS[state['next_index']]
    demand(isinstance(request, dict) and isinstance(request.get('messages'), list) and len(request['messages']) == 2, '保存的输入结构不符')
    body = json.loads(request['messages'][1]['content']); packet = body['actor_packet']
    original = actor_packet(case, actor)
    demand(packet['case'] == original['case'] and packet['actor'] == original['actor'] and packet['materials'] == original['materials']
           and packet['proposal_products'] == original['proposal_products'], '输入混入其他企业设定或改写基础资料')
    demand(packet['own_memory'] == state['actor_memories'][actor] and packet['stage'] == task, '输入记忆或阶段不属于本场当前角色')
    context = body['workflow_context']
    demand(context == {'run_id': state['run_id'], 'step': state['next_index']+1, 'phase': PHASES[task],
                        'input_action_ids': dependencies(state, actor, task), 'new_verified_evidence_added': False}, '输入的本场来源或阶段不符')
    if task == 'questions':
        demand(body['trial_samples'] == state['samples'], '委员会未读取本场意见')
        demand(packet['committee_review_instruction'] == case['conditions'][state['condition']]['committee_instruction'], '审查条件被改写')
    elif task == 'response':
        own, questions = own_context(state, actor)
        demand(body['own_previous_trial'] == own and body['committee_questions'] == questions, '企业回应未读取自身本场意见与问题')
    elif task in ('recommendation', 'decision'):
        demand(body['enterprise_trial_samples'] == state['samples'] and body['response_trial_samples'] == state['response_samples'], '审查未读取本场意见与回应')
        if task == 'decision': demand(body['committee_recommendation_context'] == state['recommendation_context'], 'USTR未读取本场委员会建议')


def verify_content(root, manifest):
    case = read_json(safe_file(root, 'case_snapshot.json')); validate_case(case)
    final = read_json(safe_file(root, 'state.json'))
    demand(RUN_PATTERN.fullmatch(final['run_id']) and final['run_id'] == manifest['run_id'], '运行编号不符')
    demand(final['case_fingerprint'] == fingerprint(case) == manifest['case_fingerprint'], '案例版本不符')
    state = seed_state(case, final); frames = [deepcopy(state)]; accepted = {}; attempt_counts = {}; call_count = 0
    events = manifest['events']; demand(isinstance(events, list), '归档行动列表不符')
    for event in events:
        record = read_json(safe_file(root, event['folder']+'/record.json'))
        demand(state['next_index'] < len(STEPS), '已结束后又出现新行动')
        actor, task = STEPS[state['next_index']]; step = state['next_index']+1
        count = attempt_counts.get(step, 0)+1; attempt_counts[step] = count
        demand(count <= 2 and record['run_id'] == final['run_id'] and record['step'] == step
               and record['actor_id'] == actor and record['task'] == task and record['attempt'] == count
               and record['case_fingerprint'] == fingerprint(case), '保存的角色、顺序或重试次数不符')
        demand(event['folder'] == f'{step:02}_{actor}_{task}_attempt{count}', '行动目录与记录不符')
        refs = dependencies(state, actor, task)
        demand(record['input_action_ids'] == refs, '调用来源与本场前序行动不一致')
        request = read_json(safe_file(root, event['folder']+'/request.json'))
        verify_input(case, state, request)
        demand(request['model'] == record['configuration']['model'] == final['model_configuration']['model'], '模型配置不一致')
        provenance = read_json(safe_file(root, event['folder']+'/input_provenance.json'))
        demand(len(provenance) == len(refs) and {p['action_id'] for p in provenance} == set(refs), '来源记录有遗漏或重复')
        for source in provenance:
            earlier = accepted[source['action_id']]
            demand(source['record'] == earlier['original_record'] and source['output_sha256'] == sha(safe_file(root, earlier['folder']+'/output.json')), '来源摘要或记录位置与前序结果不符')
        demand(type(record['generation_attempted']) is bool, '调用标记不符')
        attempted = int(record['generation_attempted']); state['model_calls'] += attempted; call_count += attempted
        if 'response' in record:
            demand(read_json(safe_file(root, event['folder']+'/response.json')) == record['response'], '独立响应记录与调用记录不一致')
        if record['status'] == 'accepted':
            demand(attempted == 1 and record['response']['finish_reason'] == 'stop', '未完整生成却标为接收')
            value = read_json(safe_file(root, event['folder']+'/output.json'))
            demand(value == json.loads(record['response']['content']), '整理输出与原始模型返回不一致')
            validate_live_output(record['response']['content'], case, state)
            state = apply_action(case, state, value, Path(event['original_record']))
            accepted[state['action_log'][-1]['id']] = event
        else:
            demand(record['status'] == 'failed' and isinstance(record.get('error'), str), '存在未完成调用，不能冒充可回放结果')
            demand(not (root/event['folder']/'output.json').exists(), '失败行动含已接收输出')
            state.update(runtime_status='failed', current_actor=actor)
            state['errors'].append({'step': step, 'actor_id': actor, 'error': record['error'], 'record': event['original_record']})
        snapshot = read_json(safe_file(root, event['folder']+'/state_after.json'))
        compare_states(snapshot, state)
        state = deepcopy(snapshot); frames.append(deepcopy(snapshot))
    compare_states(final, state)
    demand(final['model_calls'] == call_count and len(final['action_log']) == final['next_index'], '累计调用或行动数量不符')
    demand(manifest['original_generation_calls'] == call_count and manifest['replay_model_calls'] == 0, '归档统计或回放调用标记不符')
    operations = read_json(safe_file(root, 'operations.json'))
    demand(operations and operations[-1]['operation'] in ('stopped', 'close'), '运行仍未停止，先停在保存断点再归档')
    demand(operations[-1]['next_index'] == final['next_index'] and operations[-1]['model_calls'] == final['model_calls'], '操作记录与末状态不一致')
    return {'case': case, 'final_state': final, 'frames': frames, 'events': deepcopy(events),
            'original_generation_calls': call_count, 'accepted_actions': final['next_index']}


def load_archive(folder):
    folder = Path(folder).resolve(); manifest = read_json(safe_file(folder, 'manifest.json'))
    demand(manifest.get('schema_version') == '1.0' and manifest.get('locked') is True, '归档格式或保存标记不符')
    files = manifest['files']; demand(isinstance(files, dict) and files, '归档没有文件清单')
    for relative, digest in files.items(): demand(sha(safe_file(folder, relative)) == digest, '归档文件摘要不一致：'+relative)
    required = {'case_snapshot.json', 'state.json', 'operations.json'}
    for event in manifest['events']:
        required.update(event['folder']+'/'+name for name in REQUIRED)
        record = read_json(safe_file(folder, event['folder']+'/record.json'))
        if 'response' in record: required.update({event['folder']+'/response.json', event['folder']+'/模型原始返回.md'})
        if record['status'] == 'accepted': required.add(event['folder']+'/output.json')
    demand(required <= set(files), '归档清单遗漏关键文件')
    value = verify_content(folder, manifest)
    value.update(folder=folder, manifest=manifest, replay_model_calls=0)
    return value


def save_run(run_id, *, records_root=None, archives_root=None):
    demand(isinstance(run_id, str) and RUN_PATTERN.fullmatch(run_id), '请指定有效的完整运行编号')
    records_root = Path(records_root or ROOT/'records'); archives_root = Path(archives_root or ROOT/'saved_runs')
    archives_root.mkdir(parents=True, exist_ok=True); target = archives_root/run_id
    if target.exists(): load_archive(target); return target
    source = records_root/run_id
    demand(source.resolve().is_relative_to(records_root.resolve()) and source.is_dir(), '运行目录不存在或越过记录范围')
    case = read_json(safe_file(source, 'case_snapshot.json')); final = read_json(safe_file(source, 'state.json'))
    folders = sorted(p.name for p in source.iterdir() if p.is_dir() and ATTEMPT_PATTERN.fullmatch(p.name))
    original_paths = {Path(a['record']).parent.name: a['record'] for a in final['action_log']}
    original_paths.update({Path(e['record']).parent.name: e['record'] for e in final['errors']})
    demand(set(folders) == set(original_paths), '出现未接收或尚未结束的调用，不能补写或跳过')
    manifest = {'schema_version': '1.0', 'run_id': run_id, 'case_fingerprint': fingerprint(case),
                'saved_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                'locked': True, 'replay_model_calls': 0, 'original_generation_calls': final['model_calls'],
                'events': [{'folder': folder, 'original_record': original_paths[folder]} for folder in folders], 'files': {}}
    verify_content(source, manifest)
    selected = ['case_snapshot.json', 'state.json', 'operations.json']
    for folder in folders:
        selected.extend(folder+'/'+name for name in REQUIRED)
        selected.extend(folder+'/'+name for name in OPTIONAL if (source/folder/name).is_file())
    selected.extend(name for name in ('人工审阅说明.md', '运行核验与用量.json') if (source/name).is_file())
    # 先复制到临时目录，核验完成再提交；已有归档不覆盖，原始运行不修改。
    with tempfile.TemporaryDirectory(prefix='.saving_', dir=archives_root) as temporary:
        pending = Path(temporary)/run_id; pending.mkdir()
        for relative in selected:
            src = safe_file(source, relative); dst = pending/relative; dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes()); manifest['files'][relative] = sha(dst)
        save_json(pending/'manifest.json', manifest); load_archive(pending)
        demand(all(sha(safe_file(source, name)) == digest for name, digest in manifest['files'].items()), '原始运行在保存过程中变化，未提交归档')
        pending.rename(target)
    return target


class ReplaySession:
    """只移动读取位置；不创建WorkflowSession、不读取凭据、不调用生成。"""
    def __init__(self, folder): self.archive = load_archive(folder); self.position = 0
    @property
    def state(self): return deepcopy(self.archive['frames'][self.position])
    @property
    def frame_count(self): return len(self.archive['frames'])-1
    def seek(self, position):
        demand(type(position) is int and 0 <= position <= self.frame_count, '回放位置超出记录范围')
        self.position = position; return self.state
    def next(self): return self.seek(self.position+1)
    def previous(self): return self.seek(self.position-1)


def export_replay(run_id, *, archives_root=None, output_root=None, position=None):
    demand(isinstance(run_id, str) and RUN_PATTERN.fullmatch(run_id), '运行编号不符')
    session = ReplaySession(Path(archives_root or ROOT/'saved_runs')/run_id)
    current = session.frame_count if position is None else position; session.seek(current)
    now = datetime.now(ZoneInfo('Asia/Shanghai')); out = Path(output_root or ROOT/'replays')/('replay_'+now.strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir(parents=True); case = session.archive['case']; actor_labels = {a['id']: a['label'] for a in case['actors']}
    outcomes = {None: '尚无', 'retain': '模拟保留', 'delete': '模拟删除', 'needs_more_info': '待补充'}
    status_labels = {'proposed': '拟议中', 'retained_proposal': '模拟保留提案', 'removed_from_proposal': '模拟删除提案税目', 'pending_supplement': '待补充材料'}
    links = []; files = [out/f'{i:02}_回放.md' for i in range(session.frame_count+1)]
    for i, file in enumerate(files):
        state = session.seek(i)
        event = session.archive['events'][i-1] if i else None
        record = read_json(safe_file(session.archive['folder'], event['folder']+'/record.json')) if event else None
        title = '起点：尚无角色行动' if i == 0 else f"{actor_labels[record['actor_id']]}：{PHASES[record['task']]}"+('（失败，未接收）' if record['status'] == 'failed' else '')
        nav = ([f'[上一步]({files[i-1]})'] if i else [])+[f'[目录]({out/"回放入口.md"})']+([f'[下一步]({files[i+1]})'] if i < session.frame_count else [])
        lines = [f'# 记录回放 {i}/{session.frame_count}：{title}', '', '读取已保存记录；本次模型调用为0，不重新生成发言，不推进真实运行。', '', ' · '.join(nav), '',
                 f"此时已接收{state['next_index']}项行动；原运行累计生成尝试{state['model_calls']}次。", '',
                 '| 产品 | 委员会建议 | USTR处置 | 此时模拟状态 |', '| --- | --- | --- | --- |']
        for code, product in state['products'].items():
            lines.append(f"| {product['label']} {code} | {outcomes[product['committee_recommendation']]} | {outcomes[product['ustr_decision']]} | {status_labels[product['status']]} |")
        if event:
            folder = session.archive['folder']/event['folder']
            lines.extend(['', f'[保存的完整输入]({folder/"完整输入.md"}) · [调用记录]({folder/"record.json"})'])
            if 'response' in record: lines.extend(['', f'[模型原始返回]({folder/"模型原始返回.md"})'])
            if record['status'] == 'accepted':
                value = read_json(folder/'output.json'); before = deepcopy(session.archive['frames'][i-1])
                rendered = render_live_result(value, case, before).splitlines()
                lines.extend(['', '## 本步保存的行动', '']+rendered[4:])
            else: lines.extend(['', '## 本步失败，未接收', '', record['error'], '', '原始失败返回保留；回放不会重试生成。'])
        file.write_text('\n'.join(lines)+'\n', encoding='utf-8'); links.append((i, title, file))
    session.seek(current)
    summary = {'run_id': run_id, 'mode': 'saved_record_replay', 'model_calls': 0,
               'original_generation_calls': session.archive['original_generation_calls'],
               'accepted_actions': session.archive['accepted_actions'], 'attempt_frames': session.frame_count,
               'position': current, 'runtime_status_at_position': session.state['runtime_status'],
               'archive_verified': True, 'live_run_resumed': False}
    save_json(out/'replay.json', summary)
    lines = ['# 已保存推演：逐步回放入口', '', '这是记录回放，本次模型调用为0。各页显示该步当时的行动和状态，上一轮的待补充结论原样保留。', '',
             f'原运行编号：{run_id}；原生成尝试：{summary["original_generation_calls"]}次；已接收行动：{summary["accepted_actions"]}项。', '',
             f'[打开选定位置：第{current}步]({files[current]})', '', '| 回放位置 | 当时的环节 | 打开 |', '| --- | --- | --- |']
    lines.extend(f'| {i} | {title} | [第{i}步]({file}) |' for i, title, file in links)
    notes = session.archive['folder']/'人工审阅说明.md'
    if notes.is_file(): lines.extend(['', f'[原运行人工审阅说明]({notes})'])
    lines.extend(['', '归档核验了文件摘要、原始响应与输出一致性、角色输入来源和各步状态。核验不能证明专业论证正确。', '',
                  '回放可在程序重启后重新读取；它不恢复现场生成，不补充新证据。配对情景对照及历史展示门槛尚未制作。'])
    (out/'回放入口.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    return out, summary


def list_saved_runs(*, archives_root=None):
    root = Path(archives_root or ROOT/'saved_runs')
    if not root.exists(): return []
    results = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or not RUN_PATTERN.fullmatch(folder.name): continue
        try:
            archive = load_archive(folder)
            results.append({'run_id': folder.name, 'status': archive['final_state']['runtime_status'],
                            'accepted_actions': archive['accepted_actions'], 'original_generation_calls': archive['original_generation_calls'], 'verified': True})
        except (ValueError, OSError, KeyError, TypeError) as error:
            results.append({'run_id': folder.name, 'verified': False, 'error': str(error)})
    return results
