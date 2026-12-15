"""Regression tests for English showcase cases, English guardrails, and OpenAI-compatible client."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from sanctions_demo.cabinet import build_actor_drawer_view, empty_drawers
from sanctions_demo.config import ModelConfig
from sanctions_demo.engine import (
    build_v2_step_request, initial_v2_state, list_v2_cases, load_v2_case, scenario_started_before_branch,
)
from sanctions_demo.guardrails import GuardrailViolation, run_all_guardrails
from sanctions_demo.model import DeepSeekClient, OpenAICompatibleClient
from sanctions_demo.persistence import write_json
from sanctions_demo.web import WebService, create_app


class EnglishDemoAndClientTests(unittest.TestCase):
    def test_custom_case_language_survives_save_refresh_and_resume(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        service = WebService(
            config_file=root / 'test.env', runs_root=root / 'runs', custom_cases_dir=root / 'cases',
        )
        self.addCleanup(service.executor.shutdown)
        payload = {
            'title': 'Battery review', 'cutoff_date': '2026-12-01',
            'products': [{'label': 'Batteries'}],
            'facts': [{'text': 'The authority has proposed a tariff.'}],
            'actors': [
                {'label': 'USTR', 'camp': 'gov_decision', 'sub_role': 'final_authority'},
                {'label': 'Importers', 'camp': 'interest_group', 'background': 'Importers oppose tariffs.'},
                {'label': 'Target Government', 'camp': 'target_gov'},
            ],
        }
        with TestClient(create_app(service=service, public_demo=False)) as http:
            http.headers['X-Demo-Action'] = 'local'
            for language in ('en', 'zh', None):
                with self.subTest(language=language):
                    expected = language or 'zh'
                    body = {**payload, 'language': language} if language else payload
                    saved = http.post('/api/v2/cases', json=body).raise_for_status().json()
                    case_id = saved['case']['case_id']
                    self.assertEqual(saved['case']['language'], expected)
                    refreshed = http.get('/api/v2/catalog').raise_for_status().json()
                    for catalog in (saved, refreshed):
                        entry = next(c for c in catalog['cases'] if c['case_id'] == case_id)
                        self.assertEqual(entry['language'], expected)

                    started = http.post('/api/v2/runs', json={'case_id': case_id}).raise_for_status().json()
                    run_id = started['manifest']['run_id']
                    service.v2_sessions.pop(run_id).close()
                    self.assertEqual(started['case']['language'], expected)
                    runs = http.get('/api/v2/runs').raise_for_status().json()['runs']
                    self.assertEqual(next(r for r in runs if r['run_id'] == run_id)['case_id'], case_id)
                    resumed = http.get(f'/api/v2/runs/{run_id}').raise_for_status().json()
                    case, state = resumed['case'], resumed['state']
                    self.assertEqual(case, saved['case'])
                    self.assertEqual(case['facts'][0]['text'], payload['facts'][0]['text'])
                    self.assertEqual(case['settings'][0]['text'], payload['actors'][1]['background'])
                    self.assertEqual(state['stage_label'], '01 Initiate' if expected == 'en' else '01 发起制裁')
                    conditions = case['conditions']
                    self.assertRegex(conditions['baseline']['label'], '^Baseline' if expected == 'en' else '^基线')
                    self.assertRegex(
                        conditions['retaliation_and_cost']['label'], '^Counterfactual' if expected == 'en' else '^对照',
                    )
                    for index in range(state['total_steps']):
                        request, *_ = build_v2_step_request(case, state, index)
                        system, user = request['messages']
                        if expected == 'en':
                            self.assertIn('Respond strictly in English', system['content'])
                            self.assertNotRegex(system['content'] + user['content'], r'[\u4e00-\u9fff]')
                        else:
                            self.assertIn('你正在参与', system['content'])
                            self.assertRegex(json.loads(user['content'])['task_label'], r'[\u4e00-\u9fff]')

    def test_english_run_detects_early_scenario_with_legacy_and_current_prefixes(self):
        case = load_v2_case('section301_2018_en_demo')
        state = initial_v2_state(case, run_id='en_legacy', condition='foreign_retaliation', model_name='mock')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'steps' / 'step_002_china_gov_public_rebuttal_attempt1' / 'request.json'
            request, *_ = build_v2_step_request(case, state, 1)
            write_json(path, request)
            self.assertFalse(scenario_started_before_branch(root, case, state))

            state['scenario_timing'] = 'from_start'
            request, *_ = build_v2_step_request(case, state, 1)
            write_json(path, request)
            self.assertTrue(scenario_started_before_branch(root, case, state))

            instruction = case['conditions']['foreign_retaliation']['foreign_instruction']
            write_json(path, {'messages': [{'role': 'system', 'content': f'本情景外方指令：{instruction}'}]})
            self.assertTrue(scenario_started_before_branch(root, case, state))

    def test_english_showcase_cases_listed_and_generate_english_prompt(self):
        cases = list_v2_cases()
        by_id = {c['case_id']: c for c in cases}
        self.assertIn('section301_2018_en_demo', by_id)
        self.assertIn('entity_list_huawei_2019_en_demo', by_id)
        self.assertEqual(by_id['section301_2018_en_demo']['language'], 'en')
        self.assertEqual(by_id['entity_list_huawei_2019_en_demo']['language'], 'en')

        case = load_v2_case('section301_2018_en_demo')
        state = initial_v2_state(case, run_id='en_test', condition='baseline', model_name='mock')
        req, drawer_view, skill_code, _ = build_v2_step_request(case, state, 0)
        self.assertEqual(skill_code, 'initiate_action')
        sys_prompt = req['messages'][0]['content']
        self.assertIn('Respond strictly in English', sys_prompt)
        self.assertIn('Strict Temporal Cutoff Mode', sys_prompt)
        self.assertTrue(drawer_view['drawers']['01_official_facts'])

    def test_english_guardrails_catch_violations_and_allow_valid_english(self):
        case = load_v2_case('section301_2018_en_demo')
        actor = next(a for a in case['actors'] if a['id'] == 'best_buy')
        drawers = empty_drawers(case)
        drawer_view = build_actor_drawer_view(case, drawers, actor, [])

        valid_output = {
            'simulated': True,
            'actor_id': 'best_buy',
            'skill_code': 'submit_comment',
            'summary': 'Best Buy opposes the proposed 25% tariff covering $50 billion in imports; we cannot officially enacted duties.',
            'rationale': '• Higher duties raise U.S. household prices on flat-panel TVs and smart thermostats.',
            'evidence_ids': ['F01', 'P_BESTBUY'],
            'product_requests': [
                {'hts': '8528.72.64', 'request': 'delete'},
                {'hts': '9032.10.00', 'request': 'exempt'},
            ],
            'uncertainties': [],
            'policy_state_changed': False,
        }
        res = run_all_guardrails(
            case=case, actor=actor, skill_code='submit_comment',
            drawer_view=drawer_view, output=valid_output,
        )
        self.assertTrue(res['passed'])

        # Redline 1: subject-country misattribution in English
        bad_r1 = {**valid_output, 'summary': 'This causes disproportionate economic harm to Chinese consumers.'}
        with self.assertRaises(GuardrailViolation) as ctx1:
            run_all_guardrails(case=case, actor=actor, skill_code='submit_comment', drawer_view=drawer_view, output=bad_r1)
        self.assertIn('红线1', ctx1.exception.redline)

        # Redline 3: fabricated English currency amount
        bad_r3 = {**valid_output, 'summary': 'Tariffs will cost U.S. retailers $99 billion annually.'}
        with self.assertRaises(GuardrailViolation) as ctx3:
            run_all_guardrails(case=case, actor=actor, skill_code='submit_comment', drawer_view=drawer_view, output=bad_r3)
        self.assertIn('红线3', ctx3.exception.redline)

        # Redline 4: English post-cutoff date / spoiler
        bad_r4 = {**valid_output, 'summary': 'After June 15, 2018, flat-panel TVs were spared.'}
        with self.assertRaises(GuardrailViolation) as ctx4:
            run_all_guardrails(case=case, actor=actor, skill_code='submit_comment', drawer_view=drawer_view, output=bad_r4)
        self.assertIn('红线4', ctx4.exception.redline)

        # Redline 5: English ultra vires without negation
        bad_r5 = {**valid_output, 'summary': 'The 25% tariffs take effect immediately on all retail imports.'}
        with self.assertRaises(GuardrailViolation) as ctx5:
            run_all_guardrails(case=case, actor=actor, skill_code='submit_comment', drawer_view=drawer_view, output=bad_r5)
        self.assertIn('红线5', ctx5.exception.redline)

    def test_openai_compatible_client_strips_thinking_for_non_deepseek(self):
        self.assertIs(OpenAICompatibleClient, DeepSeekClient)
        openai_cfg = ModelConfig('sk-test', 'gpt-4o-mini', 'https://api.openai.com/v1', 'test')
        client = OpenAICompatibleClient(openai_cfg)
        captured = {}

        def fake_request(endpoint, payload=None):
            captured['endpoint'] = endpoint
            captured['payload'] = payload
            return {'choices': [{'message': {'content': '{}'}, 'finish_reason': 'stop'}]}

        with patch.object(client, '_request', side_effect=fake_request):
            client.generate({'model': 'gpt-4o-mini', 'messages': [], 'thinking': {'type': 'disabled'}})
        self.assertNotIn('thinking', captured['payload'])

        ds_cfg = ModelConfig('sk-test', 'deepseek-flash', 'https://api.deepseek.com', 'test')
        ds_client = OpenAICompatibleClient(ds_cfg)
        with patch.object(ds_client, '_request', side_effect=fake_request):
            ds_client.generate({'model': 'deepseek-flash', 'messages': [], 'thinking': {'type': 'disabled'}})
        self.assertEqual(captured['payload'].get('thinking'), {'type': 'disabled'})

    def test_global_non_us_cases_loaded_and_jurisdiction_redline1(self):
        cases = list_v2_cases()
        by_id = {c['case_id']: c for c in cases}
        expected_zh = [
            'eu_china_ev_countervailing_2024',
            'japan_korea_semiconductor_export_2019',
            'china_australia_barley_wine_2020',
            'eu_us_rebalancing_tariffs_2018',
            'china_gallium_germanium_controls_2023',
            'eu_anti_coercion_instrument_2023',
            'canada_china_ev_steel_surtax_2024',
            'india_solar_safeguard_duty_2018',
            'indonesia_nickel_export_ban_2020',
            'eu_cbam_carbon_tariff_2023',
            'uk_steel_safeguard_postbrexit_2021',
            'mexico_non_fta_industrial_tariffs_2024',
        ]
        expected_en = [
            'eu_china_ev_tariffs_2024_en_demo',
            'japan_korea_semi_controls_2019_en_demo',
            'china_australia_tariffs_2020_en_demo',
            'eu_us_rebalancing_2018_en_demo',
            'china_critical_minerals_2023_en_demo',
            'eu_anti_coercion_bill_2023_en_demo',
            'canada_china_ev_surtax_2024_en_demo',
            'india_solar_safeguard_2018_en_demo',
            'indonesia_nickel_ban_2020_en_demo',
            'eu_cbam_regulation_2023_en_demo',
            'uk_steel_safeguard_2021_en_demo',
            'mexico_non_fta_tariffs_2024_en_demo',
        ]
        for cid in expected_zh:
            self.assertIn(cid, by_id)
            self.assertEqual(by_id[cid]['language'], 'zh')
        for cid in expected_en:
            self.assertIn(cid, by_id)
            self.assertEqual(by_id[cid]['language'], 'en')

        # China -> Australia: Chinese domestic harm MUST be allowed; Australian consumer misattribution MUST be caught
        cn_au = load_v2_case('china_australia_barley_wine_2020')
        brewer = next(a for a in cn_au['actors'] if a['id'] == 'cn_brewers_importers')
        dv = build_actor_drawer_view(cn_au, empty_drawers(cn_au), brewer, [])
        ok_out = {
            'simulated': True,
            'actor_id': 'cn_brewers_importers',
            'skill_code': 'submit_comment',
            'summary': '高额大麦双反税将对中国中小企业造成经济负担。',
            'rationale': '• 短期换源推高国内酿造成本。',
            'evidence_ids': ['F02', 'CN_BREW_IMPORT_SET'],
            'product_requests': [{'hts': '1003.90.00', 'request': 'oppose'}],
            'uncertainties': [],
            'policy_state_changed': False,
        }
        self.assertTrue(run_all_guardrails(case=cn_au, actor=brewer, skill_code='submit_comment', drawer_view=dv, output=ok_out)['passed'])

        bad_au = {**ok_out, 'summary': '关税将对澳大利亚中小企业造成不成比例损害。'}
        with self.assertRaises(GuardrailViolation) as ctx:
            run_all_guardrails(case=cn_au, actor=brewer, skill_code='submit_comment', drawer_view=dv, output=bad_au)
        self.assertIn('红线1', ctx.exception.redline)

        # Japan -> South Korea (EN): South Korean consumer misattribution caught; prompt uses Japanese/South Korean
        jp_kr = load_v2_case('japan_korea_semi_controls_2019_en_demo')
        state = initial_v2_state(jp_kr, run_id='jp_kr_test', condition='baseline', model_name='mock')
        req, _, _, _ = build_v2_step_request(jp_kr, state, 0)
        self.assertIn('Japanese', req['messages'][0]['content'])
        self.assertIn('South Korean', req['messages'][0]['content'])

        # Only the built-in English cases have a fixed count and English-only source material.
        import re
        cjk = re.compile(r'[\u4e00-\u9fff]')
        en_cases = [c for c in cases if c['language'] == 'en' and not c['is_custom']]
        self.assertEqual(len(en_cases), 15)
        for meta in en_cases:
            c = load_v2_case(meta['case_id'])
            st = initial_v2_state(c, run_id=f'cjk_{meta["case_id"]}', condition='baseline', model_name='mock')
            self.assertFalse(cjk.search(st['stage_label']), f'CJK in stage_label for {meta["case_id"]}')
            req, _, _, _ = build_v2_step_request(c, st, 0)
            self.assertFalse(cjk.search(req['messages'][0]['content']), f'CJK in sys prompt for {meta["case_id"]}')
            self.assertFalse(cjk.search(req['messages'][1]['content']), f'CJK in user payload for {meta["case_id"]}')

    def test_re_evaluation_capped_at_one_round(self):
        from sanctions_demo.engine import EngineError, apply_v2_step_result
        case = load_v2_case('eu_china_ev_tariffs_2024_en_demo')
        st = initial_v2_state(case, run_id='reeval_cap', condition='baseline', model_name='mock')
        st['re_evaluation_triggered'] = True
        last_idx = len(case['workflow_plan']) - 1
        step_spec = case['workflow_plan'][last_idx]
        actor = next(a for a in case['actors'] if a['id'] == step_spec['actor_id'])
        # Schema omits trigger_re_evaluation once already triggered
        req, _, _, _ = build_v2_step_request(case, st, last_idx)
        user_body = json.loads(req['messages'][1]['content'])
        self.assertNotIn('trigger_re_evaluation', user_body['output_schema_example']['adjustment_action'])
        # Engine raises EngineError if a second re-evaluation is attempted
        bad_re = {
            'simulated': True, 'actor_id': actor['id'], 'skill_code': 'post_adjustment',
            'summary': 'Trigger another review.', 'adjustment_action': 'trigger_re_evaluation',
            'trigger_re_evaluation': True, 'product_adjustments': [],
            'rationale': '• More review.', 'evidence_ids': ['F01'], 'policy_state_changed': True,
        }
        with self.assertRaises(EngineError):
            apply_v2_step_result(case, st, step_index=last_idx, actor=actor, skill_code='post_adjustment', step_spec=step_spec, output=bad_re)


if __name__ == '__main__':
    unittest.main()
