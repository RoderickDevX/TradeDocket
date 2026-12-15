"""第一阶段文档 02 映射：SQLite LangGraph 持久化断点、runs/<run_id>/ 磁盘存档与同源分叉。"""
from collections.abc import Iterator, Sequence
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import NamedTemporaryFile
import threading
from typing import Any
from zoneinfo import ZoneInfo

from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    WRITES_IDX_MAP,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.base import SerializerProtocol
from langchain_core.runnables import RunnableConfig

from .cabinet import RUNTIME_DRAWER_NAMES, validate_strict_cutoff_text


def now_iso() -> str:
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_bytes(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8'))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as temp:
        temporary_path = Path(temp.name)
        try:
            json.dump(value, temp, ensure_ascii=False, indent=2)
            temp.close()
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))


class SqliteCheckpointSaver(BaseCheckpointSaver[str]):
    """基于 Python 内置 sqlite3 的 LangGraph 持久化断点库，支持重启恢复。"""

    def __init__(self, db_path: Path | str, *, serde: SerializerProtocol | None = None) -> None:
        super().__init__(serde=serde)
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.executescript(
                '''
                CREATE TABLE IF NOT EXISTS checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT,
                    type TEXT NOT NULL,
                    checkpoint BLOB NOT NULL,
                    metadata_type TEXT NOT NULL,
                    metadata BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                );
                CREATE TABLE IF NOT EXISTS blobs (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    channel TEXT NOT NULL,
                    version TEXT NOT NULL,
                    type TEXT NOT NULL,
                    blob BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
                );
                CREATE TABLE IF NOT EXISTS writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    type TEXT NOT NULL,
                    value BLOB NOT NULL,
                    task_path TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                );
                CREATE TABLE IF NOT EXISTS step_results (
                    step_index INTEGER NOT NULL,
                    attempt INTEGER NOT NULL,
                    result TEXT NOT NULL,
                    PRIMARY KEY (step_index, attempt)
                );
                '''
            )
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def load_step_result(self, step_index: int, attempt: int) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                'SELECT result FROM step_results WHERE step_index=? AND attempt=?',
                (step_index, attempt),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def save_step_result(self, step_index: int, attempt: int, result: dict) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                'INSERT INTO step_results (step_index, attempt, result) VALUES (?, ?, ?)',
                (step_index, attempt, json.dumps(result, ensure_ascii=False)),
            )

    def _load_blobs(self, thread_id: str, checkpoint_ns: str, versions: ChannelVersions) -> dict[str, Any]:
        result: dict[str, Any] = {}
        with self._lock:
            cur = self.conn.cursor()
            for k, ver in versions.items():
                cur.execute(
                    'SELECT type, blob FROM blobs WHERE thread_id=? AND checkpoint_ns=? AND channel=? AND version=?',
                    (thread_id, checkpoint_ns, k, str(ver)),
                )
                row = cur.fetchone()
                if not row:
                    continue
                btype, bdata = row
                if btype == 'empty':
                    continue
                result[k] = self.serde.loads_typed((btype, bdata))
        return result

    def _load_writes(self, thread_id: str, checkpoint_ns: str, checkpoint_id: str) -> list[tuple[str, str, Any]]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(
                'SELECT task_id, channel, type, value FROM writes '
                'WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? ORDER BY idx ASC',
                (thread_id, checkpoint_ns, checkpoint_id),
            )
            return [(tid, ch, self.serde.loads_typed((vtype, vdata))) for tid, ch, vtype, vdata in cur.fetchall()]

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id: str = config['configurable']['thread_id']
        checkpoint_ns: str = config['configurable'].get('checkpoint_ns', '')
        checkpoint_id = get_checkpoint_id(config)
        with self._lock:
            cur = self.conn.cursor()
            if checkpoint_id:
                cur.execute(
                    'SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata_type, metadata '
                    'FROM checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?',
                    (thread_id, checkpoint_ns, checkpoint_id),
                )
            else:
                cur.execute(
                    'SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata_type, metadata '
                    'FROM checkpoints WHERE thread_id=? AND checkpoint_ns=? ORDER BY checkpoint_id DESC LIMIT 1',
                    (thread_id, checkpoint_ns),
                )
            row = cur.fetchone()
        if not row:
            return None
        cid, parent_cid, ctype, cdata, mtype, mdata = row
        checkpoint_: Checkpoint = self.serde.loads_typed((ctype, cdata))
        metadata = self.serde.loads_typed((mtype, mdata))
        return CheckpointTuple(
            config={'configurable': {'thread_id': thread_id, 'checkpoint_ns': checkpoint_ns, 'checkpoint_id': cid}},
            checkpoint={
                **checkpoint_,
                'channel_values': self._load_blobs(thread_id, checkpoint_ns, checkpoint_['channel_versions']),
            },
            metadata=metadata,
            pending_writes=self._load_writes(thread_id, checkpoint_ns, cid),
            parent_config=(
                {'configurable': {'thread_id': thread_id, 'checkpoint_ns': checkpoint_ns, 'checkpoint_id': parent_cid}}
                if parent_cid
                else None
            ),
        )

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        with self._lock:
            cur = self.conn.cursor()
            params: list[Any] = []
            clauses: list[str] = []
            if config:
                clauses.append('thread_id=?')
                params.append(config['configurable']['thread_id'])
                if 'checkpoint_ns' in config['configurable']:
                    clauses.append('checkpoint_ns=?')
                    params.append(config['configurable']['checkpoint_ns'])
                if cid := get_checkpoint_id(config):
                    clauses.append('checkpoint_id=?')
                    params.append(cid)
            if before and (before_cid := get_checkpoint_id(before)):
                clauses.append('checkpoint_id < ?')
                params.append(before_cid)
            sql = 'SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata_type, metadata FROM checkpoints'
            if clauses:
                sql += ' WHERE ' + ' AND '.join(clauses)
            sql += ' ORDER BY checkpoint_id DESC'
            cur.execute(sql, params)
            rows = cur.fetchall()

        emitted = 0
        for thread_id, checkpoint_ns, cid, parent_cid, ctype, cdata, mtype, mdata in rows:
            metadata = self.serde.loads_typed((mtype, mdata))
            if filter and not all(metadata.get(k) == v for k, v in filter.items()):
                continue
            if limit is not None and emitted >= limit:
                break
            emitted += 1
            checkpoint_: Checkpoint = self.serde.loads_typed((ctype, cdata))
            yield CheckpointTuple(
                config={'configurable': {'thread_id': thread_id, 'checkpoint_ns': checkpoint_ns, 'checkpoint_id': cid}},
                checkpoint={
                    **checkpoint_,
                    'channel_values': self._load_blobs(thread_id, checkpoint_ns, checkpoint_['channel_versions']),
                },
                metadata=metadata,
                pending_writes=self._load_writes(thread_id, checkpoint_ns, cid),
                parent_config=(
                    {'configurable': {'thread_id': thread_id, 'checkpoint_ns': checkpoint_ns, 'checkpoint_id': parent_cid}}
                    if parent_cid
                    else None
                ),
            )

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        c = checkpoint.copy()
        thread_id = config['configurable']['thread_id']
        checkpoint_ns = config['configurable'].get('checkpoint_ns', '')
        values: dict[str, Any] = c.pop('channel_values')  # type: ignore[misc]
        ctype, cdata = self.serde.dumps_typed(c)
        mtype, mdata = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        parent_cid = config['configurable'].get('checkpoint_id')

        with self._lock:
            cur = self.conn.cursor()
            for k, v in new_versions.items():
                btype, bdata = self.serde.dumps_typed(values[k]) if k in values else ('empty', b'')
                cur.execute(
                    'INSERT OR REPLACE INTO blobs (thread_id, checkpoint_ns, channel, version, type, blob) VALUES (?, ?, ?, ?, ?, ?)',
                    (thread_id, checkpoint_ns, k, str(v), btype, bdata),
                )
            cur.execute(
                'INSERT OR REPLACE INTO checkpoints '
                '(thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata_type, metadata) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (thread_id, checkpoint_ns, checkpoint['id'], parent_cid, ctype, cdata, mtype, mdata),
            )
            self.conn.commit()

        return {
            'configurable': {
                'thread_id': thread_id,
                'checkpoint_ns': checkpoint_ns,
                'checkpoint_id': checkpoint['id'],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = '',
    ) -> None:
        thread_id = config['configurable']['thread_id']
        checkpoint_ns = config['configurable'].get('checkpoint_ns', '')
        checkpoint_id = config['configurable']['checkpoint_id']
        with self._lock:
            cur = self.conn.cursor()
            for idx, (c, v) in enumerate(writes):
                mapped_idx = WRITES_IDX_MAP.get(c, idx)
                if mapped_idx >= 0:
                    cur.execute(
                        'SELECT 1 FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? AND task_id=? AND idx=?',
                        (thread_id, checkpoint_ns, checkpoint_id, task_id, mapped_idx),
                    )
                    if cur.fetchone() is not None:
                        continue
                vtype, vdata = self.serde.dumps_typed(v)
                cur.execute(
                    'INSERT OR REPLACE INTO writes (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value, task_path) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (thread_id, checkpoint_ns, checkpoint_id, task_id, mapped_idx, c, vtype, vdata, task_path),
                )
            self.conn.commit()

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute('DELETE FROM checkpoints WHERE thread_id=?', (thread_id,))
            cur.execute('DELETE FROM blobs WHERE thread_id=?', (thread_id,))
            cur.execute('DELETE FROM writes WHERE thread_id=?', (thread_id,))
            self.conn.commit()


def init_run_directory(
    run_dir: Path,
    *,
    run_id: str,
    case: dict,
    condition: str,
    model_name: str,
    state: dict,
    drawers: dict[str, list[dict]],
    parent_run_id: str | None = None,
    branch_point_sha256: str | None = None,
) -> dict:
    """初始化 runs/<run_id>/ 标准目录结构并写入初始状态与 5 个运行态抽屉。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / 'drawers').mkdir(exist_ok=True)
    (run_dir / 'steps').mkdir(exist_ok=True)
    manifest = {
        'schema_version': '2.0',
        'run_id': run_id,
        'case_id': case['case_id'],
        'case_fingerprint': sha256_json(case),
        'tool_id': case['tool_id'],
        'simulation_mode': case['simulation_mode'],
        'condition': condition,
        'model_name': model_name,
        'locked': False,
        'parent_run_id': parent_run_id,
        'branch_point_sha256': branch_point_sha256,
        'created_at': now_iso(),
        'updated_at': now_iso(),
        'step_count': 0,
        'runtime_status': state.get('runtime_status', 'ready'),
    }
    write_json(run_dir / 'case_snapshot.json', case)
    write_json(run_dir / 'manifest.json', manifest)
    persist_state_and_drawers(run_dir, state, drawers)
    return manifest


def persist_state_and_drawers(run_dir: Path, state: dict, drawers: dict[str, list[dict]]) -> None:
    for dname in RUNTIME_DRAWER_NAMES:
        write_json(run_dir / 'drawers' / f'{dname}.json', drawers.get(dname, []))
    manifest_path = run_dir / 'manifest.json'
    if manifest_path.is_file():
        manifest = read_json(manifest_path)
        manifest['updated_at'] = now_iso()
        manifest['step_count'] = state.get('next_index', 0)
        manifest['runtime_status'] = state.get('runtime_status', 'paused')
        manifest['locked'] = bool(state.get('locked', manifest.get('locked', False)))
        if manifest['locked'] and 'locked_at' not in manifest:
            manifest['locked_at'] = now_iso()
        write_json(manifest_path, manifest)
    write_json(run_dir / 'state_latest.json', state)


def persist_step_artifacts(
    run_dir: Path,
    *,
    step_num: int,
    actor_id: str,
    skill_code: str,
    attempt: int,
    request: dict,
    response: dict,
    validation: dict,
    readable_md: str,
) -> Path:
    step_dir = run_dir / 'steps' / f'step_{step_num:03d}_{actor_id}_{skill_code}_attempt{attempt}'
    step_dir.mkdir(parents=True, exist_ok=True)
    write_json(step_dir / 'request.json', request)
    write_json(step_dir / 'response.json', response)
    write_json(step_dir / 'validation.json', validation)
    (step_dir / 'readable.md').write_text(readable_md, encoding='utf-8')
    return step_dir


def create_branch_point_snapshot(run_dir: Path, state: dict, drawers: dict[str, list[dict]]) -> dict:
    """在共同前半段完成后生成只读分叉点快照，并锁定其 SHA-256 指纹。"""
    payload = {
        'parent_run_id': state.get('parent_run_id') or state['run_id'],
        'next_index': state['next_index'],
        'stage': state.get('stage'),
        'state': deepcopy(state),
        'drawers': deepcopy(drawers),
        'created_at': now_iso(),
    }
    digest = sha256_json({'state': state, 'drawers': drawers})
    snapshot = {'branch_point_sha256': digest, **payload}
    write_json(run_dir / 'branch_point_snapshot.json', snapshot)
    manifest_path = run_dir / 'manifest.json'
    if manifest_path.is_file():
        manifest = read_json(manifest_path)
        manifest['branch_point_sha256'] = digest
        write_json(manifest_path, manifest)
    return snapshot


def fork_run_from_branch(
    *,
    parent_run_dir: Path,
    child_run_dir: Path,
    child_run_id: str,
    new_condition: str,
    custom_variable_note: str = '',
) -> dict:
    """从父场次的 branch_point_snapshot.json 派生同源子场次。"""
    snap_path = parent_run_dir / 'branch_point_snapshot.json'
    if not snap_path.is_file():
        raise ValueError('当前场次尚未到达分叉点，无法派生对照路线')
    snapshot = read_json(snap_path)
    parent_manifest = read_json(parent_run_dir / 'manifest.json')
    case = read_json(parent_run_dir / 'case_snapshot.json')

    child_state = deepcopy(snapshot['state'])
    child_drawers = deepcopy(snapshot['drawers'])
    branch_sha = snapshot['branch_point_sha256']
    branch_idx = int(snapshot['next_index'])
    root_parent_id = snapshot.get('parent_run_id') or parent_manifest.get('parent_run_id') or parent_manifest['run_id']

    # 校验快照指纹未篡改
    if sha256_json({'state': child_state, 'drawers': child_drawers}) != branch_sha:
        raise ValueError('分叉点快照 SHA-256 指纹校验失败')

    child_state['run_id'] = child_run_id
    child_state['condition'] = new_condition
    child_state['custom_variable_note'] = (custom_variable_note or '').strip()
    validate_strict_cutoff_text(case, child_state['custom_variable_note'], loc='custom_variable_note')
    child_state['parent_run_id'] = root_parent_id
    child_state['branch_point_sha256'] = branch_sha
    child_state['locked'] = False
    if child_state.get('runtime_status') in ('completed', 'awaiting_evidence'):
        child_state['runtime_status'] = 'paused'

    manifest = init_run_directory(
        child_run_dir,
        run_id=child_run_id,
        case=case,
        condition=new_condition,
        model_name=parent_manifest['model_name'],
        state=child_state,
        drawers=child_drawers,
        parent_run_id=root_parent_id,
        branch_point_sha256=branch_sha,
    )
    # 只复制分叉点之前（step <= branch_idx）已完成的步骤审计目录
    parent_steps = parent_run_dir / 'steps'
    if parent_steps.is_dir():
        for step_folder in sorted(parent_steps.iterdir()):
            if not step_folder.is_dir():
                continue
            parts = step_folder.name.split('_')
            if len(parts) >= 2 and parts[0] == 'step' and parts[1].isdigit() and int(parts[1]) <= branch_idx:
                shutil.copytree(step_folder, child_run_dir / 'steps' / step_folder.name, dirs_exist_ok=True)
    write_json(child_run_dir / 'branch_point_snapshot.json', snapshot)
    return manifest


