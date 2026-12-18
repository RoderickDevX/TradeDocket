"""公开演示站点的持久化免费推演额度管理（HttpOnly 签名 Cookie + IP 联合限额，SQLite 落盘）。"""
from datetime import datetime
import hashlib
import hmac
from pathlib import Path
import re
import secrets
import sqlite3
from threading import RLock
import time
from zoneinfo import ZoneInfo

VISITOR_COOKIE_NAME = 'td_visitor'
_HEX32_RE = re.compile(r'^[0-9a-f]{32}$')


class PublicQuotaStore:
    """按推演场次（run_id）统计免费额度，并持久化全站每日步数兜底上限。"""

    def __init__(
        self,
        db_path: Path,
        *,
        max_free_runs: int = 3,
        max_steps_per_day: int = 200,
        max_steps_per_run: int = 40,
        secret: str | None = None,
    ):
        self.db_path = Path(db_path)
        self.max_free_runs = max(0, int(max_free_runs))
        self.max_steps_per_day = max(1, int(max_steps_per_day))
        self.max_steps_per_run = max(1, int(max_steps_per_run))
        self._lock = RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
        self._conn.execute('PRAGMA journal_mode=WAL')
        self._conn.execute('PRAGMA synchronous=NORMAL')
        self._init_schema()
        self._secret = self._load_or_init_secret(secret)

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                '''
                CREATE TABLE IF NOT EXISTS quota_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS visitor_run_grants (
                    run_id TEXT NOT NULL,
                    subject_type TEXT NOT NULL,
                    subject_key TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (run_id, subject_type, subject_key)
                );
                CREATE INDEX IF NOT EXISTS idx_visitor_run_grants_subject
                    ON visitor_run_grants (subject_type, subject_key);
                CREATE TABLE IF NOT EXISTS global_step_usage (
                    day_key TEXT PRIMARY KEY,
                    step_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS run_server_steps (
                    run_id TEXT PRIMARY KEY,
                    step_count INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                '''
            )
            self._conn.commit()

    def _load_or_init_secret(self, explicit_secret: str | None) -> str:
        cleaned = (explicit_secret or '').strip()
        if cleaned:
            return cleaned
        with self._lock:
            row = self._conn.execute(
                'SELECT value FROM quota_meta WHERE key = ?',
                ('cookie_secret',),
            ).fetchone()
            if row and row[0]:
                return str(row[0])
            generated = secrets.token_hex(32)
            self._conn.execute(
                'INSERT OR IGNORE INTO quota_meta (key, value) VALUES (?, ?)',
                ('cookie_secret', generated),
            )
            self._conn.commit()
            row = self._conn.execute(
                'SELECT value FROM quota_meta WHERE key = ?',
                ('cookie_secret',),
            ).fetchone()
            return str(row[0]) if row and row[0] else generated

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def _sign_visitor_id(self, visitor_id: str) -> str:
        sig = hmac.new(
            self._secret.encode('utf-8'),
            f'visitor:{visitor_id}'.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()[:32]
        return f'{visitor_id}.{sig}'

    def resolve_visitor(self, raw_cookie: str | None) -> tuple[str, str, bool]:
        """校验签名 Cookie；缺失或被篡改时签发新的访客 ID。"""
        text = (raw_cookie or '').strip()
        if '.' in text:
            vid, _, sig = text.partition('.')
            if _HEX32_RE.fullmatch(vid) and _HEX32_RE.fullmatch(sig):
                expected = self._sign_visitor_id(vid)
                if hmac.compare_digest(text, expected):
                    return vid, text, False
        new_id = secrets.token_hex(16)
        return new_id, self._sign_visitor_id(new_id), True

    def _ip_key(self, client_ip: str) -> str:
        normalized = (client_ip or 'unknown').strip().lower() or 'unknown'
        return hmac.new(
            self._secret.encode('utf-8'),
            f'ip:{normalized}'.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()[:32]

    @staticmethod
    def _today_key() -> str:
        return datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d')

    def _used_runs_unlocked(self, visitor_id: str, client_ip: str) -> set[str]:
        ip_key = self._ip_key(client_ip)
        rows = self._conn.execute(
            '''
            SELECT DISTINCT run_id
            FROM visitor_run_grants
            WHERE (subject_type = 'cookie' AND subject_key = ?)
               OR (subject_type = 'ip' AND subject_key = ?)
            ''',
            (visitor_id, ip_key),
        ).fetchall()
        return {str(row[0]) for row in rows}

    def _global_daily_steps_unlocked(self) -> int:
        row = self._conn.execute(
            'SELECT step_count FROM global_step_usage WHERE day_key = ?',
            (self._today_key(),),
        ).fetchone()
        return int(row[0]) if row else 0

    def _run_server_steps_unlocked(self, run_id: str) -> int:
        row = self._conn.execute(
            'SELECT step_count FROM run_server_steps WHERE run_id = ?',
            (run_id,),
        ).fetchone()
        return int(row[0]) if row else 0

    def status(self, visitor_id: str, client_ip: str) -> dict:
        with self._lock:
            used_runs = self._used_runs_unlocked(visitor_id, client_ip)
            global_used = self._global_daily_steps_unlocked()
            used_count = len(used_runs)
            return {
                'enabled': True,
                'max_free_runs': self.max_free_runs,
                'used_free_runs': used_count,
                'remaining_free_runs': max(0, self.max_free_runs - used_count),
                'used_run_ids': sorted(used_runs),
                'global_daily_steps_used': global_used,
                'global_daily_steps_limit': self.max_steps_per_day,
                'global_daily_exhausted': global_used >= self.max_steps_per_day,
                'max_steps_per_run': self.max_steps_per_run,
            }

    def check_can_start_new_run(self, visitor_id: str, client_ip: str) -> tuple[str | None, str | None, dict]:
        """新建推演或派生分叉前的免费额度检查（此时不扣次数，仅阻止已用完 3 次的访客空建目录）。"""
        with self._lock:
            st = self.status(visitor_id, client_ip)
            if st['used_free_runs'] >= self.max_free_runs:
                return (
                    'free_quota_exceeded',
                    (
                        f'免费体验额度已用完（{st["used_free_runs"]}/{self.max_free_runs} 次推演）。'
                        '请配置你自己的 DeepSeek 或兼容 OpenAI 的 API 密钥继续不限次推演'
                        '（密钥仅保存在当前浏览器，不会写入服务器）；所有已有存档回放与历史对照仍永久免费。 / '
                        f'Free demo quota reached ({st["used_free_runs"]}/{self.max_free_runs} simulations). '
                        'Configure your own DeepSeek or OpenAI-compatible API key (browser-only, never stored on server) '
                        'for unlimited live runs, or browse archived replays for free.'
                    ),
                    st,
                )
            if st['global_daily_exhausted']:
                return (
                    'global_daily_limit',
                    (
                        '今日公开演示全站免费模型额度已达上限。你可以立即配置自己的 API 密钥继续实时推演'
                        '（密钥仅保存在当前浏览器，不写入服务器），或自由回放所有已保存推演与历史对照。 / '
                        'Daily public demo server quota reached. Configure your own API key (browser-only) '
                        'to run live simulations immediately, or explore all archived replays for free.'
                    ),
                    st,
                )
            return None, None, st

    def check_server_advance(self, visitor_id: str, client_ip: str, run_id: str) -> tuple[str | None, str | None, dict]:
        """检查是否允许使用服务器免费额度推进 run_id 的下一步。"""
        with self._lock:
            st = self.status(visitor_id, client_ip)
            if st['global_daily_exhausted']:
                return (
                    'global_daily_limit',
                    (
                        '今日公开演示全站免费模型额度已达上限。你可以立即配置自己的 API 密钥继续实时推演'
                        '（密钥仅保存在当前浏览器，不写入服务器），或自由回放所有已保存推演与历史对照。 / '
                        'Daily public demo server quota reached. Configure your own API key (browser-only) '
                        'to run live simulations immediately, or explore all archived replays for free.'
                    ),
                    st,
                )
            run_steps = self._run_server_steps_unlocked(run_id)
            if run_steps >= self.max_steps_per_run:
                return (
                    'run_step_limit',
                    (
                        f'本场推演已达免费单场保护上限（{self.max_steps_per_run} 步）。'
                        '请配置你自己的 API 密钥以继续推进后续步骤。 / '
                        f'This run reached the per-run free step cap ({self.max_steps_per_run} steps). '
                        'Configure your own API key to continue.'
                    ),
                    st,
                )
            already_granted = run_id in st['used_run_ids']
            if not already_granted and st['used_free_runs'] >= self.max_free_runs:
                return (
                    'free_quota_exceeded',
                    (
                        f'免费体验额度已用完（{st["used_free_runs"]}/{self.max_free_runs} 次推演）。'
                        '请配置你自己的 DeepSeek 或兼容 OpenAI 的 API 密钥继续不限次推演'
                        '（密钥仅保存在当前浏览器，不会写入服务器）；所有已有存档回放与历史对照仍永久免费。 / '
                        f'Free demo quota reached ({st["used_free_runs"]}/{self.max_free_runs} simulations). '
                        'Configure your own DeepSeek or OpenAI-compatible API key (browser-only, never stored on server) '
                        'for unlimited live runs, or browse archived replays for free.'
                    ),
                    st,
                )
            return None, None, st

    def record_server_advance(self, visitor_id: str, client_ip: str, run_id: str) -> dict:
        """在服务器真实消耗 1 次模型调用后记录该 run_id 的授权与全站日步数。"""
        now = time.time()
        ip_key = self._ip_key(client_ip)
        day_key = self._today_key()
        with self._lock:
            self._conn.execute(
                'INSERT OR IGNORE INTO visitor_run_grants (run_id, subject_type, subject_key, created_at) VALUES (?, ?, ?, ?)',
                (run_id, 'cookie', visitor_id, now),
            )
            self._conn.execute(
                'INSERT OR IGNORE INTO visitor_run_grants (run_id, subject_type, subject_key, created_at) VALUES (?, ?, ?, ?)',
                (run_id, 'ip', ip_key, now),
            )
            self._conn.execute(
                'INSERT INTO global_step_usage (day_key, step_count) VALUES (?, 1) '
                'ON CONFLICT(day_key) DO UPDATE SET step_count = step_count + 1',
                (day_key,),
            )
            self._conn.execute(
                'INSERT INTO run_server_steps (run_id, step_count, updated_at) VALUES (?, 1, ?) '
                'ON CONFLICT(run_id) DO UPDATE SET step_count = step_count + 1, updated_at = excluded.updated_at',
                (run_id, now),
            )
            self._conn.commit()
            return self.status(visitor_id, client_ip)
