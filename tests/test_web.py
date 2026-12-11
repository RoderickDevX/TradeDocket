"""页面接口边界检查；人工客户端只用于测试，不作为推演成果。"""
import json
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sanctions_demo.web import WebService, create_app
from sanctions_demo.config import ModelConfig
from sanctions_demo.model import ModelError
from test_workflow import FakeClient

HEADERS = {'X-Demo-Action': 'local'}


class BlockingClient(FakeClient):
    def __init__(self):
        super().__init__(); self.entered = Event(); self.release = Event()
    def generate(self, request):
        self.entered.set(); self.release.wait(5)
        return super().generate(request)


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.client = BlockingClient()
        root = Path(self.temp.name)
        self.service = WebService(client=self.client, output_root=root/'records', archives_root=root/'archives', model='fake')
        self.addCleanup(lambda: self.service.executor.shutdown(wait=True))
        self.http = TestClient(create_app(service=self.service))
        self.config = patch('sanctions_demo.web.load_config', return_value=ModelConfig('test-private-key', 'fake', 'https://api.deepseek.com', 'test'))
        self.config.start(); self.addCleanup(self.config.stop)

    def post(self, path, **kwargs): return self.http.post(path, headers=HEADERS, **kwargs)
    def start(self):
        r = self.post('/api/live'); self.assertEqual(r.status_code, 200)
        return r.json()['run_id']
    def wait(self, run):
        until = time.monotonic()+5
        while time.monotonic()<until:
            value = self.http.get('/api/live/'+run).json()
            if not value['busy']: return value
            time.sleep(.02)
        self.fail('test action did not finish')

    def test_double_click_blocked_pause_and_single_action(self):
        run = self.start(); path='/api/live/'+run
        self.assertEqual(self.post(path+'/advance', json={'retry':False}).status_code,202)
        self.assertTrue(self.client.entered.wait(2))
        self.assertEqual(self.post(path+'/advance', json={'retry':False}).status_code,409)
        busy=self.http.get(path).json();self.assertTrue(busy['busy']);self.assertEqual(busy['frame_count'],0)
        self.assertEqual(self.post(path+'/save').status_code,409)
        self.assertEqual(self.post(path+'/pause').json()['status'],'pause_after_current')
        self.client.release.set();value=self.wait(run)
        self.assertEqual(value['state']['next_index'],1);self.assertEqual(len(self.client.requests),1)
        self.assertEqual(self.http.get(path+'?position=0').json()['state']['next_index'],0)

    def test_failure_retry_limit_and_partial_archive(self):
        self.client.release.set();self.client.fail_next=True;run=self.start();path='/api/live/'+run
        self.post(path+'/advance',json={'retry':False});failed=self.wait(run)
        self.assertEqual(failed['state']['runtime_status'],'failed');self.assertTrue(failed['retry_allowed'])
        self.assertEqual(self.post(path+'/advance',json={'retry':False}).status_code,409)
        self.client.illegal_next=True
        self.post(path+'/advance',json={'retry':True});failed=self.wait(run)
        self.assertFalse(failed['retry_allowed']);self.assertEqual(failed['frame_count'],2)
        self.assertEqual(self.post(path+'/advance',json={'retry':True}).status_code,409)
        self.assertEqual(self.post(path+'/save').status_code,200)
        with patch('sanctions_demo.web.load_config',side_effect=AssertionError('replay must not read config')):
            replay=self.http.get('/api/replay/'+run+'?position=2')
        self.assertEqual(replay.status_code,200);self.assertEqual(replay.json()['replay_model_calls'],0)
        self.assertEqual(len(self.client.requests),2)

    def test_replay_original_and_no_model_connection(self):
        original=Path(__file__).resolve().parent.parent/'saved_runs'
        service=WebService(archives_root=original)
        self.addCleanup(lambda:service.executor.shutdown(wait=True))
        http=TestClient(create_app(service=service));name='workflow_20261009_180524_833197'
        with patch('sanctions_demo.web.load_config',side_effect=AssertionError('no config')):
            value=http.get('/api/replay/'+name+'?position=11').json()
            self.assertEqual(value['state']['next_index'],11)
            self.assertEqual(value['replay_model_calls'],0)
            self.assertTrue(all(p['ustr_decision']=='needs_more_info' for p in value['state']['products'].values()))
            folder=value['item']['folder']
            self.assertEqual(http.get(f'/api/files/replay/{name}/{folder}/request.json').status_code,200)

    def test_discard_ends_live_session_without_creating_archive(self):
        self.client.release.set();run=self.start();path='/api/live/'+run
        self.post(path+'/advance',json={'retry':False});self.wait(run)
        self.assertEqual(self.post(path+'/discard').status_code,200)
        self.assertEqual(self.http.get('/api/live').json()['runs'],[])
        self.assertEqual(self.http.get('/api/saved-runs').json()['runs'],[])
        self.assertEqual(self.http.get(path).status_code,404)
        self.assertEqual(self.post(path+'/save').status_code,404)
        self.assertEqual(self.post(path+'/advance',json={'retry':False}).status_code,404)
        self.assertEqual(len(self.client.requests),1)
        new=self.start()
        self.assertNotEqual(new,run)
        self.assertEqual(self.http.get('/api/live/'+new).json()['state']['model_calls'],0)

    def test_discard_rejects_busy_and_saved_sessions(self):
        run=self.start();path='/api/live/'+run
        self.post(path+'/advance',json={'retry':False});self.assertTrue(self.client.entered.wait(2))
        self.assertEqual(self.post(path+'/discard').status_code,409)
        self.assertTrue(self.http.get(path).json()['busy'])
        self.client.release.set();self.wait(run)
        self.assertEqual(self.post(path+'/save').status_code,200)
        self.assertEqual(self.post(path+'/discard').status_code,409)
        self.assertEqual(self.http.get('/api/replay/'+run+'?position=1').status_code,200)

    def test_local_mutations_and_file_allowlist(self):
        self.assertEqual(self.http.post('/api/live').status_code,403)
        self.assertEqual(self.http.post('/api/live',headers={**HEADERS,'Origin':'https://example.com'}).status_code,403)
        self.assertEqual(self.http.get('/api/case',headers={'Host':'evil.example'}).status_code,403)
        run=self.start()
        self.assertEqual(self.http.get('/api/live/'+run).json()['state']['model_calls'],0)
        self.assertEqual(self.http.get(f'/api/files/live/{run}/01_tcl_opinion_attempt1/.env').status_code,404)
        case=self.http.get('/api/case').json()
        self.assertEqual(len(case['case']['actors']),6)
        self.assertNotIn('test-private-key',json.dumps(case))

    def test_allowed_hosts_and_public_demo_guards(self):
        pub_http = TestClient(create_app(
            service=self.service,
            allowed_hosts='demo.example.org',
            public_demo=True,
        ))
        # Allowed custom host works for reads, unlisted host still blocked
        self.assertEqual(pub_http.get('/api/v2/catalog', headers={'Host': 'demo.example.org'}).status_code, 200)
        self.assertEqual(pub_http.get('/api/v2/catalog', headers={'Host': 'evil.example'}).status_code, 403)
        cfg = pub_http.get('/api/v2/model-config', headers={'Host': 'demo.example.org'}).json()
        self.assertTrue(cfg['public_demo'])
        self.assertTrue(cfg['readonly'])
        # Public read-only demo blocks config overwrite, run creation, live run, and deletion
        proxy_hdrs = {
            **HEADERS,
            'Host': 'demo.example.org',
            'Origin': 'https://demo.example.org',
            'X-Forwarded-Proto': 'https',
        }
        self.assertEqual(pub_http.post('/api/v2/model-config', headers=proxy_hdrs, json={'api_key': 'sk-x'}).status_code, 403)
        self.assertEqual(pub_http.post('/api/v2/runs', headers=proxy_hdrs, json={'case_id': 'section301_2018_v2'}).status_code, 403)
        self.assertEqual(pub_http.delete('/api/v2/runs/v2run_20261204_104852_567913?force=true', headers=proxy_hdrs).status_code, 403)
        self.assertEqual(pub_http.post('/api/live', headers=proxy_hdrs).status_code, 403)

        # Even if public_allow_live=True, model-config and delete remain blocked while proxy Origin succeeds,
        # and sliding-window rate limits enforce 429 on excessive creates/steps
        live_pub = TestClient(create_app(
            service=self.service,
            allowed_hosts=['demo.example.org'],
            public_demo=True,
            public_allow_live=True,
            max_creates_per_hour=1,
            max_steps_per_hour=1,
            max_steps_per_day=2,
        ))
        live_cfg = live_pub.get('/api/v2/model-config', headers={'Host': 'demo.example.org'}).json()
        self.assertTrue(live_cfg['public_demo'])
        self.assertFalse(live_cfg['readonly'])
        self.assertEqual(live_pub.post('/api/v2/model-config', headers=proxy_hdrs, json={'api_key': 'sk-x'}).status_code, 403)
        self.assertEqual(live_pub.delete('/api/v2/runs/v2run_20261204_104852_567913?force=true', headers=proxy_hdrs).status_code, 403)
        ip1_hdrs = {**proxy_hdrs, 'CF-Connecting-IP': '1.2.3.4'}
        created = live_pub.post('/api/live', headers=ip1_hdrs)
        self.assertEqual(created.status_code, 200)
        # 2nd create from same IP hits 429 rate limit
        self.assertEqual(live_pub.post('/api/live', headers=ip1_hdrs).status_code, 429)
        # 1st step from IP1 succeeds, 2nd hits per-IP hourly 429
        self.client.release.set()
        run_id = created.json()['run_id']
        self.assertEqual(live_pub.post(f'/api/live/{run_id}/advance', headers=ip1_hdrs, json={'retry': False}).status_code, 202)
        self.wait(run_id)
        self.assertEqual(live_pub.post(f'/api/live/{run_id}/advance', headers=ip1_hdrs, json={'retry': False}).status_code, 429)


if __name__=='__main__':unittest.main()
