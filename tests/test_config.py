"""Tests for provider-isolated LLM config loading and pre-request client guards."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from sanctions_demo.config import ConfigError, ModelConfig, diagnose_config_error, load_config
from sanctions_demo.model import DeepSeekClient, ModelError
from sanctions_demo.web import WebService, create_app


class _FakeHTTPResponse:
    def __init__(self, body: dict):
        self._raw = json.dumps(body).encode('utf-8')

    def read(self, _limit: int = -1) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class ProviderIsolatedConfigTests(unittest.TestCase):
    def _write_env(self, content: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env_path = Path(tmp.name) / '.env'
        env_path.write_text(content, encoding='utf-8')
        return env_path

    def test_example_defaults_with_openai_never_mix_with_deepseek(self):
        env_path = self._write_env(
            'DEEPSEEK_API_KEY=\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'OPENAI_API_KEY=sk-openai-placeholder-secret\n'
            'OPENAI_MODEL=gpt-4o-mini\n'
            'OPENAI_BASE_URL=https://api.openai.com/v1\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            cfg = load_config(env_path)

        self.assertEqual(cfg.provider, 'openai')
        self.assertEqual(cfg.api_key, 'sk-openai-placeholder-secret')
        self.assertEqual(cfg.model, 'gpt-4o-mini')
        self.assertEqual(cfg.base_url, 'https://api.openai.com/v1')
        self.assertTrue(cfg.ready)

        client = DeepSeekClient(cfg)
        captured = {}

        def fake_open(req, timeout=45):
            captured['url'] = req.full_url
            captured['auth'] = req.get_header('Authorization')
            captured['body'] = json.loads(req.data.decode('utf-8'))
            return _FakeHTTPResponse({'choices': [{'message': {'content': '{}'}, 'finish_reason': 'stop'}]})

        with patch.object(client.opener, 'open', side_effect=fake_open):
            client.generate({'model': cfg.model, 'messages': [], 'thinking': {'type': 'disabled'}})

        self.assertEqual(captured['url'], 'https://api.openai.com/v1/chat/completions')
        self.assertEqual(captured['auth'], 'Bearer sk-openai-placeholder-secret')
        self.assertEqual(captured['body']['model'], 'gpt-4o-mini')
        self.assertNotIn('thinking', captured['body'])

    def test_openai_without_model_does_not_inherit_deepseek_model_or_url(self):
        env_path = self._write_env(
            'DEEPSEEK_API_KEY=\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'OPENAI_API_KEY=sk-openai-only-key-secret\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            cfg = load_config(env_path)

        self.assertEqual(cfg.provider, 'openai')
        self.assertEqual(cfg.model, '')
        self.assertEqual(cfg.base_url, 'https://api.openai.com/v1')
        self.assertFalse(cfg.ready)

        client = DeepSeekClient(cfg)
        with patch.object(client.opener, 'open', side_effect=AssertionError('must not send request')):
            with self.assertRaises(ModelError) as ctx:
                client.generate({'model': 'gpt-4o-mini', 'messages': []})
        self.assertIn('OPENAI_MODEL', str(ctx.exception))
        self.assertNotIn('sk-openai-only-key-secret', str(ctx.exception))

    def test_llm_group_requires_explicit_base_url_and_never_falls_back_to_deepseek(self):
        env_missing_url = self._write_env(
            'DEEPSEEK_API_KEY=\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'LLM_API_KEY=sk-llm-secret-value\n'
            'LLM_MODEL=custom-model\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config(env_missing_url)
        self.assertIn('LLM_BASE_URL', str(ctx.exception))
        self.assertNotIn('sk-llm-secret-value', str(ctx.exception))

        env_complete = self._write_env(
            'DEEPSEEK_API_KEY=\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'LLM_API_KEY=sk-llm-secret-value\n'
            'LLM_MODEL=custom-model\n'
            'LLM_BASE_URL=https://proxy.example.org/v1/\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            cfg = load_config(env_complete)
        self.assertEqual(cfg.provider, 'llm')
        self.assertEqual(cfg.model, 'custom-model')
        self.assertEqual(cfg.base_url, 'https://proxy.example.org/v1')
        self.assertTrue(cfg.ready)

    def test_conflicting_provider_keys_rejected_without_leaking_secrets(self):
        env_path = self._write_env(
            'DEEPSEEK_API_KEY=sk-deepseek-secret-aaa\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'OPENAI_API_KEY=sk-openai-secret-bbb\n'
            'OPENAI_MODEL=gpt-4o-mini\n'
            'OPENAI_BASE_URL=https://api.openai.com/v1\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config(env_path)
        msg = str(ctx.exception)
        self.assertIn('deepseek', msg)
        self.assertIn('openai', msg)
        self.assertIn('LLM_PROVIDER', msg)
        self.assertNotIn('sk-deepseek-secret-aaa', msg)
        self.assertNotIn('sk-openai-secret-bbb', msg)

        # Explicit LLM_PROVIDER disambiguates cleanly and stays within that provider only.
        with patch.dict(os.environ, {'LLM_PROVIDER': 'openai'}, clear=True):
            cfg = load_config(env_path)
        self.assertEqual(cfg.provider, 'openai')
        self.assertEqual(cfg.api_key, 'sk-openai-secret-bbb')
        self.assertEqual(cfg.model, 'gpt-4o-mini')
        self.assertEqual(cfg.base_url, 'https://api.openai.com/v1')

    def test_invalid_explicit_provider_rejected(self):
        env_path = self._write_env('LLM_PROVIDER=anthropic\nDEEPSEEK_API_KEY=sk-ds-secret\n')
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                load_config(env_path)
        self.assertIn('LLM_PROVIDER', str(ctx.exception))
        self.assertNotIn('sk-ds-secret', str(ctx.exception))

    def test_explicit_provider_does_not_steal_keys_from_other_provider(self):
        env_path = self._write_env(
            'LLM_PROVIDER=openai\n'
            'DEEPSEEK_API_KEY=sk-deepseek-secret-only\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            cfg = load_config(env_path)
        self.assertEqual(cfg.provider, 'openai')
        self.assertEqual(cfg.api_key, '')
        self.assertEqual(cfg.model, '')
        self.assertEqual(cfg.base_url, 'https://api.openai.com/v1')
        self.assertFalse(cfg.ready)

    def test_no_keys_returns_unready_without_error_or_mixing(self):
        env_example = self._write_env(
            'DEEPSEEK_API_KEY=\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            cfg = load_config(env_example)
        self.assertEqual(cfg.provider, 'deepseek')
        self.assertFalse(cfg.ready)

        env_multi_nokey = self._write_env(
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'OPENAI_MODEL=gpt-4o-mini\n'
            'OPENAI_BASE_URL=https://api.openai.com/v1\n'
        )
        with patch.dict(os.environ, {}, clear=True):
            cfg2 = load_config(env_multi_nokey)
        self.assertFalse(cfg2.ready)
        self.assertEqual(cfg2.provider, '')

    def test_client_blocks_incomplete_or_insecure_config_before_network_call(self):
        bad_configs = [
            ModelConfig('sk-secret-1', '', 'https://api.openai.com/v1', 'test', provider='openai'),
            ModelConfig('sk-secret-2', 'gpt-4o-mini', '', 'test', provider='llm'),
            ModelConfig('sk-secret-3', 'gpt-4o-mini', 'http://api.openai.com/v1', 'test', provider='openai'),
            ModelConfig('sk-secret-4', 'gpt-4o-mini', 'https://u:p@api.openai.com/v1', 'test', provider='openai'),
            ModelConfig('   ', 'gpt-4o-mini', 'https://api.openai.com/v1', 'test', provider='openai'),
        ]
        for cfg in bad_configs:
            with self.subTest(cfg=cfg.public()):
                self.assertFalse(cfg.ready)
                self.assertTrue(diagnose_config_error(cfg))
                client = DeepSeekClient(cfg)
                mock_open = MagicMock(side_effect=AssertionError('network call should be blocked'))
                with patch.object(client.opener, 'open', mock_open):
                    with self.assertRaises(ModelError) as ctx:
                        client.generate({'model': 'gpt-4o-mini', 'messages': []})
                self.assertEqual(mock_open.call_count, 0)
                if cfg.api_key.strip():
                    self.assertNotIn(cfg.api_key.strip(), str(ctx.exception))

    def test_web_service_does_not_inject_deepseek_model_into_openai_or_hide_conflicts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        # 1. OpenAI key without OPENAI_MODEL: Web must not fall back to deepseek-flash
        openai_incomplete = root / 'openai.env'
        openai_incomplete.write_text(
            'DEEPSEEK_API_KEY=\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'DEEPSEEK_BASE_URL=https://api.deepseek.com\n'
            'OPENAI_API_KEY=sk-openai-web-secret\n',
            encoding='utf-8',
        )
        svc = WebService(
            config_file=openai_incomplete,
            output_root=root / 'records',
            archives_root=root / 'archives',
            runs_root=root / 'runs',
            custom_cases_dir=root / 'cases',
        )
        self.addCleanup(lambda: svc.executor.shutdown(wait=True))
        http = TestClient(create_app(service=svc))
        headers = {'X-Demo-Action': 'local'}

        with patch.dict(os.environ, {}, clear=True):
            cfg_res = http.get('/api/v2/model-config').json()
            self.assertFalse(cfg_res['ready'])
            self.assertEqual(cfg_res['provider'], 'openai')
            self.assertEqual(cfg_res['model'], '')
            self.assertEqual(cfg_res['base_url'], 'https://api.openai.com/v1')
            self.assertIn('OPENAI_MODEL', cfg_res['error'])
            self.assertNotIn('sk-openai-web-secret', json.dumps(cfg_res))

            run_id = http.post('/api/v2/runs', json={'case_id': 'section301_2018_v2'}, headers=headers).json()['manifest']['run_id']
            adv = http.post(f'/api/v2/runs/{run_id}/advance', json={'retry': False}, headers=headers)
            self.assertEqual(adv.status_code, 400)
            self.assertIn('OPENAI_MODEL', adv.json()['detail'])
            self.assertNotIn('sk-openai-web-secret', adv.json()['detail'])

        # 2. Conflicting provider keys: Web reports secret-free diagnostic and blocks live advance
        conflict_env = root / 'conflict.env'
        conflict_env.write_text(
            'DEEPSEEK_API_KEY=sk-ds-web-secret\n'
            'DEEPSEEK_MODEL=deepseek-flash\n'
            'OPENAI_API_KEY=sk-oa-web-secret\n'
            'OPENAI_MODEL=gpt-4o-mini\n',
            encoding='utf-8',
        )
        svc.config_file = conflict_env
        with patch.dict(os.environ, {}, clear=True):
            cfg_conflict = http.get('/api/v2/model-config').json()
            self.assertFalse(cfg_conflict['ready'])
            self.assertIn('LLM_PROVIDER', cfg_conflict['error'])
            self.assertNotIn('sk-ds-web-secret', json.dumps(cfg_conflict))
            self.assertNotIn('sk-oa-web-secret', json.dumps(cfg_conflict))

            adv_conflict = http.post(f'/api/v2/runs/{run_id}/advance', json={'retry': False}, headers=headers)
            self.assertEqual(adv_conflict.status_code, 400)
            self.assertIn('LLM_PROVIDER', adv_conflict.json()['detail'])
            self.assertNotIn('sk-ds-web-secret', adv_conflict.json()['detail'])
            self.assertNotIn('sk-oa-web-secret', adv_conflict.json()['detail'])


if __name__ == '__main__':
    unittest.main()
