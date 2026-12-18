"""公开演示免费推演限额（3 次/访客，Cookie+IP 联合 SQLite 持久化）与 BYOK 安全隔离测试。"""
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from sanctions_demo.config import (
    ConfigError,
    ModelConfig,
    build_ephemeral_byok_config,
    validate_public_https_base_url,
)
from sanctions_demo.model import DeepSeekClient
from sanctions_demo.quota import VISITOR_COOKIE_NAME
from sanctions_demo.web import WebService, create_app
try:
    from test_phase2_engine import ScriptedV2Client
except ImportError:
    from tests.test_phase2_engine import ScriptedV2Client

BASE_HEADERS = {
    'X-Demo-Action': 'local',
    'Host': 'demo.example.org',
    'Origin': 'https://demo.example.org',
    'X-Forwarded-Proto': 'https',
}


def _fake_public_getaddrinfo(host, port, *_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', int(port or 443)))]


def _fake_private_getaddrinfo(host, port, *_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('169.254.169.254', int(port or 443)))]


class _FakeHTTPResponse:
    def __init__(self, body: dict):
        self._raw = json.dumps(body, ensure_ascii=False).encode('utf-8')

    def read(self, _limit: int = -1) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class PublicQuotaAndByokTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.quota_db = self.root / 'quota.sqlite3'
        self.server_env = self.root / '.env'
        self.server_env.write_text(
            'DEEPSEEK_API_KEY=sk-server-master-secret\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n',
            encoding='utf-8',
        )

    def _make_service(self, *, client=None, config_file=None):
        svc = WebService(
            config_file=config_file if config_file is not None else self.server_env,
            client=client,
            output_root=self.root / 'records',
            archives_root=self.root / 'archives',
            runs_root=self.root / 'runs',
            custom_cases_dir=self.root / 'custom_cases',
        )
        self.addCleanup(lambda: svc.executor.shutdown(wait=True))
        return svc

    def _make_public_client(
        self,
        *,
        service=None,
        max_free_runs=3,
        max_steps_per_day=200,
        max_steps_per_hour=60,
        max_creates_per_hour=40,
        max_steps_per_run=40,
        byok_resolve_dns=False,
    ):
        svc = service or self._make_service(client=ScriptedV2Client())
        app = create_app(
            service=svc,
            allowed_hosts=['demo.example.org'],
            public_demo=True,
            public_allow_live=True,
            max_free_runs=max_free_runs,
            max_steps_per_day=max_steps_per_day,
            max_steps_per_hour=max_steps_per_hour,
            max_creates_per_hour=max_creates_per_hour,
            max_steps_per_run=max_steps_per_run,
            quota_db_path=self.quota_db,
            byok_resolve_dns=byok_resolve_dns,
        )
        return TestClient(app, base_url='https://demo.example.org'), svc

    def test_ssrf_public_url_validation(self):
        blocked_urls = [
            'http://api.deepseek.com',
            'https://localhost/v1',
            'https://foo.localhost/v1',
            'https://127.0.0.1/v1',
            'https://[::1]/v1',
            'https://10.0.0.5/v1',
            'https://172.16.0.10/v1',
            'https://192.168.1.1/v1',
            'https://169.254.169.254/latest/meta-data',
            'https://metadata.google.internal/v1',
            'https://internal-redis/v1',
            'https://mybox.local/v1',
        ]
        for url in blocked_urls:
            with self.subTest(url=url):
                with self.assertRaises(ConfigError):
                    validate_public_https_base_url(url, resolve_dns=False)

        with patch('sanctions_demo.config.socket.getaddrinfo', side_effect=_fake_private_getaddrinfo):
            with self.assertRaises(ConfigError):
                validate_public_https_base_url('https://rebind.example.org/v1', resolve_dns=True)

        with patch('sanctions_demo.config.socket.getaddrinfo', side_effect=_fake_public_getaddrinfo):
            self.assertEqual(
                validate_public_https_base_url('https://api.openai.com/v1/', resolve_dns=True),
                'https://api.openai.com/v1',
            )

        with self.assertRaises(ConfigError) as ctx:
            build_ephemeral_byok_config(
                api_key='sk-secret-do-not-echo\nbad',
                model='gpt-4o-mini',
                base_url='https://api.openai.com/v1',
                resolve_dns=False,
            )
        self.assertNotIn('sk-secret-do-not-echo', str(ctx.exception))

    def test_three_free_runs_quota_fork_and_persistence_across_cookie_ip_restart(self):
        http, _ = self._make_public_client(max_free_runs=3, max_steps_per_day=50)
        ip1 = {**BASE_HEADERS, 'CF-Connecting-IP': '203.0.113.10'}

        # Initial status issues signed HttpOnly visitor cookie and reports 3/3 free runs
        cfg_res = http.get('/api/v2/model-config', headers=ip1)
        self.assertEqual(cfg_res.status_code, 200)
        self.assertIn(VISITOR_COOKIE_NAME, cfg_res.cookies)
        set_cookie_hdr = cfg_res.headers.get('set-cookie', '').lower()
        self.assertIn('httponly', set_cookie_hdr)
        self.assertIn('secure', set_cookie_hdr)
        cfg = cfg_res.json()
        self.assertTrue(cfg['byok_supported'])
        self.assertEqual(cfg['quota']['remaining_free_runs'], 3)
        self.assertEqual(cfg['quota']['used_free_runs'], 0)
        saved_cookie = cfg_res.cookies.get(VISITOR_COOKIE_NAME)

        # Creating Run 1 and Run 4 (unused) does NOT deduct quota yet
        r1 = http.post('/api/v2/runs', headers=ip1, json={'case_id': 'section301_2018_v2', 'condition': 'baseline'}).json()['manifest']['run_id']
        r_unused = http.post('/api/v2/runs', headers=ip1, json={'case_id': 'section301_2018_v2', 'condition': 'baseline'}).json()['manifest']['run_id']
        self.assertEqual(http.get('/api/v2/model-config', headers=ip1).json()['quota']['used_free_runs'], 0)

        # Invalid advance (wrong expected_index / invalid retry) NEVER deducts quota
        self.assertEqual(http.post(f'/api/v2/runs/{r1}/advance', headers=ip1, json={'retry': False, 'expected_index': 5}).status_code, 409)
        self.assertEqual(http.post(f'/api/v2/runs/{r1}/advance', headers=ip1, json={'retry': True}).status_code, 400)
        self.assertEqual(http.get('/api/v2/model-config', headers=ip1).json()['quota']['used_free_runs'], 0)

        # Advancing Run 1 to branch point (step 1..branch_step_index): only deducts 1 free run total!
        r1_snap = http.get(f'/api/v2/runs/{r1}', headers=ip1).json()
        branch_steps = int(r1_snap['branch_step_index'])
        for _ in range(branch_steps):
            adv = http.post(f'/api/v2/runs/{r1}/advance', headers=ip1, json={'retry': False})
            self.assertEqual(adv.status_code, 200)
            self.assertNotIn('set-cookie', adv.headers)
            self.assertEqual(adv.json()['quota']['used_free_runs'], 1)
            self.assertEqual(adv.json()['quota']['remaining_free_runs'], 2)

        # Forking Run 1 creates Run 2; creating the fork does NOT deduct until its first advance
        fork_res = http.post(f'/api/v2/runs/{r1}/fork', headers=ip1, json={'condition': 'retaliation_and_cost'})
        self.assertEqual(fork_res.status_code, 200)
        r2 = fork_res.json()['manifest']['run_id']
        self.assertEqual(http.get('/api/v2/model-config', headers=ip1).json()['quota']['used_free_runs'], 1)

        # Advancing Run 2 (fork) counts as run #2 (2/3 used, 1 left)
        adv2 = http.post(f'/api/v2/runs/{r2}/advance', headers=ip1, json={'retry': False})
        self.assertEqual(adv2.status_code, 200)
        self.assertEqual(adv2.json()['quota']['used_free_runs'], 2)
        self.assertEqual(adv2.json()['quota']['remaining_free_runs'], 1)

        # Starting & advancing Run 3 uses the 3rd and final free run (3/3 used, 0 left)
        r3 = http.post('/api/v2/runs', headers=ip1, json={'case_id': 'section301_2018_v2', 'condition': 'baseline'}).json()['manifest']['run_id']
        adv3 = http.post(f'/api/v2/runs/{r3}/advance', headers=ip1, json={'retry': False})
        self.assertEqual(adv3.status_code, 200)
        self.assertEqual(adv3.json()['quota']['used_free_runs'], 3)
        self.assertEqual(adv3.json()['quota']['remaining_free_runs'], 0)

        # Run 3 is ALREADY granted -> can still finish its remaining steps!
        adv3_step2 = http.post(f'/api/v2/runs/{r3}/advance', headers=ip1, json={'retry': False})
        self.assertEqual(adv3_step2.status_code, 200)
        self.assertEqual(adv3_step2.json()['quota']['used_free_runs'], 3)

        # Starting a 4th new run OR forking OR advancing the previously-created unstarted run -> 429 free_quota_exceeded!
        blocked_start = http.post('/api/v2/runs', headers=ip1, json={'case_id': 'section301_2018_v2', 'condition': 'baseline'})
        self.assertEqual(blocked_start.status_code, 429)
        self.assertEqual(blocked_start.json()['code'], 'free_quota_exceeded')
        self.assertEqual(blocked_start.json()['quota']['remaining_free_runs'], 0)

        blocked_fork = http.post(f'/api/v2/runs/{r1}/fork', headers=ip1, json={'condition': 'domestic_cost_focus'})
        self.assertEqual(blocked_fork.status_code, 429)
        self.assertEqual(blocked_fork.json()['code'], 'free_quota_exceeded')

        blocked_unused = http.post(f'/api/v2/runs/{r_unused}/advance', headers=ip1, json={'retry': False})
        self.assertEqual(blocked_unused.status_code, 429)
        self.assertEqual(blocked_unused.json()['code'], 'free_quota_exceeded')

        # Read-only browsing/replay/audit remains 100% free!
        self.assertEqual(http.get(f'/api/v2/runs/{r1}', headers=ip1).status_code, 200)
        self.assertEqual(http.get(f'/api/v2/runs/{r1}/drawers', headers=ip1).status_code, 200)
        self.assertEqual(http.get('/api/v2/catalog', headers=ip1).status_code, 200)

        # Fresh client (cleared cookies) on SAME IP is still blocked!
        fresh_same_ip, _ = self._make_public_client(max_free_runs=3, max_steps_per_day=50)
        res_same_ip = fresh_same_ip.post('/api/v2/runs', headers=ip1, json={'case_id': 'section301_2018_v2'})
        self.assertEqual(res_same_ip.status_code, 429)
        self.assertEqual(res_same_ip.json()['code'], 'free_quota_exceeded')

        # Fresh client (simulating server restart!) with SAME cookie on DIFFERENT IP is ALSO still blocked!
        restarted_diff_ip, _ = self._make_public_client(max_free_runs=3, max_steps_per_day=50)
        restarted_diff_ip.cookies.set(VISITOR_COOKIE_NAME, saved_cookie)
        ip2 = {**BASE_HEADERS, 'CF-Connecting-IP': '198.51.100.77'}
        res_diff_ip = restarted_diff_ip.post('/api/v2/runs', headers=ip2, json={'case_id': 'section301_2018_v2'})
        self.assertEqual(res_diff_ip.status_code, 429)
        self.assertEqual(res_diff_ip.json()['code'], 'free_quota_exceeded')
        self.assertEqual(res_diff_ip.json()['quota']['global_daily_steps_used'], branch_steps + 3)

    def test_byok_bypasses_exhausted_quota_and_never_persists_secret(self):
        # Even when server .env has NO API key and max_free_runs=0, BYOK works end-to-end with real DeepSeekClient!
        empty_env = self.root / 'empty.env'
        empty_env.write_text('DEEPSEEK_API_KEY=\nDEEPSEEK_MODEL=deepseek-flash\n', encoding='utf-8')
        svc = self._make_service(client=None, config_file=empty_env)
        http, svc = self._make_public_client(service=svc, max_free_runs=0, max_steps_per_day=1, byok_resolve_dns=True)

        user_secret = 'sk-byok-super-secret-9999'
        byok_hdrs = {
            **BASE_HEADERS,
            'CF-Connecting-IP': '203.0.113.55',
            'X-User-API-Key': user_secret,
            'X-User-Model': 'gpt-4o-mini',
            'X-User-Base-URL': 'https://api.openai.com/v1',
        }

        # Without BYOK, blocked immediately by 0/0 quota
        no_byok_hdrs = {**BASE_HEADERS, 'CF-Connecting-IP': '203.0.113.55'}
        blocked = http.post('/api/v2/runs', headers=no_byok_hdrs, json={'case_id': 'section301_2018_v2'})
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json()['code'], 'free_quota_exceeded')

        # Validate endpoint enforces SSRF and never echoes key
        bad_ssrf = http.post(
            '/api/v2/byok/validate',
            headers={**byok_hdrs, 'X-User-Base-URL': 'https://127.0.0.1/v1'},
            json={'test_connection': False},
        )
        self.assertEqual(bad_ssrf.status_code, 400)
        self.assertEqual(bad_ssrf.json()['code'], 'invalid_byok_config')
        self.assertNotIn(user_secret, bad_ssrf.text)

        scripted = ScriptedV2Client()
        captured = {}

        def fake_open(req, timeout=45):
            captured['url'] = req.full_url
            captured['auth'] = req.get_header('Authorization')
            body = json.loads(req.data.decode('utf-8'))
            captured['model'] = body.get('model')
            return _FakeHTTPResponse(scripted.generate(body))

        with patch('sanctions_demo.config.socket.getaddrinfo', side_effect=_fake_public_getaddrinfo):
            val = http.post('/api/v2/byok/validate', headers=byok_hdrs, json={'test_connection': False})
            self.assertEqual(val.status_code, 200)
            self.assertTrue(val.json()['valid'])
            self.assertEqual(val.json()['model'], 'gpt-4o-mini')
            self.assertNotIn(user_secret, val.text)

            created = http.post('/api/v2/runs', headers=byok_hdrs, json={'case_id': 'section301_2018_v2', 'condition': 'baseline'})
            self.assertEqual(created.status_code, 200)
            run_id = created.json()['manifest']['run_id']

            with patch.object(DeepSeekClient, '_request', autospec=True, side_effect=lambda self_c, ep, payload=None: (
                captured.update({
                    'url': self_c.config.base_url + ep,
                    'auth': 'Bearer ' + self_c.config.api_key,
                    'model': (payload or {}).get('model'),
                }) or scripted.generate(payload)
            )):
                adv = http.post(f'/api/v2/runs/{run_id}/advance', headers=byok_hdrs, json={'retry': False})
                self.assertEqual(adv.status_code, 200)
                self.assertEqual(adv.json()['billed_via'], 'byok')
                self.assertEqual(adv.json()['quota']['used_free_runs'], 0)
                self.assertEqual(adv.json()['quota']['global_daily_steps_used'], 0)

        self.assertEqual(captured['url'], 'https://api.openai.com/v1/chat/completions')
        self.assertEqual(captured['auth'], f'Bearer {user_secret}')
        self.assertEqual(captured['model'], 'gpt-4o-mini')

        # Verify ZERO retention of user_secret in session memory, .env, run files, or SQLite DB!
        cached_sess = svc.v2_sessions[run_id]
        self.assertEqual(cached_sess.config.api_key, '')
        self.assertNotIn(user_secret, empty_env.read_text(encoding='utf-8'))
        self.assertNotIn(user_secret.encode('utf-8'), self.quota_db.read_bytes())
        run_dir = self.root / 'runs' / run_id
        for file_path in run_dir.rglob('*'):
            if file_path.is_file():
                self.assertNotIn(user_secret.encode('utf-8'), file_path.read_bytes(), f'Secret leaked into {file_path}')

    def test_invalid_byok_never_silently_falls_back_to_server_quota(self):
        http, _ = self._make_public_client(max_free_runs=3)
        hdrs = {
            **BASE_HEADERS,
            'CF-Connecting-IP': '203.0.113.88',
            'X-User-API-Key': 'sk-some-key',
            'X-User-Model': 'gpt-4o-mini',
            'X-User-Base-URL': 'http://insecure.example.com/v1',
        }
        res = http.post('/api/v2/runs', headers=hdrs, json={'case_id': 'section301_2018_v2'})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()['code'], 'invalid_byok_config')
        self.assertEqual(http.get('/api/v2/model-config', headers={**BASE_HEADERS, 'CF-Connecting-IP': '203.0.113.88'}).json()['quota']['used_free_runs'], 0)

    def test_global_daily_cap_blocks_new_visitor_until_byok(self):
        http, _ = self._make_public_client(max_free_runs=3, max_steps_per_day=1)
        ip1 = {**BASE_HEADERS, 'CF-Connecting-IP': '203.0.113.1'}
        ip2 = {**BASE_HEADERS, 'CF-Connecting-IP': '203.0.113.2'}

        r1 = http.post('/api/v2/runs', headers=ip1, json={'case_id': 'section301_2018_v2'}).json()['manifest']['run_id']
        self.assertEqual(http.post(f'/api/v2/runs/{r1}/advance', headers=ip1, json={'retry': False}).status_code, 200)

        # Visitor 2 has 3/3 personal runs left, but global daily cap (1) is exhausted!
        http2, _ = self._make_public_client(max_free_runs=3, max_steps_per_day=1)
        res = http2.post('/api/v2/runs', headers=ip2, json={'case_id': 'section301_2018_v2'})
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.json()['code'], 'global_daily_limit')

        # Visitor 2 supplies BYOK -> succeeds immediately!
        byok_ip2 = {
            **ip2,
            'X-User-API-Key': 'sk-visitor2-own-key',
            'X-User-Model': 'deepseek-chat',
            'X-User-Base-URL': 'https://api.deepseek.com',
        }
        created = http2.post('/api/v2/runs', headers=byok_ip2, json={'case_id': 'section301_2018_v2'})
        self.assertEqual(created.status_code, 200)
        r2 = created.json()['manifest']['run_id']
        adv = http2.post(f'/api/v2/runs/{r2}/advance', headers=byok_ip2, json={'retry': False})
        self.assertEqual(adv.status_code, 200)
        self.assertEqual(adv.json()['billed_via'], 'byok')

    def test_frontend_static_assets_serve_byok_helper(self):
        http, _ = self._make_public_client()
        hdrs = {'Host': 'demo.example.org'}
        home = http.get('/', headers=hdrs)
        self.assertEqual(home.status_code, 200)
        self.assertIn('/static/byok.js', home.text)
        stage = http.get('/stage', headers=hdrs)
        self.assertEqual(stage.status_code, 200)
        self.assertIn('/static/byok.js', stage.text)
        byok_js = http.get('/static/byok.js', headers=hdrs)
        self.assertEqual(byok_js.status_code, 200)
        self.assertIn('TradeDocketBYOK', byok_js.text)


if __name__ == '__main__':
    unittest.main()
