"""本机中文演示界面：逐步真实调用与已验证归档回放。"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
from threading import Lock, RLock
import time
import weakref

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .case_data import load_case, initial_state, actor_packet, CATALOG_PATH
from .cabinet import build_actor_drawer_view
from .config import (
    load_config,
    save_env_config,
    ConfigError,
    ModelConfig,
    diagnose_config_error,
    build_ephemeral_byok_config,
)
from .engine import (
    GenericSimulationSession,
    compare_paired_runs,
    create_custom_case,
    fork_block_reason,
    fork_paired_run,
    list_sibling_runs,
    list_v2_cases,
    list_v2_runs,
    resolve_step_skill,
    resolved_workflow,
    scenario_started_before_branch,
    step_scenario,
)
from .persistence import read_json
from .model import DeepSeekClient, ModelError
from .quota import PublicQuotaStore, VISITOR_COOKIE_NAME
from .replay import ReplaySession, RUN_PATTERN, ATTEMPT_PATTERN, list_saved_runs, save_run
from .tools_config import export_tools_catalog
from .workflow import WorkflowSession, STEPS, PHASES, ROOT

STATIC = Path(__file__).parent / 'static'
ARTIFACTS = {'完整输入.md', '模型原始返回.md', '可读行动.md', 'request.json', 'response.json', 'record.json', 'output.json', 'input_provenance.json', 'state_after.json'}
TASK_LABELS = {'opinion': '提交意见', 'questions': '提出问题', 'response': '回应问题', 'recommendation': '提出建议', 'decision': '模拟处置'}


class Move(BaseModel):
    retry: bool = False
    expected_index: int | None = None


class V2StartRequest(BaseModel):
    case_id: str = 'section301_2018_v2'
    condition: str = 'baseline'
    custom_variable_note: str = ''


class V2ForkRequest(BaseModel):
    condition: str = 'retaliation_and_cost'
    custom_variable_note: str = ''


class V2CustomCaseRequest(BaseModel):
    title: str
    language: str = 'zh'
    tool_id: str = 'tariff_301'
    cutoff_date: str
    simulation_mode: str = 'teaching_simulation'
    cutoff_note: str = ''
    products: list[dict]
    facts: list[dict]
    actors: list[dict]
    baseline_label: str = ''
    alt_label: str = ''


class V2ModelConfigRequest(BaseModel):
    api_key: str
    model: str = 'deepseek-flash'
    base_url: str = 'https://api.deepseek.com'


class V2ByokValidateRequest(BaseModel):
    test_connection: bool = False


class StructuredHTTPError(Exception):
    def __init__(self, status_code: int, detail: str, *, code: str = '', quota: dict | None = None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.quota = quota


V2_RUN_PATTERN = __import__('re').compile(r'v2run_\d{8}_\d{6}_\d{6}(?:_[a-zA-Z0-9_]+)?')


def fail(message, code=400):
    raise HTTPException(code, message)


def run_name(name):
    if not RUN_PATTERN.fullmatch(name): fail('运行编号无效')
    return name


def event_folders(folder):
    result = []
    for path in sorted(folder.iterdir()):
        if not path.is_dir() or not ATTEMPT_PATTERN.fullmatch(path.name): continue
        record_path = path / 'record.json'
        if not record_path.exists(): continue
        record = json.loads(record_path.read_text(encoding='utf-8'))
        if record['status'] in ('accepted', 'failed'):
            result.append({'folder': path.name, 'step': record['step'], 'actor_id': record['actor_id'],
                           'task': record['task'], 'attempt': record['attempt'], 'status': record['status']})
    return result


def references(value):
    ids = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'evidence_id' and isinstance(item, str): ids.add(item)
            elif key == 'evidence_ids' and isinstance(item, list): ids.update(i for i in item if isinstance(i, str))
            ids.update(references(item))
    elif isinstance(value, list):
        for item in value: ids.update(references(item))
    return sorted(ids)


def view(case, state, folder, events, position, *, mode, busy=False, current=None, error=None, saved=False):
    if not 0 <= position <= len(events): fail('查看位置超出记录范围')
    item = None
    if position:
        event = events[position - 1]
        path = folder / event['folder']
        record = json.loads((path / 'record.json').read_text(encoding='utf-8'))
        readable = (path / '可读行动.md').read_text(encoding='utf-8') if record['status'] == 'accepted' else '## 本步失败，未接收\n\n' + record.get('error', '调用未完成')
        value = json.loads((path / 'output.json').read_text(encoding='utf-8')) if record['status'] == 'accepted' else {}
        item = {**event, 'readable': readable, 'evidence_ids': references(value),
                'elapsed_seconds': record.get('elapsed_seconds'), 'usage': record.get('response', {}).get('usage', {}),
                'model': record.get('response', {}).get('model', record['configuration']['model']),
                'input_action_ids': record['input_action_ids'], 'error': record.get('error'),
                'files': [name for name in sorted(ARTIFACTS) if (path / name).is_file()]}
    next_index = state.get('next_index', 0)
    return {'mode': mode, 'run_id': state['run_id'], 'case': case, 'state': state,
            'events': events, 'position': position, 'frame_count': len(events), 'item': item,
            'busy': busy, 'current': current, 'service_error': error, 'saved': saved,
            'next_action': {'actor_id': STEPS[next_index][0], 'task': STEPS[next_index][1]} if next_index < len(STEPS) else None,
            'replay_model_calls': 0 if mode == 'replay' else None}


class WebService:
    def __init__(self, config_file=None, model=None, *, client=None, output_root=None, archives_root=None, runs_root=None, history_root=None, custom_cases_dir=None):
        self.config_file = config_file
        self.model = model
        self.client = client
        self.output_root = Path(output_root or ROOT / 'records')
        self.archives_root = Path(archives_root or ROOT / 'saved_runs')
        self.runs_root = Path(runs_root or ROOT / 'runs')
        self.history_root = Path(history_root or ROOT)
        self.custom_cases_dir = Path(custom_cases_dir) if custom_cases_dir else None
        self.lock = RLock()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.runs = {}
        self.v2_sessions: dict[str, GenericSimulationSession] = {}
        self.v2_advancing = Lock()

    def start(self, *, override_config: ModelConfig | None = None):
        with self.lock:
            if any(r['busy'] for r in self.runs.values()): fail('已有角色正在生成，请等待本次行动结束', 409)
            if any(not r['saved'] for r in self.runs.values()): fail('请先保存并结束当前现场推演，再开始新推演', 409)
            try:
                if override_config is not None:
                    # 仅保留无密钥元数据，避免用户自配 API Key 驻留内存或写入公开元数据
                    config = ModelConfig('', override_config.model, '', 'user_byok_header', provider=override_config.provider)
                else:
                    config = load_config(self.config_file)
                    config = replace(config, model=self._resolve_model_name(config))
                    if not config.ready:
                        fail(f'{diagnose_config_error(config)}。仍可使用已有记录回放。')
                session = WorkflowSession(config, client=self.client, output_root=self.output_root)
            except ConfigError as err:
                fail(f'{err}。仍可使用已有记录回放。')
            except (OSError, ValueError):
                fail('模型配置或运行目录不可用，请检查启动设置。')
            self.runs[session.run_id] = {'session': session, 'state': session.state, 'busy': False, 'error': None,
                                         'current': None, 'pause_requested': False, 'saved': False, 'events': []}
            return {'run_id': session.run_id}

    def get(self, name):
        run_name(name)
        if name not in self.runs: fail('此现场推演不在当前服务中。请从保存记录回放。', 404)
        return self.runs[name]

    def advance(self, name, retry, *, override_config: ModelConfig | None = None):
        with self.lock:
            run = self.get(name); state = run['state']; index = state['next_index']
            if run['busy']: fail('当前角色仍在生成，不能重复推进', 409)
            if run['saved']: fail('本场已经保存，不能继续生成', 409)
            if run['error']: fail(run['error'], 409)
            if index >= len(STEPS): fail('本轮已经结束', 409)
            if state['runtime_status'] == 'failed':
                if not retry: fail('本步失败，请使用重试操作', 409)
                if run['session'].attempts.get(index, 0) >= 2: fail('本步已尝试两次，请保存失败记录后另开推演', 409)
            elif retry: fail('当前没有失败行动，无需重试', 409)
            run['busy'] = True; run['pause_requested'] = False
            run['current'] = {'actor_id': STEPS[index][0], 'task': STEPS[index][1], 'step': index + 1,
                              'started_at': time.time(), 'attempt': run['session'].attempts.get(index, 0) + 1}
            self.executor.submit(self._work, name, retry, override_config)
            return {'status': 'generating', 'current': deepcopy(run['current'])}

    def _work(self, name, retry, override_config: ModelConfig | None = None):
        run = self.runs[name]; session = run['session']
        prev_config = session.config
        prev_client = session.client
        try:
            if override_config is not None:
                session.config = override_config
                if self.client is None:
                    session.client = DeepSeekClient(override_config)
            state = session.advance(retry=retry)
            with self.lock:
                if run['pause_requested']: session.pause()
                run['state'] = state
                run['events'] = event_folders(session.out)
        except Exception:
            # 不把配置对象、认证信息或不可核实的结果返回页面。
            with self.lock:
                run['state'] = session.state
                run['events'] = event_folders(session.out)
                run['error'] = '本步未能完整保存，已停止。请保留当前记录并检查本地服务。'
        finally:
            if override_config is not None:
                session.config = prev_config
                session.client = prev_client
            with self.lock: run['busy'] = False; run['current'] = None

    def snapshot(self, name, position=None):
        with self.lock:
            run = self.get(name); state = deepcopy(run['state']); events = deepcopy(run['events'])
            chosen = len(events) if position is None else position
            if chosen < len(events):
                if chosen == 0:
                    state = initial_state(run['session'].case)
                    state.update(run_id=name, next_index=0, model_configuration=run['state']['model_configuration'])
                else: state = json.loads((run['session'].out / events[chosen - 1]['folder'] / 'state_after.json').read_text(encoding='utf-8'))
            data = view(run['session'].case, state, run['session'].out, events, chosen, mode='live',
                        busy=run['busy'], current=deepcopy(run['current']), error=run['error'], saved=run['saved'])
            data['live_state'] = deepcopy(run['state'])
            data['retry_allowed'] = run['state']['runtime_status'] == 'failed' and run['session'].attempts.get(run['state']['next_index'], 0) < 2
            return data

    def discard(self, name):
        with self.lock:
            run = self.get(name)
            if run['busy']: fail('请等待当前行动结束后回到起点', 409)
            if run['saved']: fail('本场已经保存，请使用回放返回起点', 409)
            # End the live session without creating an archive. Original model
            # artifacts remain available on disk for project audit purposes.
            del self.runs[name]
            return {'status': 'discarded', 'run_id': name}

    def _resolve_model_name(self, cfg: ModelConfig) -> str:
        if self.model:
            return self.model
        if cfg.model:
            return cfg.model
        if cfg.provider in ('', 'deepseek'):
            return 'deepseek-flash'
        return ''

    def _v2_soft_config(self) -> ModelConfig:
        try:
            cfg = load_config(self.config_file)
            return replace(cfg, model=self._resolve_model_name(cfg))
        except ConfigError:
            return ModelConfig('', self.model or 'deepseek-flash', 'https://api.deepseek.com', '未配置')

    def _v2_config(self):
        try:
            config = load_config(self.config_file)
            config = replace(config, model=self._resolve_model_name(config))
        except ConfigError as err:
            fail(f'{err}。请点击右上角「配置模型」设置接口地址与密钥。', 400)
        if not config.ready:
            fail(f'{diagnose_config_error(config)}。请点击右上角「配置模型」填写后重试。', 400)
        return config

    def v2_get_model_config(self) -> dict:
        config_error = ''
        try:
            cfg = load_config(self.config_file)
            cfg = replace(cfg, model=self._resolve_model_name(cfg))
            if not cfg.ready and (cfg.api_key or cfg.provider):
                config_error = diagnose_config_error(cfg)
        except ConfigError as err:
            config_error = str(err)
            cfg = ModelConfig('', self.model or 'deepseek-flash', 'https://api.deepseek.com', '未配置')
        return {
            'ready': cfg.ready,
            'model': cfg.model,
            'base_url': cfg.base_url,
            'key_configured': bool(cfg.api_key),
            'provider': cfg.provider,
            'error': config_error,
        }

    def v2_save_model_config(self, api_key: str, model: str, base_url: str) -> dict:
        with self.lock:
            target = self.config_file if (self.config_file and self.config_file.parent.is_dir()) else (ROOT / '.env')
            cfg = save_env_config(target, api_key=api_key, model=model, base_url=base_url)
            self.config_file = target
            self.model = cfg.model
            for sess in self.v2_sessions.values():
                sess.close()
            self.v2_sessions.clear()
            return self.v2_get_model_config()

    def _v2_dir(self, run_id: str) -> Path:
        if not V2_RUN_PATTERN.fullmatch(run_id):
            fail('运行编号格式无效', 400)
        folder = (self.runs_root / run_id).resolve()
        if not folder.is_relative_to(self.runs_root.resolve()) or not (folder / 'manifest.json').is_file():
            fail('未找到该通用推演记录', 404)
        return folder

    def v2_get_session(self, run_id: str, *, require_ready: bool = False) -> GenericSimulationSession:
        with self.lock:
            folder = self._v2_dir(run_id)
            config = self._v2_config() if (require_ready and self.client is None) else self._v2_soft_config()
            if run_id in self.v2_sessions:
                sess = self.v2_sessions[run_id]
                if require_ready and self.client is None:
                    target_model = config.model if sess.config.config_source == 'user_byok_header' else (sess.config.model or config.model)
                    sess.config = replace(config, model=target_model)
                    sess.client = DeepSeekClient(sess.config)
                return sess
            session = GenericSimulationSession.resume(folder, config=config, client=self.client)
            self.v2_sessions[run_id] = session
            return session

    def v2_start(
        self,
        case_id: str,
        condition: str,
        custom_variable_note: str = '',
        *,
        override_config: ModelConfig | None = None,
    ) -> dict:
        with self.lock:
            config = (
                ModelConfig('', override_config.model, '', 'user_byok_header', provider=override_config.provider)
                if override_config is not None
                else self._v2_soft_config()
            )
            session = GenericSimulationSession.create(
                case_id=case_id,
                condition=condition,
                custom_variable_note=custom_variable_note,
                config=config,
                runs_root=self.runs_root,
                custom_cases_dir=self.custom_cases_dir,
                client=self.client,
            )
            self.v2_sessions[session.run_id] = session
            return self.v2_snapshot(session.run_id)

    def v2_create_case(self, payload: dict) -> dict:
        with self.lock:
            case_doc = create_custom_case(payload, custom_cases_dir=self.custom_cases_dir)
            return {'case': case_doc, 'cases': list_v2_cases(custom_cases_dir=self.custom_cases_dir)}

    def v2_snapshot(self, run_id: str) -> dict:
        folder = self._v2_dir(run_id)
        manifest = read_json(folder / 'manifest.json')
        state = read_json(folder / 'state_latest.json')
        case = read_json(folder / 'case_snapshot.json')
        steps_dir = folder / 'steps'
        step_artifacts = sorted(p.name for p in steps_dir.iterdir() if p.is_dir()) if steps_dir.is_dir() else []
        executed_skills = {action['step']: action['skill_code'] for action in state.get('action_log', [])}
        if 'scenario_timing' not in state and scenario_started_before_branch(folder, case, state):
            state['scenario_timing'] = 'from_start'
        resolved_steps = [
            {**step, 'resolved_skill': executed_skills.get(index + 1) or resolve_step_skill(step, step_scenario(case, state, index)[0])}
            for index, step in enumerate(resolved_workflow(case, state))
        ]
        snap_path = folder / 'branch_point_snapshot.json'
        has_branch = snap_path.is_file()
        snapshot = read_json(snap_path) if has_branch else None
        branch_step = snapshot['next_index'] if snapshot is not None else case.get('branch_after_index')
        return {
            'manifest': manifest,
            'state': state,
            'case': case,
            'resolved_steps': resolved_steps,
            'has_branch_point': has_branch,
            'branch_step_index': branch_step,
            'fork_block_reason': fork_block_reason(folder, case, snapshot) if snapshot is not None else None,
            'sibling_runs': list_sibling_runs(folder, self.runs_root) if has_branch else [],
            'step_folders': step_artifacts,
            'retry_allowed': state.get('runtime_status') == 'failed' and int(state.get('attempts', {}).get(str(state.get('next_index')), 0)) < 2,
        }

    def v2_advance(
        self,
        run_id: str,
        retry: bool,
        expected_index: int | None = None,
        *,
        override_config: ModelConfig | None = None,
        before_model_call=None,
        after_model_call=None,
    ) -> dict:
        if not self.v2_advancing.acquire(blocking=False):
            fail('已有推演步骤正在生成，请等待完成后再推进', 409)
        try:
            with self.lock:
                self._v2_dir(run_id)
                if before_model_call is not None:
                    before_model_call(run_id)
                session = self.v2_get_session(run_id, require_ready=(override_config is None))
                if expected_index is not None and expected_index != session.state['next_index']:
                    fail('本场进度已变化，请刷新后再推进', 409)
                calls_before = int(session.state.get('model_calls', 0))
                prev_config = session.config
                prev_client = session.client
                try:
                    if override_config is not None:
                        session.config = override_config
                        session.client = self.client if self.client is not None else DeepSeekClient(override_config)
                    session.advance(retry=retry)
                finally:
                    if override_config is not None:
                        session.config = prev_config
                        session.client = prev_client
                calls_after = int(session.state.get('model_calls', 0))
                if calls_after > calls_before and after_model_call is not None:
                    after_model_call(run_id)
                return self.v2_snapshot(run_id)
        finally:
            self.v2_advancing.release()

    def v2_fork(
        self,
        run_id: str,
        new_condition: str,
        custom_variable_note: str = '',
        *,
        override_config: ModelConfig | None = None,
    ) -> dict:
        with self.lock:
            parent_dir = self._v2_dir(run_id)
            config = (
                ModelConfig('', override_config.model, '', 'user_byok_header', provider=override_config.provider)
                if override_config is not None
                else self._v2_soft_config()
            )
            child = fork_paired_run(
                parent_run_dir=parent_dir,
                new_condition=new_condition,
                custom_variable_note=custom_variable_note,
                config=config,
                runs_root=self.runs_root,
                client=self.client,
            )
            self.v2_sessions[child.run_id] = child
            return self.v2_snapshot(child.run_id)

    def v2_lock(self, run_id: str) -> dict:
        with self.lock:
            session = self.v2_get_session(run_id)
            session.lock()
            return self.v2_snapshot(run_id)

    def v2_delete_run(self, run_id: str, *, force: bool = False) -> dict:
        with self.lock:
            folder = self._v2_dir(run_id)
            manifest = read_json(folder / 'manifest.json')
            if manifest.get('locked') and not force:
                fail('该推演场次已锁定存档，确认删除请传入 force=true', 409)
            sess = self.v2_sessions.pop(run_id, None)
            if sess is not None:
                sess.close()
            shutil.rmtree(folder)
            return {'deleted': run_id, 'runs': list_v2_runs(runs_root=self.runs_root)}

    def v2_drawer_view(self, run_id: str, actor_id: str) -> dict:
        folder = self._v2_dir(run_id)
        case = read_json(folder / 'case_snapshot.json')
        state = read_json(folder / 'state_latest.json')
        actor = next((a for a in case['actors'] if a['id'] == actor_id), None)
        if not actor:
            fail('角色不存在', 404)
        return build_actor_drawer_view(case, state['drawers'], actor, state['actor_memories'].get(actor_id, []))

    def v2_compare(self, run_a: str, run_b: str) -> dict:
        dir_a = self._v2_dir(run_a)
        dir_b = self._v2_dir(run_b)
        return compare_paired_runs(dir_a, dir_b, history_root=self.history_root)

    def v2_step_detail(self, run_id: str, step_folder: str) -> dict:
        folder = self._v2_dir(run_id)
        steps_root = (folder / 'steps').resolve()
        target = (steps_root / step_folder).resolve()
        if not target.is_relative_to(steps_root) or not target.is_dir():
            fail('步骤审计目录不存在', 404)
        return {
            'step_folder': step_folder,
            'readable_md': (target / 'readable.md').read_text(encoding='utf-8') if (target / 'readable.md').is_file() else '',
            'validation': read_json(target / 'validation.json') if (target / 'validation.json').is_file() else {},
            'response': read_json(target / 'response.json') if (target / 'response.json').is_file() else {},
            'request': read_json(target / 'request.json') if (target / 'request.json').is_file() else {},
        }


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_allowed_hosts(extra=None) -> set[str]:
    hosts = {'127.0.0.1', 'localhost', 'testserver'}
    sources = []
    env_hosts = os.environ.get('SANCTIONS_ALLOWED_HOSTS', '')
    if env_hosts:
        sources.extend(env_hosts.split(','))
    if isinstance(extra, str):
        sources.extend(extra.split(','))
    elif extra:
        sources.extend(extra)
    for item in sources:
        host = str(item or '').strip().lower()
        if host:
            hosts.add(host)
    return hosts


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


class _PublicDemoRateLimiter:
    """In-memory sliding-window limiter for public live demo endpoints."""

    def __init__(self, *, max_steps_per_hour: int = 60, max_steps_per_day: int = 200, max_creates_per_hour: int = 20):
        self.max_steps_per_hour = max_steps_per_hour
        self.max_steps_per_day = max_steps_per_day
        self.max_creates_per_hour = max_creates_per_hour
        self._lock = Lock()
        self._ip_steps: dict[str, deque[float]] = {}
        self._ip_creates: dict[str, deque[float]] = {}
        self._global_steps: deque[float] = deque()

    @staticmethod
    def _prune(bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check_step(self, client_ip: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            ip_bucket = self._ip_steps.setdefault(client_ip, deque())
            self._prune(ip_bucket, now - 3600.0)
            if len(ip_bucket) >= self.max_steps_per_hour:
                return (
                    f'当前访问频率已达公开演示上限（每小时最多推进 {self.max_steps_per_hour} 步），'
                    '请稍后再试、配置自定义 API 密钥，或浏览已有实测存档。 / '
                    f'Hourly step rate limit ({self.max_steps_per_hour}/hr) reached for your IP; '
                    'retry later or use your own API key.'
                )
            return None

    def record_step(self, client_ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            ip_bucket = self._ip_steps.setdefault(client_ip, deque())
            self._prune(ip_bucket, now - 3600.0)
            ip_bucket.append(now)
            self._prune(self._global_steps, now - 86400.0)
            self._global_steps.append(now)

    def check_and_record(self, client_ip: str, kind: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            if kind == 'step':
                self._prune(self._global_steps, now - 86400.0)
                if len(self._global_steps) >= self.max_steps_per_day:
                    return '今日公开演示全站模型推进额度已达上限，仍可自由回放所有已保存推演与历史对照，请明日再试或配置自定义 API 密钥。 / Daily public demo LLM step quota reached; use your own API key or explore archived runs.'
                ip_bucket = self._ip_steps.setdefault(client_ip, deque())
                self._prune(ip_bucket, now - 3600.0)
                if len(ip_bucket) >= self.max_steps_per_hour:
                    return f'当前访问频率已达公开演示上限（每小时最多推进 {self.max_steps_per_hour} 步），请稍后再试或浏览已有实测存档。 / Hourly step rate limit ({self.max_steps_per_hour}/hr) reached for your IP; please retry later.'
                ip_bucket.append(now)
                self._global_steps.append(now)
                return None
            if kind == 'create':
                ip_bucket = self._ip_creates.setdefault(client_ip, deque())
                self._prune(ip_bucket, now - 3600.0)
                if len(ip_bucket) >= self.max_creates_per_hour:
                    return f'当前创建频率已达公开演示上限（每小时最多新建 {self.max_creates_per_hour} 次），请稍后再试。 / Hourly creation rate limit ({self.max_creates_per_hour}/hr) reached; please retry later.'
                ip_bucket.append(now)
                return None
            return None


def _client_ip(request: Request) -> str:
    cf_ip = (request.headers.get('cf-connecting-ip') or '').strip()
    if cf_ip:
        return cf_ip
    xff = (request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
    if xff:
        return xff
    return request.client.host if request.client else 'unknown'


def _is_https_request(request: Request) -> bool:
    forwarded_proto = (request.headers.get('x-forwarded-proto') or '').split(',')[0].strip().lower()
    return request.url.scheme == 'https' or forwarded_proto == 'https'


def _resolve_quota_db_path(service: WebService, explicit_path=None) -> Path:
    if explicit_path is not None:
        return Path(explicit_path)
    env_path = (os.environ.get('SANCTIONS_PUBLIC_QUOTA_DB') or '').strip()
    if env_path:
        return Path(env_path)
    if service.runs_root.resolve() != (ROOT / 'runs').resolve():
        return service.runs_root / '.public_demo_quota.sqlite3'
    if service.output_root.resolve() != (ROOT / 'records').resolve():
        return service.output_root.parent / '.public_demo_quota.sqlite3'
    return ROOT / 'data' / 'public_demo_quota.sqlite3'


def _extract_byok_config(
    request: Request,
    *,
    enforce_public_url: bool = True,
    resolve_dns: bool = True,
    required: bool = False,
) -> ModelConfig | None:
    raw_key = (request.headers.get('x-user-api-key') or '').strip()
    raw_model = (request.headers.get('x-user-model') or '').strip()
    raw_url = (request.headers.get('x-user-base-url') or '').strip()
    has_any = bool(raw_key or raw_model or raw_url)
    if not has_any and not required:
        return None
    try:
        return build_ephemeral_byok_config(
            api_key=raw_key,
            model=raw_model,
            base_url=raw_url,
            enforce_public_url=enforce_public_url,
            resolve_dns=resolve_dns,
        )
    except ConfigError as err:
        raise StructuredHTTPError(400, str(err), code='invalid_byok_config') from None


def create_app(
    config_file=None,
    model=None,
    *,
    service=None,
    allowed_hosts=None,
    public_demo=None,
    public_allow_live=None,
    max_steps_per_hour=None,
    max_steps_per_day=None,
    max_creates_per_hour=None,
    max_free_runs=None,
    max_steps_per_run=None,
    quota_db_path=None,
    quota_secret=None,
    byok_resolve_dns=True,
):
    app = FastAPI(title='301关税教学演示', docs_url=None, redoc_url=None, openapi_url=None)
    service = service or WebService(config_file, model)
    app.state.service = service
    permitted_hosts = _parse_allowed_hosts(allowed_hosts)
    is_public_demo = _env_flag('SANCTIONS_PUBLIC_DEMO', False) if public_demo is None else bool(public_demo)
    allow_live_in_public = _env_flag('SANCTIONS_PUBLIC_ALLOW_LIVE', False) if public_allow_live is None else bool(public_allow_live)
    is_public_readonly = is_public_demo and not allow_live_in_public
    is_public_live = is_public_demo and allow_live_in_public
    effective_steps_per_day = _env_int('SANCTIONS_PUBLIC_MAX_STEPS_PER_DAY', 200) if max_steps_per_day is None else max(1, int(max_steps_per_day))
    effective_steps_per_hour = _env_int('SANCTIONS_PUBLIC_MAX_STEPS_PER_HOUR', 60) if max_steps_per_hour is None else max(1, int(max_steps_per_hour))
    effective_creates_per_hour = _env_int('SANCTIONS_PUBLIC_MAX_CREATES_PER_HOUR', 20) if max_creates_per_hour is None else max(1, int(max_creates_per_hour))
    effective_free_runs = _env_int('SANCTIONS_PUBLIC_MAX_FREE_RUNS', 3, minimum=0) if max_free_runs is None else max(0, int(max_free_runs))
    effective_steps_per_run = _env_int('SANCTIONS_PUBLIC_MAX_STEPS_PER_RUN', 40) if max_steps_per_run is None else max(1, int(max_steps_per_run))

    rate_limiter = _PublicDemoRateLimiter(
        max_steps_per_hour=effective_steps_per_hour,
        max_steps_per_day=effective_steps_per_day,
        max_creates_per_hour=effective_creates_per_hour,
    ) if is_public_demo else None
    quota_store = PublicQuotaStore(
        _resolve_quota_db_path(service, quota_db_path),
        max_free_runs=effective_free_runs,
        max_steps_per_day=effective_steps_per_day,
        max_steps_per_run=effective_steps_per_run,
        secret=quota_secret if quota_secret is not None else os.environ.get('SANCTIONS_QUOTA_SECRET'),
    ) if is_public_live else None
    app.state.quota_store = quota_store
    if quota_store is not None:
        weakref.finalize(app, quota_store.close)

    def _visitor_context(request: Request) -> tuple[str, str]:
        return (
            getattr(request.state, 'visitor_id', ''),
            getattr(request.state, 'client_ip', _client_ip(request)),
        )

    def _quota_status(request: Request) -> dict:
        if quota_store is None:
            return {'enabled': False}
        vid, ip = _visitor_context(request)
        return quota_store.status(vid, ip)

    def _request_byok(request: Request, *, required: bool = False) -> ModelConfig | None:
        return _extract_byok_config(
            request,
            enforce_public_url=is_public_demo,
            resolve_dns=bool(byok_resolve_dns),
            required=required,
        )

    def _apply_security_headers(request: Request, response, cookie_to_set: str | None = None):
        if cookie_to_set:
            response.set_cookie(
                key=VISITOR_COOKIE_NAME,
                value=cookie_to_set,
                max_age=365 * 24 * 3600,
                httponly=True,
                samesite='lax',
                secure=_is_https_request(request),
                path='/',
            )
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
        return response

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        req_host = (request.url.hostname or '').lower()
        if req_host not in permitted_hosts:
            return JSONResponse({'detail': '仅供授权域名或本机使用'}, status_code=403)
        cookie_to_set = None
        request.state.client_ip = _client_ip(request)
        if quota_store is not None:
            vid, signed_cookie, needs_set = quota_store.resolve_visitor(request.cookies.get(VISITOR_COOKIE_NAME))
            request.state.visitor_id = vid
            if needs_set:
                cookie_to_set = signed_cookie
        else:
            request.state.visitor_id = ''

        if request.method not in ('GET', 'HEAD'):
            origin = request.headers.get('origin')
            forwarded_proto = request.headers.get('x-forwarded-proto', '').split(',')[0].strip().lower()
            host_header = request.headers.get('host') or request.url.netloc
            expected_origins = {f'{request.url.scheme}://{request.url.netloc}'}
            if forwarded_proto and host_header:
                expected_origins.add(f'{forwarded_proto}://{host_header}')
            if origin and origin not in expected_origins:
                return _apply_security_headers(request, JSONResponse({'detail': '请从当前演示页面操作'}, status_code=403), cookie_to_set)
            if request.headers.get('x-demo-action') != 'local':
                return _apply_security_headers(request, JSONResponse({'detail': '操作请求缺少演示页面标记'}, status_code=403), cookie_to_set)
            if is_public_demo:
                path = request.url.path
                if path == '/api/v2/model-config':
                    return _apply_security_headers(request, JSONResponse({'detail': '公开演示模式已禁用在线修改服务器模型配置。 / Online model configuration is disabled in Public Demo mode.'}, status_code=403), cookie_to_set)
                if request.method == 'DELETE' and path.startswith('/api/v2/runs/'):
                    return _apply_security_headers(request, JSONResponse({'detail': '公开演示模式已禁用删除推演存档。 / Deleting archived runs is disabled in Public Demo mode.'}, status_code=403), cookie_to_set)
                if is_public_readonly and path.startswith('/api/'):
                    return _apply_security_headers(request, JSONResponse({'detail': '当前为公开演示只读模式：可自由浏览与回放所有已保存推演、6抽屉门禁审计与历史对照；如需发起新推演请本地部署运行。 / Public Demo (Read-Only): Explore and replay all archived simulations, 6-drawer audits, and comparisons. Deploy locally to run new live simulations.'}, status_code=403), cookie_to_set)
                if rate_limiter is not None and request.method == 'POST':
                    if path in ('/api/v2/runs', '/api/v2/cases', '/api/live', '/api/v2/byok/validate') or path.endswith('/fork'):
                        err = rate_limiter.check_and_record(request.state.client_ip, 'create')
                        if err:
                            return _apply_security_headers(request, JSONResponse({'detail': err, 'code': 'rate_limit_exceeded'}, status_code=429), cookie_to_set)
        response = await call_next(request)
        return _apply_security_headers(request, response, cookie_to_set)

    @app.exception_handler(StructuredHTTPError)
    async def structured_http_error(request, error: StructuredHTTPError):
        body = {'detail': error.detail}
        if error.code:
            body['code'] = error.code
        if error.quota is not None:
            body['quota'] = error.quota
        return JSONResponse(body, status_code=error.status_code)

    @app.exception_handler(ValueError)
    async def value_error(request, error):
        if request.url.path.startswith('/api/v2/'):
            return JSONResponse({'detail': str(error)}, status_code=400)
        return JSONResponse({'detail': '记录校验未通过，未加载该场。请检查保存记录。'}, status_code=400)

    @app.get('/')
    def index(): return FileResponse(STATIC / 'v2_home.html')

    @app.get('/stage')
    def stage_page(): return FileResponse(STATIC / 'v2.html')

    @app.get('/v2')
    def v2_page(): return FileResponse(STATIC / 'v2.html')

    @app.get('/legacy')
    def legacy_page(): return FileResponse(STATIC / 'index.html')

    @app.get('/api/case')
    def case():
        value = load_case(); catalog = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
        materials = []
        for item in value['facts'] + value['settings']:
            locator = catalog['locators'][item['review_ref']]; source = catalog['sources'][locator['source']]
            materials.append({**item, 'source': {**source, 'id': locator['source'], 'location': locator['location']}})
        return {'case': value, 'initial_state': initial_state(value), 'materials': materials,
                'configured_model': service._v2_soft_config().model, 'steps': [{'actor_id': a, 'task': t, 'label': TASK_LABELS[t], 'phase': PHASES[t]} for a, t in STEPS]}

    @app.get('/api/actors/{actor}')
    def actor(actor: str):
        value = load_case()
        if actor not in {a['id'] for a in value['actors']}: fail('角色不存在', 404)
        return actor_packet(value, actor)

    @app.get('/api/sources/{name}')
    def source(name: str):
        catalog = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
        if name not in catalog['sources']: fail('来源不存在', 404)
        path = (ROOT.parent / catalog['sources'][name]['local_path']).resolve()
        if not path.is_relative_to(ROOT.parent.resolve()) or not path.is_file(): fail('来源文件不可用', 404)
        return FileResponse(path, filename=path.name)

    @app.get('/api/saved-runs')
    def saved_runs(): return {'runs': list_saved_runs(archives_root=service.archives_root)}

    @app.get('/api/replay/{name}')
    def replay(name: str, position: int = 0):
        run_name(name); folder = service.archives_root / name
        if not folder.is_dir(): fail('保存记录不存在', 404)
        session = ReplaySession(folder); session.seek(position)
        events = []
        for e in session.archive['events']:
            r = json.loads((folder / e['folder'] / 'record.json').read_text(encoding='utf-8'))
            events.append({k: r[k] for k in ('step', 'actor_id', 'task', 'attempt', 'status')} | {'folder': e['folder']})
        return view(session.archive['case'], session.state, folder, events, position, mode='replay', saved=True)

    @app.post('/api/live')
    def start(request: Request):
        byok_cfg = _request_byok(request)
        if quota_store is not None and byok_cfg is None:
            vid, ip = _visitor_context(request)
            code, msg, st = quota_store.check_can_start_new_run(vid, ip)
            if code:
                raise StructuredHTTPError(429, msg, code=code, quota=st)
        return service.start(override_config=byok_cfg)

    @app.get('/api/live')
    def live_runs():
        with service.lock:
            return {'runs': [{'run_id': name, 'busy': run['busy'], 'saved': run['saved']}
                             for name, run in service.runs.items()]}

    @app.get('/api/live/{name}')
    def live(name: str, position: int | None = None): return service.snapshot(name, position)

    @app.post('/api/live/{name}/advance', status_code=202)
    def advance(name: str, move: Move, request: Request):
        byok_cfg = _request_byok(request)
        if quota_store is not None and byok_cfg is None:
            vid, ip = _visitor_context(request)
            code, msg, st = quota_store.check_server_advance(vid, ip, name)
            if code:
                raise StructuredHTTPError(429, msg, code=code, quota=st)
            if rate_limiter is not None:
                err = rate_limiter.check_step(ip)
                if err:
                    raise StructuredHTTPError(429, err, code='rate_limit_exceeded', quota=st)
            result = service.advance(name, move.retry)
            quota_store.record_server_advance(vid, ip, name)
            if rate_limiter is not None:
                rate_limiter.record_step(ip)
            return result
        return service.advance(name, move.retry, override_config=byok_cfg)

    @app.post('/api/live/{name}/pause')
    def pause(name: str):
        with service.lock:
            run = service.get(name)
            if run['saved']: return {'status': 'saved'}
            run['pause_requested'] = True
            if not run['busy']: run['session'].pause()
            return {'status': 'pause_after_current' if run['busy'] else 'paused'}

    @app.post('/api/live/{name}/discard')
    def discard(name: str): return service.discard(name)

    @app.post('/api/live/{name}/save')
    def save(name: str):
        with service.lock:
            run = service.get(name)
            if run['busy']: fail('请等待本次行动结束后保存', 409)
            run['session'].pause()
            run['session']._save('stopped')
            try: save_run(name, records_root=service.output_root, archives_root=service.archives_root)
            except (ValueError, OSError, KeyError, TypeError): fail('本场保存校验未通过，原记录仍保留。')
            run['saved'] = True
            return {'status': 'saved', 'run_id': name}

    @app.get('/api/files/{mode}/{name}/{folder}/{filename}')
    def file(mode: str, name: str, folder: str, filename: str):
        run_name(name)
        if filename not in ARTIFACTS or not ATTEMPT_PATTERN.fullmatch(folder): fail('文件不在允许查看的记录范围', 404)
        if mode == 'replay':
            session = ReplaySession(service.archives_root / name)
            if folder not in {e['folder'] for e in session.archive['events']}: fail('行动不存在', 404)
            root = session.archive['folder']
        elif mode == 'live':
            with service.lock:
                run = service.get(name); root = run['session'].out
        else: fail('查看模式无效', 404)
        path = (root / folder / filename).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file(): fail('文件尚未产生或不存在', 404)
        return {'filename': filename, 'text': path.read_text(encoding='utf-8')}

    @app.get('/api/v2/model-config')
    def v2_model_config_get(request: Request):
        return {
            **service.v2_get_model_config(),
            'public_demo': is_public_demo,
            'readonly': is_public_readonly,
            'byok_supported': is_public_live,
            'quota': _quota_status(request),
        }

    @app.post('/api/v2/model-config')
    def v2_model_config_post(payload: V2ModelConfigRequest):
        return service.v2_save_model_config(payload.api_key, payload.model, payload.base_url)

    @app.post('/api/v2/byok/validate')
    def v2_byok_validate(payload: V2ByokValidateRequest, request: Request):
        cfg = _request_byok(request, required=True)
        if payload.test_connection:
            try:
                client = service.client if service.client is not None else DeepSeekClient(cfg, timeout=20)
                if hasattr(client, 'connection_check'):
                    client.connection_check()
            except ModelError as err:
                raise StructuredHTTPError(400, str(err), code='byok_connection_failed') from None
        return {
            'valid': True,
            'model': cfg.model,
            'base_url': cfg.base_url,
            'provider': cfg.provider,
            'tested': bool(payload.test_connection),
        }

    @app.get('/api/v2/catalog')
    def v2_catalog():
        return {
            'catalog': export_tools_catalog(),
            'cases': list_v2_cases(custom_cases_dir=service.custom_cases_dir),
            'configured_model': service._v2_soft_config().model,
        }

    @app.post('/api/v2/cases')
    def v2_create_case(payload: V2CustomCaseRequest):
        return service.v2_create_case(payload.model_dump())

    @app.get('/api/v2/runs')
    def v2_runs():
        return {'runs': list_v2_runs(runs_root=service.runs_root)}

    @app.post('/api/v2/runs')
    def v2_start(payload: V2StartRequest, request: Request):
        byok_cfg = _request_byok(request)
        if quota_store is not None and byok_cfg is None:
            vid, ip = _visitor_context(request)
            code, msg, st = quota_store.check_can_start_new_run(vid, ip)
            if code:
                raise StructuredHTTPError(429, msg, code=code, quota=st)
        snapshot = service.v2_start(payload.case_id, payload.condition, payload.custom_variable_note, override_config=byok_cfg)
        if quota_store is not None:
            snapshot['quota'] = _quota_status(request)
        return snapshot

    @app.get('/api/v2/runs/{run_id}')
    def v2_run_detail(run_id: str, request: Request):
        snapshot = service.v2_snapshot(run_id)
        if quota_store is not None:
            snapshot['quota'] = _quota_status(request)
        return snapshot

    @app.delete('/api/v2/runs/{run_id}')
    def v2_delete_run(run_id: str, force: bool = False):
        return service.v2_delete_run(run_id, force=force)

    @app.post('/api/v2/runs/{run_id}/advance')
    def v2_advance(run_id: str, move: Move, request: Request):
        byok_cfg = _request_byok(request)
        if quota_store is not None and byok_cfg is None:
            vid, ip = _visitor_context(request)

            def _before_step(target_run_id: str) -> None:
                code, msg, st = quota_store.check_server_advance(vid, ip, target_run_id)
                if code:
                    raise StructuredHTTPError(429, msg, code=code, quota=st)
                if rate_limiter is not None:
                    err = rate_limiter.check_step(ip)
                    if err:
                        raise StructuredHTTPError(429, err, code='rate_limit_exceeded', quota=st)

            def _after_step(target_run_id: str) -> None:
                quota_store.record_server_advance(vid, ip, target_run_id)
                if rate_limiter is not None:
                    rate_limiter.record_step(ip)

            snapshot = service.v2_advance(
                run_id,
                move.retry,
                move.expected_index,
                before_model_call=_before_step,
                after_model_call=_after_step,
            )
            snapshot['quota'] = _quota_status(request)
            snapshot['billed_via'] = 'server'
            return snapshot
        snapshot = service.v2_advance(run_id, move.retry, move.expected_index, override_config=byok_cfg)
        if quota_store is not None:
            snapshot['quota'] = _quota_status(request)
            snapshot['billed_via'] = 'byok'
        return snapshot

    @app.post('/api/v2/runs/{run_id}/fork')
    def v2_fork(run_id: str, payload: V2ForkRequest, request: Request):
        byok_cfg = _request_byok(request)
        if quota_store is not None and byok_cfg is None:
            vid, ip = _visitor_context(request)
            code, msg, st = quota_store.check_can_start_new_run(vid, ip)
            if code:
                raise StructuredHTTPError(429, msg, code=code, quota=st)
        snapshot = service.v2_fork(run_id, payload.condition, payload.custom_variable_note, override_config=byok_cfg)
        if quota_store is not None:
            snapshot['quota'] = _quota_status(request)
        return snapshot

    @app.post('/api/v2/runs/{run_id}/lock')
    def v2_lock(run_id: str):
        return service.v2_lock(run_id)

    @app.get('/api/v2/runs/{run_id}/drawer-view/{actor_id}')
    def v2_drawer_view(run_id: str, actor_id: str):
        return service.v2_drawer_view(run_id, actor_id)

    @app.get('/api/v2/compare')
    def v2_compare(run_a: str, run_b: str):
        return service.v2_compare(run_a, run_b)

    @app.get('/api/v2/runs/{run_id}/steps/{step_folder}')
    def v2_step_detail(run_id: str, step_folder: str):
        return service.v2_step_detail(run_id, step_folder)

    @app.get('/api/v2/runs/{run_id}/drawers')
    def v2_drawers_audit(run_id: str):
        snapshot = service.v2_snapshot(run_id)
        locked = {run['run_id']: run['scenario_signature'] for run in snapshot['sibling_runs'] if run['locked']}
        history_unlocked = (
            not snapshot['fork_block_reason'] and bool(snapshot['case'].get('history_file'))
            and run_id in locked and len(set(locked.values())) >= 2
        )
        return {'drawers': snapshot['state'].get('drawers', {}), 'held_out_history_locked': not history_unlocked}

    app.mount('/static', StaticFiles(directory=STATIC), name='static')
    return app
