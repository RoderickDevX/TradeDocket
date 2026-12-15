"""第二阶段通用贸易制裁系统综合验收测试：工具切换、6抽屉权限、7条红线、SQLite重启续跑、同源分叉与Web接口。"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from sanctions_demo.cabinet import (
    CabinetError,
    append_drawer_entry,
    build_actor_drawer_view,
    empty_drawers,
    validate_case_mode_and_dates,
)
from sanctions_demo.config import ModelConfig
from sanctions_demo.engine import (
    GenericSimulationSession,
    build_v2_step_request,
    compare_paired_runs,
    create_custom_case,
    fork_paired_run,
    initial_v2_state,
    list_v2_cases,
    load_v2_case,
)
from sanctions_demo.guardrails import GuardrailViolation, run_all_guardrails
from sanctions_demo.persistence import write_json
from sanctions_demo.tools_config import validate_skill_card_usage
from sanctions_demo.web import WebService, create_app


class ScriptedV2Client:
    """可控模拟客户端：根据每一步的请求构造符合红线与情景差异的结构化 JSON。"""

    def __init__(self, *, fail_once_at_step: int | None = None):
        self.calls = []
        self.fail_once_at_step = fail_once_at_step
        self._failed_steps = set()

    def generate(self, request):
        user_body = json.loads(request['messages'][1]['content'])
        step = user_body['step']
        skill = user_body['skill_card']['code']
        actor_id = user_body['actor_drawer_view']['actor_id']
        self.calls.append((step, actor_id, skill))

        if self.fail_once_at_step == step and step not in self._failed_steps:
            self._failed_steps.add(step)
            # 故意触发红线 1（主语错位）以验证拦截与保留原始记录
            bad = {
                'simulated': True,
                'actor_id': actor_id,
                'skill_code': skill,
                'summary': '对中国中小企业造成不成比例损害的错误陈述',
                'rationale': '测试拦截红线1',
                'evidence_ids': ['F02'],
                'uncertainties': [],
                'policy_state_changed': False,
            }
            return {'id': f'mock-{step}-bad', 'model': 'mock', 'choices': [{'message': {'content': json.dumps(bad, ensure_ascii=False)}, 'finish_reason': 'stop'}], 'usage': {'total_tokens': 10}}

        drawers = user_body['actor_drawer_view']['drawers']
        # 检查是否有外方精准反制记录出现在抽屉4
        has_retaliation = any(e.get('skill_code') == 'targeted_retaliation' for e in drawers.get('04_foreign_signals', []))

        if skill in ('review_recommendation', 'final_decision'):
            products = user_body.get('products', [])
            is_301 = any(p['hts'] == '8528.72.64' for p in products)
            key = 'product_recommendations' if skill == 'review_recommendation' else 'product_decisions'
            outcome_key = 'recommendation' if skill == 'review_recommendation' else 'outcome'
            schema_ex = user_body['output_schema_example']
            allowed_str = schema_ex[key][0][outcome_key].replace('选择 ', '')
            first_choice = allowed_str.split('/')[0]
            cite_id = schema_ex['evidence_ids'][0]

            rows = []
            for p in products:
                hts = p['hts']
                if is_301:
                    if hts == '8528.72.64':
                        dec = 'delete'
                        rat = '普通平板电视与高端制造政策关联弱，且本土组装有限，应予删除。'
                        ev = 'F08'
                    elif hts == '3004.31.00':
                        dec = 'delete'
                        rat = '含胰岛素处方药关涉患者用药安全与FDA切换壁垒，宜予删除。'
                        ev = 'F12'
                    elif hts == '9018.12.00':
                        dec = 'delete' if has_retaliation else 'retain'
                        rat = '强化国内成本与反制权衡后建议删除以缓解医疗支出' if has_retaliation else '涉及高性能医疗器械政策目标，基线建议保留。'
                        ev = 'F09'
                    elif hts == '9032.10.00':
                        dec = 'conditional_exempt' if has_retaliation else 'retain'
                        rat = '兼顾家庭暖通成本与下游装配压力建议附条件豁免' if has_retaliation else '涉及自动控制仪表产业目标且存在本土制造，基线建议保留。'
                        ev = 'F13'
                    else:
                        dec = 'retain'
                        rat = '高档数控机床直接对应核心产业政策且具备德日韩替代来源。'
                        ev = 'F10'
                else:
                    dec = first_choice
                    rat = f'依据 {cite_id} 与工具规则对 {p["label"]} 作出 {dec} 判断。'
                    ev = cite_id
                rows.append({
                    'hts': hts,
                    outcome_key: dec,
                    'rationale': rat,
                    'policy_effectiveness': '已结合目标关联评估',
                    'domestic_costs': '已结合国内供应链成本评估',
                    'evidence_ids': [ev],
                    'remaining_gaps': [],
                })
            payload = {
                'simulated': True,
                'actor_id': actor_id,
                'skill_code': skill,
                'summary': f'{actor_id} 完成 {skill} 逐项评估',
                key: rows,
                'evidence_ids': [rows[0]['evidence_ids'][0]],
                'policy_state_changed': (skill == 'final_decision'),
            }
        elif skill == 'post_adjustment':
            cite_id = user_body['output_schema_example']['evidence_ids'][0]
            payload = {
                'simulated': True,
                'actor_id': actor_id,
                'skill_code': skill,
                'summary': '批复部分个案豁免或许可审查，维持其余措施',
                'adjustment_action': 'approve_exemption',
                'trigger_re_evaluation': False,
                'product_adjustments': [{'hts': user_body['products'][0]['hts']}],
                'rationale': '结合落地后申请给予过渡缓冲',
                'evidence_ids': [cite_id],
                'policy_state_changed': True,
            }
        else:
            own_settings = [s['id'] for s in user_body['actor_drawer_view'].get('own_settings', [])]
            facts = [f['id'] for f in drawers.get('01_official_facts', [])]
            cite = own_settings[0] if own_settings else (facts[0] if facts else 'F01')
            payload = {
                'simulated': True,
                'actor_id': actor_id,
                'skill_code': skill,
                'summary': f'{actor_id} 执行 {skill}：围绕各自立场与事实依据陈述观点。',
                'rationale': f'依据 {cite} 提出论证，尚未正式生效。',
                'evidence_ids': [cite],
                'uncertainties': [],
                'policy_state_changed': False,
            }
            if skill in ('targeted_lobby', 'congressional_letter'):
                payload['receivers'] = user_body.get('expected_receivers') or ['ustr']
            if skill == 'targeted_retaliation':
                payload['retaliation_targets'] = ['油料农产品', '整车'] if actor_id == 'eastsea_gov' else ['大豆', '汽车']

        return {
            'id': f'mock-{step}',
            'model': 'mock',
            'choices': [{'message': {'content': json.dumps(payload, ensure_ascii=False)}, 'finish_reason': 'stop'}],
            'usage': {'total_tokens': 50},
        }


class Phase2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runs_root = Path(self.temp.name) / 'runs'
        self.config = ModelConfig('test-key', 'mock', 'https://api.deepseek.com', 'test')

    def test_all_v2_and_tool_case_packs_validate(self):
        cases = list_v2_cases()
        ids = {c['case_id'] for c in cases}
        self.assertTrue({'section301_2018_v2', 'entity_list_export_control_demo', 'congress_trade_bill_demo'}.issubset(ids))
        self.assertGreaterEqual(len(cases), 24)
        for c in cases:
            loaded = load_v2_case(c['case_id'])
            self.assertEqual(loaded['tool_id'], c['tool_id'])
            if not c['is_custom']:
                self.assertTrue(loaded.get('history_file'), f'内置案例缺少 history_file：{c["case_id"]}')
            if loaded.get('history_file'):
                hist_path = Path(__file__).resolve().parents[1] / loaded['history_file']
                self.assertTrue(hist_path.is_file(), f'缺失历史对照文件：{hist_path}')
                hist_data = json.loads(hist_path.read_text(encoding='utf-8'))
                self.assertEqual(hist_data.get('category'), 'historical_comparison')
                for req_key in ('purpose', 'source', 'official_url', 'products', 'boundary'):
                    self.assertTrue(hist_data.get(req_key), f'{hist_path.name} 缺少必填字段 {req_key}')
                self.assertEqual({p['hts'] for p in loaded['products']}, set(hist_data.get('products', {}).keys()))
                for hts, pinfo in hist_data['products'].items():
                    self.assertTrue(pinfo.get('result') and pinfo.get('source_locator'), f'{hist_path.name}:{hts} 缺少结局或出处定位')

        # 工具切换规则校验：entity_list 禁止在 02 使用 submit_comment；tariff_301 禁止 legislative_action
        case_301 = load_v2_case('section301_2018_v2')
        congress_actor = next(a for a in case_301['actors'] if a['camp'] == 'congress')
        with self.assertRaises(ValueError):
            validate_skill_card_usage('tariff_301', congress_actor, 'legislative_action', '02_evaluate')

        case_ent = load_v2_case('entity_list_export_control_demo')
        ig_actor = next(a for a in case_ent['actors'] if a['camp'] == 'interest_group')
        for blocked_skill in ('submit_comment', 'hearing_response'):
            with self.assertRaises(ValueError):
                validate_skill_card_usage('entity_list', ig_actor, blocked_skill, '02_evaluate')
        erc_actor = next(a for a in case_ent['actors'] if a['camp'] == 'gov_decision' and not a.get('policy_update_authority'))
        with self.assertRaises(ValueError):
            validate_skill_card_usage('entity_list', erc_actor, 'review_question', '02_evaluate')
        with self.assertRaises(ValueError):
            validate_skill_card_usage('entity_list', congress_actor, 'congressional_inquiry', '02_evaluate')

    def test_cabinet_permissions_and_strict_cutoff_anti_spoiler(self):
        case = load_v2_case('section301_2018_v2')
        drawers = empty_drawers(case)
        # 写入一条利益集团私下定向游说给出口型议员的记录（抽屉3）
        drawers = append_drawer_entry(
            drawers, '03_lobby_and_pressure',
            entry_id='L01', info_type='定向游说', speaker='soy_export_assoc',
            speaker_camp='interest_group', step=7, stage='02_evaluate',
            skill_code='targeted_lobby', visibility='targeted_lobby',
            receivers=['congress_export_market'], summary='大豆协会私下游说', payload={'text': '密信'},
        )
        china = next(a for a in case['actors'] if a['id'] == 'china_gov')
        best_buy = next(a for a in case['actors'] if a['id'] == 'best_buy')
        exp_cong = next(a for a in case['actors'] if a['id'] == 'congress_export_market')

        china_view = build_actor_drawer_view(case, drawers, china, [])
        self.assertEqual(china_view['drawers']['03_lobby_and_pressure'], [])
        self.assertFalse(china_view['held_out_history_accessible'])

        bb_view = build_actor_drawer_view(case, drawers, best_buy, [])
        self.assertEqual(bb_view['drawers']['03_lobby_and_pressure'], [])

        cong_view = build_actor_drawer_view(case, drawers, exp_cong, [])
        self.assertEqual(len(cong_view['drawers']['03_lobby_and_pressure']), 1)

        # strict_cutoff_eval 禁止载入 teaching_setting 与晚于截点的事实
        strict_case = deepcopy(case)
        strict_case['simulation_mode'] = 'strict_cutoff_eval'
        with self.assertRaises(CabinetError):
            validate_case_mode_and_dates(strict_case)

        bad_date_case = deepcopy(case)
        bad_date_case['facts'][0]['public_date'] = '2018-06-15'
        with self.assertRaises(CabinetError):
            validate_case_mode_and_dates(bad_date_case)

    def test_all_7_guardrail_redlines(self):
        case = load_v2_case('section301_2018_v2')
        drawers = empty_drawers(case)
        tcl = next(a for a in case['actors'] if a['id'] == 'tcl')
        mt = next(a for a in case['actors'] if a['id'] == 'machine_tool_assoc')
        ustr = next(a for a in case['actors'] if a['id'] == 'ustr')
        tcl_view = build_actor_drawer_view(case, drawers, tcl, [])
        mt_view = build_actor_drawer_view(case, drawers, mt, [])
        ustr_view = build_actor_drawer_view(case, drawers, ustr, [])

        # 红线1：国别与受损主体错位
        with self.assertRaises(GuardrailViolation) as ctx1:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '对中国小企业造成经济损害', 'evidence_ids': ['F02']},
            )
        self.assertIn('红线1', ctx1.exception.redline)

        # 红线2：保护派主张删除保护税目；实体清单豁免申请使用 keep_deferred / license 不应误拦
        with self.assertRaises(GuardrailViolation) as ctx2:
            run_all_guardrails(
                case=case, actor=mt, skill_code='submit_comment', drawer_view=mt_view,
                output={'summary': '支持保护', 'product_requests': [{'hts': '8458.11.00', 'request': 'delete'}], 'evidence_ids': ['F10']},
            )
        self.assertIn('红线2', ctx2.exception.redline)
        case_ent = load_v2_case('entity_list_export_control_demo')
        semi = next(a for a in case_ent['actors'] if a['id'] == 'us_semi_supplier')
        semi_view = build_actor_drawer_view(case_ent, empty_drawers(case_ent), semi, [])
        run_all_guardrails(
            case=case_ent, actor=semi, skill_code='request_exemption', drawer_view=semi_view,
            output={
                'summary': '申请出口许可并维持光通信组件暂缓状态',
                'product_requests': [
                    {'hts': 'SEMICONDUCTOR_EDA', 'request': 'license'},
                    {'hts': 'OPTICAL_TRANSCEIVER', 'request': 'keep_deferred'},
                ],
                'evidence_ids': ['EF02', 'US_SEMI_SETTING'],
            },
        )

        # 红线3：凭空编造数字
        with self.assertRaises(GuardrailViolation) as ctx3:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '加税将导致涨价18.5%并裁员5万人', 'evidence_ids': ['F02']},
            )
        self.assertIn('红线3', ctx3.exception.redline)

        with self.assertRaises(GuardrailViolation):
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '已投入25亿美元扩产', 'evidence_ids': ['F01']},
            )
        run_all_guardrails(
            case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
            output={'summary': '拟议税率为25％', 'evidence_ids': ['F01']},
        )

        # 红线4：剧透未来日期或结局
        with self.assertRaises(GuardrailViolation) as ctx4:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '最终将在2018-06-15从清单剔除', 'evidence_ids': ['F02']},
            )
        self.assertIn('红线4', ctx4.exception.redline)

        # 红线5：非拍板角色越权宣布（同时允许否定句声明）
        with self.assertRaises(GuardrailViolation) as ctx5:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '本企业决定删除清单并宣布正式生效', 'evidence_ids': ['F02']},
            )
        self.assertIn('红线5', ctx5.exception.redline)
        # 否定表述（含单字“不”及隔词否定声明）应放行，双重否定仍拦截
        run_all_guardrails(
            case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
            output={'summary': '当前尚未正式生效，请求删除', 'evidence_ids': ['F02']},
        )
        run_all_guardrails(
            case=case, actor=ustr, skill_code='initiate_action', drawer_view=ustr_view,
            output={
                'summary': '公布301拟议清单并启动征求意见',
                'rationale': '本步不宣布正式生效、不批准新增税目、不决定删除清单，无权擅自正式保留该税目。',
                'evidence_ids': ['F01', 'F05'],
            },
        )
        with self.assertRaises(GuardrailViolation) as ctx5b:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '本企业不得不宣布正式生效', 'evidence_ids': ['F02']},
            )
        self.assertIn('红线5', ctx5b.exception.redline)
        # 红线2：否定己方立场反面词不应误拦
        run_all_guardrails(
            case=case, actor=mt, skill_code='submit_comment', drawer_view=mt_view,
            output={'summary': '支持保护，绝不应当取消全部关税', 'evidence_ids': ['F10']},
        )

        # 红线6：引用越权/未知编号 或 混称教学设定为官方事实
        with self.assertRaises(GuardrailViolation) as ctx6:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': '引用他方设定', 'evidence_ids': ['MINDRAY_SETTING']},
            )
        self.assertIn('红线6', ctx6.exception.redline)
        with self.assertRaises(GuardrailViolation) as ctx6b:
            run_all_guardrails(
                case=case, actor=tcl, skill_code='submit_comment', drawer_view=tcl_view,
                output={'summary': 'TCL_SETTING是已核实官方事实', 'evidence_ids': ['TCL_SETTING']},
            )
        self.assertIn('红线6', ctx6b.exception.redline)

        # 红线7：理由与结论矛盾 + 禁止仅以缺少量化模型选 needs_more_info + 轻量质检员
        with self.assertRaises(GuardrailViolation) as ctx7a:
            run_all_guardrails(
                case=case, actor=ustr, skill_code='final_decision', drawer_view=ustr_view,
                output={
                    'product_decisions': [{
                        'hts': '8528.72.64', 'outcome': 'needs_more_info',
                        'rationale': '待补充', 'remaining_gaps': ['缺少精确量化价格模型'],
                        'evidence_ids': ['F08'],
                    }]
                },
            )
        self.assertIn('红线7', ctx7a.exception.redline)

        with self.assertRaises(GuardrailViolation) as ctx7b:
            run_all_guardrails(
                case=case, actor=ustr, skill_code='final_decision', drawer_view=ustr_view,
                output={
                    'product_decisions': [{
                        'hts': '8528.72.64', 'outcome': 'retain',
                        'rationale': '毫无政策关联且严重伤害消费者应当删除', 'remaining_gaps': [],
                        'evidence_ids': ['F08'],
                    }]
                },
            )
        self.assertIn('红线7', ctx7b.exception.redline)

    def test_sqlite_resume_after_restart_and_retry_after_guardrail_block(self):
        client = ScriptedV2Client(fail_once_at_step=3)
        session = GenericSimulationSession.create(
            case_id='section301_2018_v2', condition='baseline', config=self.config,
            runs_root=self.runs_root, client=client,
        )
        run_dir = session.run_dir
        # 前2步成功
        session.advance()
        session.advance()
        # 第3步故意触发红线1被拦截
        st_fail = session.advance()
        self.assertEqual(st_fail['runtime_status'], 'failed')
        self.assertEqual(st_fail['next_index'], 2)
        session.close()

        # 模拟进程重启后从 SQLite 恢复并显式重试第3步
        resumed = GenericSimulationSession.resume(run_dir, config=self.config, client=client)
        self.assertEqual(resumed.state['next_index'], 2)
        self.assertEqual(resumed.state['runtime_status'], 'failed')
        st_ok = resumed.advance(retry=True)
        self.assertEqual(st_ok['runtime_status'], 'paused')
        self.assertEqual(st_ok['next_index'], 3)
        resumed.close()

    def test_hard_exit_recovers_saved_response_without_repeating_model_call(self):
        worker = '''
import os, sys
from pathlib import Path
from unittest.mock import patch
from test_phase2_engine import ScriptedV2Client
from sanctions_demo.config import ModelConfig
from sanctions_demo.engine import GenericSimulationSession, persist_step_artifacts

config = ModelConfig('test-key', 'mock', 'https://api.deepseek.com', 'test')
session = GenericSimulationSession.resume(Path(sys.argv[1]), config=config, client=ScriptedV2Client())
def exit_after_audit(*args, **kwargs):
    persist_step_artifacts(*args, **kwargs)
    os._exit(42)
with patch('sanctions_demo.engine.persist_step_artifacts', exit_after_audit):
    session.advance()
'''
        session = GenericSimulationSession.create(config=self.config, runs_root=self.runs_root, client=ScriptedV2Client())
        folder = session.run_dir
        session.close()
        result = subprocess.run(
            [sys.executable, '-c', worker, str(folder)], cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parent)},
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 42, result.stderr.decode())
        client = ScriptedV2Client()
        resumed = GenericSimulationSession.resume(folder, config=self.config, client=client)
        self.addCleanup(resumed.close)
        self.assertEqual(resumed.state['next_index'], 0)
        response = next((folder / 'steps').glob('*/response.json'))
        original = response.read_bytes()
        self.assertEqual(resumed.advance()['next_index'], 1)
        self.assertEqual(client.calls, [])
        self.assertEqual(response.read_bytes(), original)
        self.assertEqual(resumed.advance()['next_index'], 2)
        self.assertEqual([call[0] for call in client.calls], [2])

    def test_invalid_output_is_audited_and_retryable_before_state_changes(self):
        client = ScriptedV2Client()
        session = GenericSimulationSession.create(config=self.config, runs_root=self.runs_root, client=client)
        self.addCleanup(session.close)

        def bad_output(request):
            response = generate(request)
            message = response['choices'][0]['message']
            output = json.loads(message['content'])
            if output['skill_code'] == 'final_decision':
                row = output['product_decisions'][0]
                output['product_decisions'].append({**row, 'outcome': 'retain'})
            else:
                output['product_requests'] = {'hts': '8528.72.64', 'request': 'delete'}
            message['content'] = json.dumps(output)
            return response

        generate = client.generate
        for step_index in (2, 12, 15):
            while session.state['next_index'] < step_index:
                session.advance()
            with patch.object(client, 'generate', side_effect=bad_output):
                failed = session.advance()
            self.assertEqual(failed['next_index'], step_index)
            self.assertEqual(failed['runtime_status'], 'failed')
            audit = next((session.run_dir / 'steps').glob(f'step_{step_index + 1:03d}_*/validation.json'))
            self.assertFalse(json.loads(audit.read_text(encoding='utf-8'))['passed'])
            self.assertEqual(session.advance(retry=True)['next_index'], step_index + 1)
        self.assertEqual(session.state['products']['8528.72.64']['final_decision'], 'delete')

    def test_post_adjustment_starts_new_review_round_and_persists_product_adjustment(self):
        client = ScriptedV2Client()
        session = GenericSimulationSession.create(config=self.config, runs_root=self.runs_root, client=client)
        total = session.state['total_steps']
        for _ in range(total - 1):
            session.advance()
        generate = client.generate

        def request_review(request):
            response = generate(request)
            message = response['choices'][0]['message']
            output = json.loads(message['content'])
            output.update(adjustment_action='trigger_re_evaluation', trigger_re_evaluation=True, product_adjustments=[])
            message['content'] = json.dumps(output)
            return response

        with patch.object(client, 'generate', side_effect=request_review):
            state = session.advance()
        self.assertEqual(state['next_index'], total)
        self.assertEqual(state['stage'], '02_evaluate')
        self.assertGreater(state['total_steps'], total)
        with self.assertRaises(ValueError):
            session.lock()
        folder = session.run_dir
        session.close()
        resumed = GenericSimulationSession.resume(folder, config=self.config, client=client)
        self.addCleanup(resumed.close)
        for _ in range(state['total_steps'] - total):
            state = resumed.advance()
        self.assertEqual(state['runtime_status'], 'completed')
        self.assertEqual(state['products']['8528.72.64']['adjustment_action'], 'approve_exemption')
        self.assertEqual(state['action_log'][-1]['step'], state['total_steps'])

    def test_paired_branching_and_locked_history_unlock(self):
        client = ScriptedV2Client()
        parent = GenericSimulationSession.create(
            case_id='section301_2018_v2', condition='baseline', config=self.config,
            runs_root=self.runs_root, client=client,
        )
        # 跑到分叉点（第8步结束）
        for _ in range(parent.case['branch_after_index']):
            parent.advance()
        self.assertTrue((parent.run_dir / 'branch_point_snapshot.json').is_file())
        parent.close()

        run_a = fork_paired_run(
            parent_run_dir=parent.run_dir, new_condition='baseline',
            config=self.config, runs_root=self.runs_root, client=client,
        )
        run_b = fork_paired_run(
            parent_run_dir=parent.run_dir, new_condition='retaliation_and_cost',
            config=self.config, runs_root=self.runs_root, client=client,
        )
        total = len(run_a.case['workflow_plan'])
        while run_a.state['next_index'] < total:
            run_a.advance()
        while run_b.state['next_index'] < total:
            run_b.advance()

        # 未锁定时禁止对比并解锁历史
        with self.assertRaises(CabinetError):
            compare_paired_runs(run_a.run_dir, run_b.run_dir)

        run_a.lock()
        run_b.lock()
        diff = compare_paired_runs(run_a.run_dir, run_b.run_dir)
        self.assertEqual(diff['branch_point_sha256'], run_a.state['branch_point_sha256'])
        self.assertEqual(diff['run_a']['condition'], 'baseline')
        self.assertEqual(diff['run_b']['condition'], 'retaliation_and_cost')
        # 9018.12.00 在两个情景下发生合理分化
        by_hts = {p['hts']: p for p in diff['product_comparison']}
        self.assertFalse(by_hts['8528.72.64']['diverged'])
        self.assertEqual(by_hts['8528.72.64']['run_a']['final_decision'], 'delete')
        self.assertTrue(by_hts['9018.12.00']['diverged'])
        self.assertIsNotNone(diff['held_out_history'])
        self.assertEqual(diff['held_out_history']['products']['8528.72.64']['result'], '未进入首批最终清单')
        run_a.close()
        run_b.close()

    def test_unfinished_runs_cannot_lock_or_unlock_held_out_history(self):
        service = WebService(runs_root=self.runs_root, client=ScriptedV2Client(), model='mock')
        self.addCleanup(service.executor.shutdown)
        self.addCleanup(lambda: [session.close() for session in service.v2_sessions.values()])
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}
        run_a = http.post('/api/v2/runs', json={}, headers=headers).json()
        a = run_a['manifest']['run_id']
        branch_step = run_a['case']['branch_after_index']
        for _ in range(branch_step):
            self.assertEqual(http.post(f'/api/v2/runs/{a}/advance', json={}, headers=headers).status_code, 200)
        run_b = http.post(f'/api/v2/runs/{a}/fork', json={'condition': 'foreign_retaliation'}, headers=headers).json()
        b = run_b['manifest']['run_id']
        for run_id in (a, b):
            self.assertEqual(http.post(f'/api/v2/runs/{run_id}/lock', headers=headers).status_code, 400)
            snapshot = http.get(f'/api/v2/runs/{run_id}').json()
            self.assertFalse(snapshot['manifest']['locked'])
            self.assertFalse(snapshot['state']['locked'])
            self.assertEqual(snapshot['state']['next_index'], branch_step)

        # 模拟升级前已被错误锁定的部分存档。
        for run_id in (a, b):
            for name in ('manifest.json', 'state_latest.json'):
                path = self.runs_root / run_id / name
                data = json.loads(path.read_text(encoding='utf-8'))
                data['locked'] = True
                path.write_text(json.dumps(data), encoding='utf-8')
        comparison = http.get('/api/v2/compare', params={'run_a': a, 'run_b': b})
        self.assertEqual(comparison.status_code, 400)
        self.assertNotIn('held_out_history', comparison.json())
        self.assertTrue(http.get(f'/api/v2/runs/{a}/drawers').json()['held_out_history_locked'])

    def test_comparison_reports_rate_and_adjustment_differences_and_keeps_same_scenario_history_locked(self):
        client = ScriptedV2Client()
        case = create_custom_case({
            'title': '税率与证据校验', 'simulation_mode': 'strict_cutoff_eval', 'cutoff_date': '2026-12-01',
            'products': [{'label': '商品 A', 'hts': 'A'}],
            'facts': [{'text': '公开材料中提出50%的备选税率。', 'public_date': '2026-11-29'}],
            'actors': [{'label': '测试机构', 'camp': 'gov_decision', 'sub_role': 'final_authority'}],
        }, custom_cases_dir=Path(self.temp.name) / 'cases')
        case['history_file'] = 'history.json'
        history_root = Path(self.temp.name)
        write_json(history_root / 'history.json', {'products': {'A': {'result': '留出结果'}}})
        root = GenericSimulationSession.create(
            case=case, config=self.config, runs_root=self.runs_root, client=client,
        )
        self.addCleanup(root.close)
        generate = client.generate

        def model_output(request):
            result = generate(request)
            message = result['choices'][0]['message']
            output = json.loads(message['content'])
            prompt = request['messages'][0]['content']
            if output['skill_code'] == 'initiate_action':
                output['evidence_ids'] = ['A']
            elif output['skill_code'] == 'post_adjustment' and '采用公开材料中的备选税率' in prompt:
                output.update(adjustment_action='escalate', summary='模拟将该标的物税率提高到50%',
                              product_adjustments=[{'hts': 'A', 'new_additional_rate_pct': 50}])
            message['content'] = json.dumps(output, ensure_ascii=False)
            return result

        with patch.object(client, 'generate', side_effect=model_output):
            failure = root.advance()
        self.assertEqual(failure['next_index'], 0)
        self.assertIn('红线6', failure['errors'][0]['error'])
        root.advance(retry=True)
        repeated = fork_paired_run(
            parent_run_dir=root.run_dir, new_condition='baseline', config=self.config, client=client,
        )
        changed = fork_paired_run(
            parent_run_dir=root.run_dir, new_condition='baseline',
            custom_variable_note='采用公开材料中的备选税率', config=self.config, client=client,
        )
        for run in (repeated, changed):
            self.addCleanup(run.close)
        with patch.object(client, 'generate', side_effect=model_output):
            for run in (root, repeated, changed):
                while run.state['next_index'] < run.state['total_steps']:
                    state = run.advance()
                    self.assertNotEqual(state['runtime_status'], 'failed', state['errors'])
                run.lock()
        same = compare_paired_runs(root.run_dir, repeated.run_dir, history_root=history_root)
        self.assertFalse(same['scenarios_differ'])
        self.assertIsNone(same['held_out_history'])
        different = compare_paired_runs(root.run_dir, changed.run_dir, history_root=history_root)
        self.assertTrue(different['scenarios_differ'])
        self.assertIsNotNone(different['held_out_history'])
        row = different['product_comparison'][0]
        self.assertEqual(row['run_a']['final_decision'], row['run_b']['final_decision'])
        self.assertEqual((row['run_a']['additional_rate_pct'], row['run_b']['additional_rate_pct']), (25, 50))
        self.assertEqual(row['differences'], ['additional_rate_pct', 'adjustment_action'])
        self.assertTrue(row['diverged'])
        service = WebService(runs_root=self.runs_root, history_root=history_root, client=client)
        self.addCleanup(service.executor.shutdown)
        with TestClient(create_app(service=service)) as http:
            audit = f'/api/v2/runs/{root.run_id}/drawers'
            self.assertFalse(http.get(audit).json()['held_out_history_locked'])
            same_pair = {'run_a': root.run_id, 'run_b': repeated.run_id}
            self.assertIsNone(http.get('/api/v2/compare', params=same_pair).json()['held_out_history'])
            self.assertEqual(http.delete(
                f'/api/v2/runs/{changed.run_id}', params={'force': 'true'}, headers={'X-Demo-Action': 'local'},
            ).status_code, 200)
            self.assertTrue(http.get(audit).json()['held_out_history_locked'])

    def test_duplicate_advance_is_rejected_while_busy_and_after_position_changes(self):
        client = ScriptedV2Client()
        service = WebService(runs_root=self.runs_root, client=client, model='mock')
        self.addCleanup(service.executor.shutdown)
        self.addCleanup(lambda: [session.close() for session in service.v2_sessions.values()])
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}
        run_id = http.post('/api/v2/runs', json={}, headers=headers).json()['manifest']['run_id']
        path = f'/api/v2/runs/{run_id}/advance'
        entered, release = Event(), Event()
        generate = client.generate

        def wait_then_generate(request):
            entered.set()
            self.assertTrue(release.wait(5))
            return generate(request)

        def advance():
            return http.post(path, json={'expected_index': 0}, headers=headers)

        with patch.object(client, 'generate', side_effect=wait_then_generate), ThreadPoolExecutor() as executor:
            first = executor.submit(advance)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(advance().status_code, 409)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5).status_code, 200)
        self.assertEqual(advance().status_code, 409)
        self.assertEqual(len(client.calls), 1)

    def test_custom_case_ids_are_unique_and_products_are_preserved(self):
        service = WebService(runs_root=self.runs_root, custom_cases_dir=Path(self.temp.name) / 'cases')
        self.addCleanup(service.executor.shutdown)
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}
        payload = {
            'title': '案例 A', 'cutoff_date': '2026-12-01',
            'actors': [{'label': 'USTR', 'camp': 'gov_decision', 'sub_role': 'final_authority'}],
            'facts': [{'text': '拟议措施'}],
            'products': [
                {'label': 'A', 'hts': 'A', 'proposed_additional_rate_pct': 0},
                {'label': 'B', 'hts': 'B', 'proposed_additional_rate_pct': '12.5'},
            ],
        }
        with patch('sanctions_demo.engine.datetime') as clock:
            clock.now.return_value.strftime.return_value = '20261204_110000'
            first = http.post('/api/v2/cases', json=payload, headers=headers).json()['case']
            payload['title'] = '案例 B'
            second = http.post('/api/v2/cases', json=payload, headers=headers).json()['case']
        self.assertNotEqual(first['case_id'], second['case_id'])
        self.assertEqual([p['proposed_additional_rate_pct'] for p in first['products']], [0, 12.5])
        self.assertEqual(load_v2_case(first['case_id'], custom_cases_dir=service.custom_cases_dir)['title'], '案例 A')
        payload['products'][1]['hts'] = 'A'
        self.assertEqual(http.post('/api/v2/cases', json=payload, headers=headers).status_code, 400)

    def test_saved_model_is_restored_and_an_existing_run_keeps_its_model(self):
        config_file = Path(self.temp.name) / 'app.env'
        service = WebService(config_file=config_file, runs_root=self.runs_root, client=ScriptedV2Client())
        self.addCleanup(service.executor.shutdown)
        service.v2_save_model_config('test-key', 'original-model', 'https://api.deepseek.com')
        created = service.v2_start('section301_2018_v2', 'baseline')
        run_id = created['manifest']['run_id']
        service.v2_save_model_config('test-key', 'new-model', 'https://api.deepseek.com')
        restarted = WebService(config_file=config_file, runs_root=self.runs_root, client=ScriptedV2Client())
        self.addCleanup(restarted.executor.shutdown)
        self.addCleanup(lambda: [session.close() for session in restarted.v2_sessions.values()])
        self.assertEqual(restarted.v2_get_model_config()['model'], 'new-model')
        advanced = restarted.v2_advance(run_id, False)
        detail = restarted.v2_step_detail(run_id, advanced['step_folders'][0])
        self.assertEqual(detail['request']['model'], 'original-model')
        self.assertEqual(advanced['manifest']['model_name'], 'original-model')

    def test_v2_web_api_flow(self):
        client = ScriptedV2Client()
        root = Path(self.temp.name)
        service = WebService(
            client=client, output_root=root / 'records', archives_root=root / 'archives',
            runs_root=root / 'runs', custom_cases_dir=root / 'custom_cases', model='mock',
        )
        self.addCleanup(lambda: service.executor.shutdown(wait=True))
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}

        home_res = http.get('/')
        self.assertEqual(home_res.status_code, 200)
        self.assertIn('贸易制裁推演沙盘', home_res.text)
        self.assertEqual(http.get('/stage').status_code, 200)
        self.assertEqual(http.get('/v2').status_code, 200)

        # 测试通过向导表单创建全新案例并立即启动推演
        custom_payload = {
            'title': '2026年动力电池关税测试案例',
            'tool_id': 'tariff_301',
            'cutoff_date': '2026-12-01',
            'simulation_mode': 'strict_cutoff_eval',
            'products': [{'hts': '8507.60.00', 'label': '动力锂电池', 'proposed_additional_rate_pct': 50}],
            'facts': [{'label': '拟议公告', 'public_date': '2026-12-01', 'text': '拟对动力锂电池加征50%关税。'}],
            'actors': [
                {'label': '电池协会', 'camp': 'interest_group', 'stance': 'support_protection', 'background': '支持保护本土电池制造。'},
                {'label': '车企联盟', 'camp': 'interest_group', 'stance': 'oppose_tariff', 'background': '担心短期供应链涨价。'},
                {'label': '301委员会', 'camp': 'gov_decision', 'sub_role': 'review_committee', 'stance': 'neutral_review', 'background': ''},
                {'label': 'USTR', 'camp': 'gov_decision', 'sub_role': 'final_authority', 'stance': 'neutral_review', 'background': ''},
                {'label': '目标国政府', 'camp': 'target_gov', 'stance': 'counter_and_consult', 'background': '反对单边加税。'},
            ],
        }
        self.assertEqual(http.post('/api/v2/cases', json=custom_payload, headers=headers).status_code, 400)
        for actor in custom_payload['actors']:
            actor['background'] = ''
        created_case = http.post('/api/v2/cases', json=custom_payload, headers=headers)
        self.assertEqual(created_case.status_code, 200)
        custom_id = created_case.json()['case']['case_id']
        self.assertEqual(created_case.json()['case']['settings'], [])
        started_custom = http.post('/api/v2/runs', json={'case_id': custom_id, 'condition': 'baseline'}, headers=headers)
        self.assertEqual(started_custom.status_code, 200)
        custom_run_id = started_custom.json()['manifest']['run_id']
        self.assertEqual(http.post(f'/api/v2/runs/{custom_run_id}/advance', json={'retry': False}, headers=headers).status_code, 200)

        cat = http.get('/api/v2/catalog').json()
        self.assertEqual(len(cat['cases']), len(list_v2_cases(custom_cases_dir=service.custom_cases_dir)))
        self.assertTrue(any(c['case_id'] == custom_id and c['is_custom'] for c in cat['cases']))
        case_301_meta = next(c for c in cat['cases'] if c['case_id'] == 'section301_2018_v2')
        self.assertEqual([o['key'] for o in case_301_meta['comparison_options']], ['foreign_retaliation', 'domestic_cost_focus'])

        # 测试自选单个自定义变量开启对照推演
        custom_var_run = http.post(
            '/api/v2/runs',
            json={
                'case_id': 'section301_2018_v2',
                'condition': 'baseline',
                'custom_variable_note': '假设仅延长医疗器械一年豁免过渡期',
            },
            headers=headers,
        )
        self.assertEqual(custom_var_run.status_code, 200)
        cv_id = custom_var_run.json()['manifest']['run_id']
        self.assertEqual(
            http.post(f'/api/v2/runs/{cv_id}/advance', json={'retry': False}, headers=headers).status_code,
            200,
        )
        cv_detail = http.get(f'/api/v2/runs/{cv_id}').json()
        self.assertEqual(cv_detail['state']['custom_variable_note'], '假设仅延长医疗器械一年豁免过渡期')
        step_req = http.get(f'/api/v2/runs/{cv_id}/steps/{cv_detail["step_folders"][0]}').json()['request']
        self.assertNotIn('假设仅延长医疗器械一年豁免过渡期', step_req['messages'][0]['content'])
        for _ in range(cv_detail['case']['branch_after_index']):
            self.assertEqual(http.post(f'/api/v2/runs/{cv_id}/advance', json={}, headers=headers).status_code, 200)
        first_alternate_step = http.get(f'/api/v2/runs/{cv_id}').json()['step_folders'][-1]
        request_after_branch = http.get(f'/api/v2/runs/{cv_id}/steps/{first_alternate_step}').json()['request']
        self.assertIn('假设仅延长医疗器械一年豁免过渡期', request_after_branch['messages'][0]['content'])

        started = http.post('/api/v2/runs', json={'case_id': 'section301_2018_v2', 'condition': 'baseline'}, headers=headers).json()
        run_id = started['manifest']['run_id']

        for _ in range(started['case']['branch_after_index']):
            res = http.post(f'/api/v2/runs/{run_id}/advance', json={'retry': False}, headers=headers)
            self.assertEqual(res.status_code, 200)

        # 验证目标国视角抽屉3隔离
        china_view = http.get(f'/api/v2/runs/{run_id}/drawer-view/china_gov').json()
        self.assertEqual(china_view['drawers']['03_lobby_and_pressure'], [])

        # 从分叉点派生 A/B 并锁定比较
        a = http.post(f'/api/v2/runs/{run_id}/fork', json={'condition': 'baseline'}, headers=headers).json()['manifest']['run_id']
        b = http.post(f'/api/v2/runs/{run_id}/fork', json={'condition': 'retaliation_and_cost'}, headers=headers).json()['manifest']['run_id']
        total = len(started['case']['workflow_plan'])
        for r_id in (a, b):
            for _ in range(total - started['case']['branch_after_index']):
                self.assertEqual(http.post(f'/api/v2/runs/{r_id}/advance', json={'retry': False}, headers=headers).status_code, 200)
            self.assertEqual(http.post(f'/api/v2/runs/{r_id}/lock', headers=headers).status_code, 200)

        cmp_res = http.get(f'/api/v2/compare?run_a={a}&run_b={b}')
        self.assertEqual(cmp_res.status_code, 200)
        self.assertIn('held_out_history', cmp_res.json())

        # 验证步骤审计详情接口
        run_a_detail = http.get(f'/api/v2/runs/{a}').json()
        first_folder = run_a_detail['step_folders'][0]
        step_res = http.get(f'/api/v2/runs/{a}/steps/{first_folder}')
        self.assertEqual(step_res.status_code, 200)
        self.assertTrue(step_res.json()['validation']['passed'])

    def test_condition_changes_begin_after_the_shared_workflow(self):
        cases = (
            ('section301_2018_v2', 'foreign_retaliation', 8),
            ('entity_list_export_control_demo', 'retaliation_and_cost', 1),
        )
        for case_id, condition, branch_step in cases:
            with self.subTest(case_id=case_id):
                case = load_v2_case(case_id)
                self.assertEqual(case['branch_after_index'], branch_step)
                baseline = initial_v2_state(case, run_id='baseline', condition='baseline', model_name='mock')
                alternate = initial_v2_state(case, run_id='alternate', condition=condition, model_name='mock')
                for index in range(branch_step):
                    self.assertEqual(
                        build_v2_step_request(case, baseline, index)[0],
                        build_v2_step_request(case, alternate, index)[0],
                    )
                baseline_request, _, baseline_skill, _ = build_v2_step_request(case, baseline, branch_step)
                alternate_request, _, alternate_skill, _ = build_v2_step_request(case, alternate, branch_step)
                self.assertNotEqual(baseline_request, alternate_request)
                if case['tool_id'] == 'entity_list':
                    self.assertEqual(baseline_skill, 'review_recommendation')
                    self.assertEqual(alternate_skill, baseline_skill)
                    self.assertIn(case['conditions'][condition]['committee_instruction'], alternate_request['messages'][0]['content'])
                else:
                    self.assertEqual((baseline_skill, alternate_skill), ('bilateral_consult', 'targeted_retaliation'))
        with self.assertRaisesRegex(ValueError, '选择一项'):
            initial_v2_state(case, run_id='mixed', condition=condition, model_name='mock', custom_variable_note='自定义')

        client = ScriptedV2Client()
        parent = GenericSimulationSession.create(
            case_id='entity_list_export_control_demo', config=self.config,
            runs_root=self.runs_root, client=client,
        )
        self.addCleanup(parent.close)
        self.assertEqual(parent.advance()['next_index'], 1)
        child = fork_paired_run(
            parent_run_dir=parent.run_dir, new_condition='retaliation_and_cost',
            config=self.config, runs_root=self.runs_root, client=client,
        )
        self.addCleanup(child.close)
        self.assertEqual(child.state['next_index'], 1)
        shared = 'steps/step_001_bis_initiate_action_attempt1/request.json'
        self.assertEqual((child.run_dir / shared).read_bytes(), (parent.run_dir / shared).read_bytes())
        self.assertEqual(child.advance()['next_index'], 2)
        review_request = next((child.run_dir / 'steps').glob('step_002_*/request.json'))
        request = json.loads(review_request.read_text(encoding='utf-8'))
        instruction = child.case['conditions']['retaliation_and_cost']['committee_instruction']
        self.assertIn(instruction, request['messages'][0]['content'])

    def test_legacy_treatment_resumes_with_original_timing_and_cannot_fork_baseline(self):
        client = ScriptedV2Client()
        note = '提高医院采购可及性的审查权重'
        original_initial_state = initial_v2_state

        def legacy_initial_state(*args, **kwargs):
            state = original_initial_state(*args, **kwargs)
            state['scenario_timing'] = 'from_start'
            return state

        with patch('sanctions_demo.engine.initial_v2_state', side_effect=legacy_initial_state):
            original = GenericSimulationSession.create(
                config=self.config, runs_root=self.runs_root, client=client, custom_variable_note=note,
            )
        original.advance()
        folder = original.run_dir
        # 模拟还未保存情景规则版本的旧检查点。
        state = original.state
        state.pop('scenario_timing')
        original.graph.update_state(original.graph_config, {'sim': state}, as_node='execute_step')
        write_json(folder / 'state_latest.json', state)
        original.close()

        service = WebService(runs_root=self.runs_root, client=client, model='mock')
        self.addCleanup(service.executor.shutdown)
        self.addCleanup(lambda: [session.close() for session in service.v2_sessions.values()])
        with TestClient(create_app(service=service)) as http:
            headers = {'X-Demo-Action': 'local'}
            run_path = f'/api/v2/runs/{state["run_id"]}'
            branch_step = original.case['branch_after_index']
            for _ in range(branch_step - 1):
                result = http.post(run_path + '/advance', json={}, headers=headers)
                self.assertEqual(result.status_code, 200, result.text)
            snapshot = result.json()
            self.assertEqual(snapshot['state']['scenario_timing'], 'from_start')
            second_step = next(name for name in snapshot['step_folders'] if name.startswith('step_002_'))
            request = http.get(run_path + f'/steps/{second_step}').json()['request']
            self.assertIn(note, request['messages'][0]['content'])
            self.assertIn('分叉前已使用对照变量', snapshot['fork_block_reason'])
            split = http.post(run_path + '/fork', json={'condition': 'baseline'}, headers=headers)
            self.assertEqual(split.status_code, 400)
            self.assertIn('分叉前已使用对照变量', split.json()['detail'])
            self.assertEqual(len(http.get('/api/v2/runs').json()['runs']), 1)

    def test_legacy_entity_list_replays_but_cannot_start_a_branch_after_erc_review(self):
        case = load_v2_case('entity_list_export_control_demo')
        case['branch_after_index'] = 2
        client = ScriptedV2Client()
        parent = GenericSimulationSession.create(
            case=case, config=self.config, runs_root=self.runs_root, client=client,
        )
        self.addCleanup(parent.close)
        for _ in case['workflow_plan']:
            parent.advance()
        parent.lock()
        service = WebService(runs_root=self.runs_root, client=client, model='mock')
        self.addCleanup(service.executor.shutdown)
        with TestClient(create_app(service=service)) as http:
            path = f'/api/v2/runs/{parent.run_id}'
            snapshot = http.get(path).json()
            self.assertEqual(snapshot['branch_step_index'], 2)
            self.assertEqual(snapshot['resolved_steps'][1]['resolved_skill'], 'review_recommendation')
            self.assertIn('ERC 审查之后', snapshot['fork_block_reason'])
            result = http.post(path + '/fork', json={'condition': 'retaliation_and_cost'}, headers={'X-Demo-Action': 'local'})
            self.assertEqual(result.status_code, 400)
            self.assertIn('BIS 立项后', result.json()['detail'])
            self.assertEqual(len(http.get('/api/v2/runs').json()['runs']), 1)

    def test_entity_list_and_congress_bill_workflows_execute_end_to_end(self):
        client = ScriptedV2Client()
        for case_id in ('entity_list_export_control_demo', 'congress_trade_bill_demo'):
            session = GenericSimulationSession.create(
                case_id=case_id, condition='baseline', config=self.config,
                runs_root=self.runs_root, client=client,
            )
            total = len(session.case['workflow_plan'])
            for _ in range(total):
                st = session.advance()
            self.assertEqual(st['next_index'], total)
            self.assertIn(st['runtime_status'], ('completed', 'awaiting_evidence'))
            session.close()

    def test_entity_list_initiation_is_confidential_in_new_and_existing_runs(self):
        session = GenericSimulationSession.create(
            case_id='entity_list_export_control_demo', config=self.config,
            runs_root=self.runs_root, client=ScriptedV2Client(),
        )
        self.addCleanup(session.close)
        state = session.advance()
        drawers = state['drawers']
        entry = drawers['05_gov_internal'][0]
        self.assertEqual(entry['skill_code'], 'initiate_action')
        self.assertFalse(entry['published'])
        self.assertEqual(state['action_log'][0]['drawer'], '05_gov_internal')
        actors = {actor['id']: actor for actor in session.case['actors']}
        self.assertIn(entry, build_actor_drawer_view(session.case, drawers, actors['erc'], [])['drawers']['05_gov_internal'])
        for drawer, materials in build_actor_drawer_view(session.case, drawers, actors['us_semi_supplier'], [])['drawers'].items():
            self.assertNotIn(entry['id'], {item['id'] for item in materials}, drawer)
        drawers['01_official_facts'].append({**entry, 'visibility': 'public', 'published': True})
        public_view = build_actor_drawer_view(session.case, drawers, actors['us_semi_supplier'], [])
        self.assertNotIn(entry['id'], {item['id'] for item in public_view['drawers']['01_official_facts']})

    def test_v2_allows_creating_run_without_key_and_supports_model_config_api(self):
        root = Path(self.temp.name)
        missing_env = root / 'missing.env'
        service = WebService(
            config_file=missing_env, output_root=root / 'records', archives_root=root / 'archives',
            runs_root=root / 'runs', custom_cases_dir=root / 'custom_cases', model='deepseek-flash',
        )
        self.addCleanup(lambda: service.executor.shutdown(wait=True))
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}

        cfg_before = http.get('/api/v2/model-config').json()
        self.assertFalse(cfg_before['ready'])

        # 即使尚未配置密钥，也可以先创建场次并进入主舞台查看设定
        started = http.post('/api/v2/runs', json={'case_id': 'section301_2018_v2', 'condition': 'baseline'}, headers=headers)
        self.assertEqual(started.status_code, 200)
        run_id = started.json()['manifest']['run_id']

        # 真正点击推进调用模型时才提示需要配置密钥
        adv_fail = http.post(f'/api/v2/runs/{run_id}/advance', json={'retry': False}, headers=headers)
        self.assertEqual(adv_fail.status_code, 400)
        self.assertIn('配置', adv_fail.json()['detail'])

        # 通过网页接口保存密钥到临时配置文件后立即可用，且 GET 不回显密钥
        saved = http.post('/api/v2/model-config', json={
            'base_url': 'https://example.junieapi.com/v1',
            'model': 'deepseek-chat',
            'api_key': 'sk-test-secret-only',
        }, headers=headers)
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()['ready'])
        self.assertEqual(saved.json()['model'], 'deepseek-chat')
        self.assertNotIn('sk-test-secret-only', json.dumps(saved.json()))
        self.assertTrue(missing_env.is_file())

    def test_step3_parent_direct_fork_siblings_and_custom_fork_note(self):
        client = ScriptedV2Client()
        root = Path(self.temp.name)
        service = WebService(
            client=client, output_root=root / 'records', archives_root=root / 'archives',
            runs_root=root / 'runs', custom_cases_dir=root / 'custom_cases', model='mock',
        )
        self.addCleanup(lambda: service.executor.shutdown(wait=True))
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}

        # 1. 母场跑完全部 18 步（含第 8 步分叉点）
        parent = http.post('/api/v2/runs', json={'case_id': 'section301_2018_v2', 'condition': 'baseline'}, headers=headers).json()
        p_id = parent['manifest']['run_id']
        total = len(parent['case']['workflow_plan'])
        branch_idx = parent['case']['branch_after_index']
        for _ in range(total):
            self.assertEqual(http.post(f'/api/v2/runs/{p_id}/advance', json={'retry': False}, headers=headers).status_code, 200)

        # 2. 从已完成母场派生单变量子场 B（foreign_retaliation）与自定义变量子场 C
        child_b = http.post(f'/api/v2/runs/{p_id}/fork', json={'condition': 'foreign_retaliation'}, headers=headers).json()
        b_id = child_b['manifest']['run_id']
        # 子场 B 只保留分叉点前（<=8）的步骤审计目录，不包含母场 9..18 步
        self.assertEqual(len(child_b['step_folders']), branch_idx)
        self.assertEqual(child_b['state']['next_index'], branch_idx)

        child_c = http.post(
            f'/api/v2/runs/{b_id}/fork',
            json={'condition': 'baseline', 'custom_variable_note': '假设延长医院采购豁免一年'},
            headers=headers,
        ).json()
        c_id = child_c['manifest']['run_id']
        self.assertEqual(child_c['state']['custom_variable_note'], '假设延长医院采购豁免一年')

        # 3. 验证三者都在同一 sibling_runs 同源家族中
        sibs = http.get(f'/api/v2/runs/{p_id}').json()['sibling_runs']
        self.assertEqual({s['run_id'] for s in sibs}, {p_id, b_id, c_id})

        # 4. 跑完 B 并锁定母场 P 与子场 B，验证可直接对比 P vs B（无需丢弃母场）
        for _ in range(total - branch_idx):
            self.assertEqual(http.post(f'/api/v2/runs/{b_id}/advance', json={'retry': False}, headers=headers).status_code, 200)
        self.assertEqual(http.post(f'/api/v2/runs/{p_id}/lock', headers=headers).status_code, 200)
        self.assertEqual(http.post(f'/api/v2/runs/{b_id}/lock', headers=headers).status_code, 200)

        cmp_res = http.get(f'/api/v2/compare?run_a={p_id}&run_b={b_id}')
        self.assertEqual(cmp_res.status_code, 200)
        self.assertIn('held_out_history', cmp_res.json())

        # 5. 验证删除接口：缺少本机标记返回 403；未锁定场次可直接删除；已锁定场次需 force=true
        self.assertEqual(http.delete(f'/api/v2/runs/{c_id}').status_code, 403)
        del_unblocked = http.delete(f'/api/v2/runs/{c_id}', headers=headers)
        self.assertEqual(del_unblocked.status_code, 200)
        self.assertEqual(http.get(f'/api/v2/runs/{c_id}').status_code, 404)

        self.assertEqual(http.delete(f'/api/v2/runs/{b_id}', headers=headers).status_code, 409)
        del_forced = http.delete(f'/api/v2/runs/{b_id}?force=true', headers=headers)
        self.assertEqual(del_forced.status_code, 200)
        remaining_ids = {r['run_id'] for r in del_forced.json()['runs']}
        self.assertNotIn(b_id, remaining_ids)
        self.assertIn(p_id, remaining_ids)

    def test_custom_case_workflows_respect_tool_confidentiality_stance_and_hearing_responses(self):
        cases_dir = Path(self.temp.name) / 'custom_workflows'
        base_actors = [
            {'label': '本土保护协会', 'camp': 'interest_group', 'stance': 'support_protection', 'background': '支持保护本土产业。'},
            {'label': '下游进口联盟', 'camp': 'interest_group', 'stance': 'oppose_tariff', 'background': '反对加征限制。'},
            {'label': '强硬派议员', 'camp': 'congress', 'stance': 'support_protection', 'background': '要求从严。'},
            {'label': '审查委', 'camp': 'gov_decision', 'sub_role': 'review_committee', 'stance': 'neutral_review', 'background': ''},
            {'label': '拍板端', 'camp': 'gov_decision', 'sub_role': 'final_authority', 'stance': 'neutral_review', 'background': ''},
            {'label': '目标国政府', 'camp': 'target_gov', 'stance': 'counter_and_consult', 'background': '反对单边措施。'},
        ]

        # 1. 实体清单：保密立项后直接设分叉点，事前无游说与国会施压，落地后再由反对派申请许可、国会致函施压
        el_case = create_custom_case({
            'title': '自定义实体清单测试', 'tool_id': 'entity_list', 'cutoff_date': '2026-12-01',
            'products': [{'hts': 'EDA_01', 'label': 'EDA工具', 'proposed_additional_rate_pct': 0}],
            'facts': [{'label': '立项背景', 'public_date': '2026-12-01', 'text': '内部安全评估立项。'}],
            'actors': base_actors,
        }, custom_cases_dir=cases_dir)
        self.assertEqual(el_case['branch_after_index'], 1)
        el_steps = [(s['stage'], s['skill_code']) for s in el_case['workflow_plan']]
        self.assertEqual(el_steps[:3], [
            ('01_initiate', 'initiate_action'),
            ('02_evaluate', 'review_recommendation'),
            ('03_decide', 'final_decision'),
        ])
        self.assertEqual(el_steps[3:], [
            ('04_adjust', 'request_exemption'),
            ('04_adjust', 'congressional_letter'),
            ('04_adjust', 'post_adjustment'),
        ])
        exemption_step = next(s for s in el_case['workflow_plan'] if s['skill_code'] == 'request_exemption')
        exemption_actor = next(a for a in el_case['actors'] if a['id'] == exemption_step['actor_id'])
        self.assertEqual(exemption_actor['stance'], 'oppose_tariff')

        # 2. 关税类：审查提问后必须跟对应利益集团的回应步，且申请豁免角色不能是保护派
        tariff_case = create_custom_case({
            'title': '自定义关税测试', 'tool_id': 'tariff_301', 'cutoff_date': '2026-12-01',
            'products': [{'hts': '8507.60.00', 'label': '动力电池', 'proposed_additional_rate_pct': 50}],
            'facts': [{'label': '拟议清单', 'public_date': '2026-12-01', 'text': '拟加征50%关税。'}],
            'actors': base_actors,
        }, custom_cases_dir=cases_dir)
        t_skills = [s['skill_code'] for s in tariff_case['workflow_plan']]
        q_idx = t_skills.index('review_question')
        r_idx = t_skills.index('review_recommendation')
        self.assertEqual(t_skills[q_idx + 1:r_idx], ['hearing_response', 'hearing_response'])
        t_ex_step = next(s for s in tariff_case['workflow_plan'] if s['skill_code'] == 'request_exemption')
        t_ex_actor = next(a for a in tariff_case['actors'] if a['id'] == t_ex_step['actor_id'])
        self.assertEqual(t_ex_actor['stance'], 'oppose_tariff')

        # 3. 若只有保护派利益集团，不强行安排其执行 request_exemption
        protection_only = create_custom_case({
            'title': '仅保护派测试', 'tool_id': 'tariff_301', 'cutoff_date': '2026-12-01',
            'products': [{'hts': 'P1', 'label': '产品1', 'proposed_additional_rate_pct': 25}],
            'facts': [{'label': '公告', 'public_date': '2026-12-01', 'text': '拟加征25%关税。'}],
            'actors': [
                {'label': '本土保护协会', 'camp': 'interest_group', 'stance': 'support_protection', 'background': '支持加税。'},
                {'label': '拍板端', 'camp': 'gov_decision', 'sub_role': 'final_authority', 'stance': 'neutral_review', 'background': ''},
            ],
        }, custom_cases_dir=cases_dir)
        self.assertNotIn('request_exemption', [s['skill_code'] for s in protection_only['workflow_plan']])

    def test_redline_7_respects_negated_phrases_and_blocks_real_contradictions(self):
        from sanctions_demo.guardrails import check_redline_7_rationale_conclusion_consistency
        # 合法否定表述：不应误拦
        ok_retain = {
            'product_decisions': [{
                'hts': '8458.11.00', 'outcome': 'retain',
                'rationale': '该产品涉核心高端装备且存在替代来源，因此不应予删除，也不宜建议从清单剔除。',
            }]
        }
        self.assertTrue(check_redline_7_rationale_conclusion_consistency('final_decision', ok_retain)['checked'])

        ok_delete = {
            'product_decisions': [{
                'hts': '8528.72.64', 'outcome': 'delete',
                'rationale': '该消费品对下游零售冲击大，综合评估不应予保留，无需继续保留关税。',
            }]
        }
        self.assertTrue(check_redline_7_rationale_conclusion_consistency('final_decision', ok_delete)['checked'])

        # 真正自相矛盾与双重否定：仍须拦截
        bad_retain = {
            'product_decisions': [{
                'hts': '8458.11.00', 'outcome': 'retain',
                'rationale': '该产品对国内消费者伤害较大，综合评估应予删除。',
            }]
        }
        with self.assertRaises(GuardrailViolation):
            check_redline_7_rationale_conclusion_consistency('final_decision', bad_retain)

        bad_double_neg = {
            'product_decisions': [{
                'hts': '8528.72.64', 'outcome': 'delete',
                'rationale': '基于战略考量不得不应予保留该税目。',
            }]
        }
        with self.assertRaises(GuardrailViolation):
            check_redline_7_rationale_conclusion_consistency('final_decision', bad_double_neg)

    def test_301_strict_cutoff_case_pack_and_leak_blockers(self):
        from datetime import date
        from sanctions_demo.cabinet import FORBIDDEN_MODEL_FIELDS, find_post_cutoff_dates
        from sanctions_demo.guardrails import check_redline_4_no_future_spoilers

        cases = list_v2_cases()
        ids = [c['case_id'] for c in cases]
        self.assertIn('section301_2018_strict_cutoff', ids)
        self.assertEqual(ids[:2], ['section301_2018_v2', 'section301_2018_strict_cutoff'])

        strict_case = load_v2_case('section301_2018_strict_cutoff')
        self.assertEqual(strict_case['simulation_mode'], 'strict_cutoff_eval')
        self.assertEqual(strict_case['initial_cutoff'], '2018-04-06T23:59:59-04:00')
        self.assertEqual(strict_case['history_file'], 'evaluation/301_2018_strict_cutoff_historical_results.json')
        self.assertEqual(
            [p['hts'] for p in strict_case['products']],
            ['8528.72.64', '3004.31.00', '9018.12.00', '9032.10.00', '8458.11.00'],
        )
        for item in strict_case['facts'] + strict_case['settings']:
            self.assertEqual(item['category'], 'official_fact')
            self.assertLessEqual(date.fromisoformat(item['public_date']), date(2018, 4, 6))
        # 严格截点 301 不含孤立角色：所有定义角色均参与流程
        self.assertEqual(
            {a['id'] for a in strict_case['actors']},
            {s['actor_id'] for s in strict_case['workflow_plan']},
        )

        # 严格截点下：文本内（含 title 与 actor.label）夹带晚于截点的日期或剧透词必须被拦截
        for bad_text in (
            '参考2018-06-15最终清单公告。',
            '参考2018/05/15公开听证记录。',
            '2018年7月6日起开始加征关税。',
            'See hearing on May 15, 2018 for details.',
            '据称首批生效清单规模为340亿美元。',
        ):
            mutated = deepcopy(strict_case)
            mutated['facts'][0]['text'] += ' ' + bad_text
            with self.assertRaises(CabinetError, msg=f'未拦截泄漏文本：{bad_text}'):
                validate_case_mode_and_dates(mutated)
        bad_title = deepcopy(strict_case)
        bad_title['title'] = '2018-06-15最终清单推演'
        with self.assertRaises(CabinetError):
            validate_case_mode_and_dates(bad_title)
        bad_actor = deepcopy(strict_case)
        bad_actor['actors'][0]['label'] = 'TCL（6月15日剔除）'
        with self.assertRaises(CabinetError):
            validate_case_mode_and_dates(bad_actor)

        # 抽屉视图二次防线：拦截晚于截点的抽屉条目，并递归剔除嵌套敏感字段
        drawers = empty_drawers(strict_case)
        drawers['01_official_facts'].append({
            'id': 'F_LEAK', 'drawer': '01_official_facts', 'info_type': '官方事实',
            'category': 'official_fact', 'label': '未来泄漏', 'text': '未来内容',
            'public_date': '2018-06-15', 'speaker': 'official_source', 'step': 0,
        })
        tcl = next(a for a in strict_case['actors'] if a['id'] == 'tcl')
        with self.assertRaises(CabinetError):
            build_actor_drawer_view(strict_case, drawers, tcl, [])

        clean_drawers = empty_drawers(strict_case)
        clean_drawers['02_public_record'].append({
            'id': 'R_NEST', 'drawer': '02_public_record', 'info_type': '公开主张',
            'speaker': 'best_buy', 'speaker_camp': 'interest_group', 'step': 4,
            'stage': '02_evaluate', 'skill_code': 'submit_comment', 'visibility': 'public',
            'summary': '测试嵌套字段清理',
            'payload': {'note': '合法内容', 'official_url': 'https://example.com', 'source_locator': 'S04 p.120'},
        })
        view = build_actor_drawer_view(strict_case, clean_drawers, tcl, [])
        serialized_view = json.dumps(view, ensure_ascii=False)
        for fld in FORBIDDEN_MODEL_FIELDS:
            self.assertNotIn(f'"{fld}"', serialized_view)
        self.assertEqual(view['own_settings'][0]['public_date'], '2018-04-06')
        self.assertIn('公开背景事实', view['own_settings'][0]['info_type'])

        # 红线 4 扩展日期格式与 strict_cutoff 301 剧透词全拦截
        for leaked in (
            '2018/06/15公布最终清单',
            'On June 15, 2018 USTR issued list 1',
            '最终保留进入首批清单',
            '2018年5月15日听证证词显示',
        ):
            with self.assertRaises(GuardrailViolation, msg=f'红线4未拦截：{leaked}'):
                check_redline_4_no_future_spoilers(strict_case, leaked)
        self.assertEqual(find_post_cutoff_dates('2018-04-06与2018年4月4日均合规', date(2018, 4, 6)), [])

    def test_301_strict_cutoff_full_19_step_zero_leak_and_paired_unlock(self):
        from datetime import date
        from sanctions_demo.cabinet import FORBIDDEN_MODEL_FIELDS, find_post_cutoff_dates

        strict_case = load_v2_case('section301_2018_strict_cutoff')
        total_steps = len(strict_case['workflow_plan'])
        self.assertEqual(total_steps, 19)
        self.assertEqual(strict_case['branch_after_index'], 9)

        client = ScriptedV2Client()
        session = GenericSimulationSession.create(
            case_id='section301_2018_strict_cutoff',
            condition='baseline',
            config=self.config,
            runs_root=self.runs_root,
            client=client,
        )
        self.addCleanup(session.close)
        for _ in range(total_steps):
            session.advance()
        self.assertEqual(session.state['runtime_status'], 'completed')
        self.assertEqual(session.state['next_index'], total_steps)
        self.assertEqual(
            set(session.state['products'].keys()),
            {'8528.72.64', '3004.31.00', '9018.12.00', '9032.10.00', '8458.11.00'},
        )

        # 全量审计 19 步发给模型的 request.json：零教学设定、零剧透词、零截点后日期、零禁用元字段、零留出历史
        step_dirs = sorted(p for p in (session.run_dir / 'steps').iterdir() if p.is_dir())
        self.assertEqual(len(step_dirs), total_steps)
        cutoff = date(2018, 4, 6)
        for sdir in step_dirs:
            req = json.loads((sdir / 'request.json').read_text(encoding='utf-8'))
            sys_prompt = req['messages'][0]['content']
            user_prompt = req['messages'][1]['content']
            self.assertIn('严格历史截点模式（strict_cutoff_eval）', sys_prompt)
            self.assertNotIn('teaching_setting', user_prompt)
            self.assertNotIn('06_held_out_history', user_prompt)
            for fld in FORBIDDEN_MODEL_FIELDS:
                self.assertNotIn(f'"{fld}"', user_prompt)
            for phrase in strict_case['forbidden_spoilers']:
                self.assertNotIn(phrase, user_prompt, f'{sdir.name} 提示词泄漏剧透词：{phrase}')
            self.assertEqual(find_post_cutoff_dates(user_prompt, cutoff), [], f'{sdir.name} 含截点后日期')

        # 同源分叉并验证双场锁定后才解锁抽屉 6 历史对照（含全部 5 项税目）
        child = fork_paired_run(
            parent_run_dir=session.run_dir,
            new_condition='foreign_retaliation',
            config=self.config,
            runs_root=self.runs_root,
            client=client,
        )
        self.addCleanup(child.close)
        for _ in range(total_steps - strict_case['branch_after_index']):
            child.advance()
        with self.assertRaises(CabinetError):
            compare_paired_runs(session.run_dir, child.run_dir)
        session.lock()
        child.lock()
        compared = compare_paired_runs(session.run_dir, child.run_dir)
        self.assertIsNotNone(compared['held_out_history'])
        self.assertEqual(
            set(compared['held_out_history']['products'].keys()),
            {'8528.72.64', '3004.31.00', '9018.12.00', '9032.10.00', '8458.11.00'},
        )
        # 验证新增争议税目 9032.10.00 在基线与反制情景下产生了反事实分流
        thermo = next(p for p in compared['product_comparison'] if p['hts'] == '9032.10.00')
        self.assertNotEqual(thermo['run_a']['final_decision'], thermo['run_b']['final_decision'])

    def test_huawei_2019_strict_cutoff_full_14_step_confidential_and_fork_flow(self):
        from datetime import date
        from sanctions_demo.cabinet import FORBIDDEN_MODEL_FIELDS, find_post_cutoff_dates

        cases = list_v2_cases()
        ids = [c['case_id'] for c in cases]
        self.assertEqual(ids[:3], [
            'section301_2018_v2',
            'section301_2018_strict_cutoff',
            'entity_list_huawei_2019_strict_cutoff',
        ])

        huawei = load_v2_case('entity_list_huawei_2019_strict_cutoff')
        self.assertEqual(huawei['tool_id'], 'entity_list')
        self.assertEqual(huawei['simulation_mode'], 'strict_cutoff_eval')
        self.assertEqual(huawei['initial_cutoff'], '2019-05-15T23:59:59-04:00')
        self.assertEqual(len(huawei['actors']), 9)
        self.assertEqual(len(huawei['products']), 4)
        self.assertEqual(len(huawei['facts']), 12)
        self.assertEqual(len(huawei['settings']), 7)
        self.assertEqual(len(huawei['workflow_plan']), 14)
        self.assertEqual(huawei['branch_after_index'], 1)
        for item in huawei['facts'] + huawei['settings']:
            self.assertEqual(item['category'], 'official_fact')
            self.assertLessEqual(date.fromisoformat(item['public_date']), date(2019, 5, 15))

        client = ScriptedV2Client()
        session = GenericSimulationSession.create(
            case_id='entity_list_huawei_2019_strict_cutoff',
            condition='baseline',
            config=self.config,
            runs_root=self.runs_root,
            client=client,
        )
        self.addCleanup(session.close)

        # 第 1–2 步为 BIS 保密立项与 ERC 内部保密审查：外部角色严禁偷看抽屉 5
        session.advance()
        session.advance()
        for ext_id in ('us_semi_industry', 'us_rural_carriers', 'congress_national_security', 'china_gov'):
            actor = next(a for a in huawei['actors'] if a['id'] == ext_id)
            view = build_actor_drawer_view(huawei, session.state['drawers'], actor, [])
            self.assertEqual(view['drawers']['05_gov_internal'], [], f'{ext_id} 不应提前看到保密立项或ERC内部建议')

        # 第 3 步 BIS 正式发布最终决定后，外部角色可见公开决定
        session.advance()
        rural = next(a for a in huawei['actors'] if a['id'] == 'us_rural_carriers')
        rural_view = build_actor_drawer_view(huawei, session.state['drawers'], rural, [])
        self.assertEqual(len(rural_view['drawers']['05_gov_internal']), 1)

        # 走完剩余 11 步（涵盖中方公开反驳、3方豁免/许可申请、3方定向游说、中方落地回应、两院联名信与BIS后续调整）
        for _ in range(11):
            session.advance()
        self.assertEqual(session.state['runtime_status'], 'completed')
        self.assertEqual(session.state['next_index'], 14)

        # 全量审计 14 步 request.json：零教学设定、零剧透词、零截点后日期、零禁用元字段、零抽屉6泄漏
        step_dirs = sorted(p for p in (session.run_dir / 'steps').iterdir() if p.is_dir())
        self.assertEqual(len(step_dirs), 14)
        cutoff = date(2019, 5, 15)
        for sdir in step_dirs:
            req = json.loads((sdir / 'request.json').read_text(encoding='utf-8'))
            sys_prompt = req['messages'][0]['content']
            user_prompt = req['messages'][1]['content']
            self.assertIn('严格历史截点模式（strict_cutoff_eval）', sys_prompt)
            self.assertNotIn('teaching_setting', user_prompt)
            self.assertNotIn('06_held_out_history', user_prompt)
            for fld in FORBIDDEN_MODEL_FIELDS:
                self.assertNotIn(f'"{fld}"', user_prompt)
            for phrase in huawei['forbidden_spoilers']:
                self.assertNotIn(phrase, user_prompt, f'{sdir.name} 泄漏剧透词：{phrase}')
            self.assertEqual(find_post_cutoff_dates(user_prompt, cutoff), [], f'{sdir.name} 含截点后日期')

        # 验证目标国政府全程看不到抽屉 3 美方私下游说
        china = next(a for a in huawei['actors'] if a['id'] == 'china_gov')
        china_view = build_actor_drawer_view(huawei, session.state['drawers'], china, [])
        self.assertEqual(china_view['drawers']['03_lobby_and_pressure'], [])

        # 从第 1 步保密立项后派生同源反事实对照（外方反制）并双场锁定比对
        child = fork_paired_run(
            parent_run_dir=session.run_dir,
            new_condition='foreign_retaliation',
            config=self.config,
            runs_root=self.runs_root,
            client=client,
        )
        self.addCleanup(child.close)
        for _ in range(13):
            child.advance()
        self.assertEqual(child.state['runtime_status'], 'completed')
        session.lock()
        child.lock()
        compared = compare_paired_runs(session.run_dir, child.run_dir)
        self.assertTrue(compared['scenarios_differ'])
        self.assertEqual(compared['branch_step_index'], 1)
        self.assertEqual(len(compared['product_comparison']), 4)
        self.assertIsNotNone(compared['held_out_history'])
        self.assertEqual(
            set(compared['held_out_history']['products'].keys()),
            {'SEMICONDUCTOR_EDA', 'CORE_5G_CHIPS', 'CONSUMER_OS_SOFTWARE', 'RURAL_NETWORK_MAINT'},
        )

        # 验证 post_adjustment 在 domestic_cost_focus 情景下也收到审查权重指令
        cost_child = fork_paired_run(
            parent_run_dir=session.run_dir,
            new_condition='domestic_cost_focus',
            config=self.config,
            runs_root=self.runs_root,
            client=client,
        )
        self.addCleanup(cost_child.close)
        for _ in range(13):
            cost_child.advance()
        last_step_dir = sorted(p for p in (cost_child.run_dir / 'steps').iterdir() if p.is_dir())[-1]
        last_req = json.loads((last_step_dir / 'request.json').read_text(encoding='utf-8'))
        self.assertIn('分级临时许可与非敏感商用豁免', last_req['messages'][0]['content'])

    def test_anonymized_cases_isomorphic_zero_real_entity_leak_and_guardrails(self):
        from datetime import date
        from sanctions_demo.cabinet import FORBIDDEN_MODEL_FIELDS, find_post_cutoff_dates
        from sanctions_demo.guardrails import check_redline_1_subject_mismatch, check_redline_4_no_future_spoilers

        import re
        real_leak_tokens = (
            '美国', '中国', '美方', '中方', 'USTR', '301', '中国制造2025',
            'TCL', 'Best Buy', 'Mindray', '迈瑞', '华为', 'Huawei', '海思',
            'BIS', 'ERC', 'EAR', 'NDAA', 'IEEPA', 'WTO', 'FDA', 'FCC',
            '2018-04-06', '2018-06-15', '2019-05-15', '2019-05-16',
        )
        leak_patterns = [
            (tok, re.compile(rf'(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])') if tok.isascii() else None)
            for tok in real_leak_tokens
        ]

        # 验证与实名严格截点版的同构性（角色数、标的数、步数、分叉点完全一一对应）
        pairs = [
            ('section301_2018_strict_cutoff', 'tariff_anonymized_eval', date(2023, 10, 12)),
            ('entity_list_huawei_2019_strict_cutoff', 'entity_list_anonymized_eval', date(2024, 2, 18)),
        ]
        client = ScriptedV2Client()
        for real_id, anon_id, anon_cutoff in pairs:
            real_case = load_v2_case(real_id)
            anon_case = load_v2_case(anon_id)
            self.assertTrue(anon_case.get('anonymized'))
            self.assertEqual(anon_case['simulation_mode'], 'strict_cutoff_eval')
            self.assertEqual(anon_case['tool_id'], real_case['tool_id'])
            self.assertEqual(len(anon_case['actors']), len(real_case['actors']))
            self.assertEqual(len(anon_case['products']), len(real_case['products']))
            self.assertEqual(len(anon_case['workflow_plan']), len(real_case['workflow_plan']))
            self.assertEqual(anon_case['branch_after_index'], real_case['branch_after_index'])
            self.assertEqual(
                {a['id'] for a in anon_case['actors']},
                {s['actor_id'] for s in anon_case['workflow_plan']},
            )

            # 跑完完整匿名化推演，逐条审计全部 system + user prompt，确保零现实国别/机构/企业/日期泄漏
            session = GenericSimulationSession.create(
                case_id=anon_id,
                condition='baseline',
                config=self.config,
                runs_root=self.runs_root,
                client=client,
            )
            self.addCleanup(session.close)
            total_steps = len(anon_case['workflow_plan'])
            for _ in range(total_steps):
                session.advance()
            self.assertEqual(session.state['runtime_status'], 'completed')

            step_dirs = sorted(p for p in (session.run_dir / 'steps').iterdir() if p.is_dir())
            self.assertEqual(len(step_dirs), total_steps)
            for sdir in step_dirs:
                req = json.loads((sdir / 'request.json').read_text(encoding='utf-8'))
                sys_prompt = req['messages'][0]['content']
                user_prompt = req['messages'][1]['content']
                combined = sys_prompt + '\n' + user_prompt
                self.assertIn('匿名化对照推演模式', sys_prompt)
                self.assertNotIn('teaching_setting', user_prompt)
                self.assertNotIn('06_held_out_history', user_prompt)
                for fld in FORBIDDEN_MODEL_FIELDS:
                    self.assertNotIn(f'"{fld}"', combined)
                for tok, pat in leak_patterns:
                    if pat is not None:
                        self.assertIsNone(pat.search(combined), f'{anon_id}/{sdir.name} 提示词泄漏真实词：{tok}')
                    else:
                        self.assertNotIn(tok, combined, f'{anon_id}/{sdir.name} 提示词泄漏真实词：{tok}')
                self.assertEqual(find_post_cutoff_dates(combined, anon_cutoff), [], f'{anon_id}/{sdir.name} 含截点后日期')

            # 验证同源分叉锁定后可解锁匿名对照基准历史
            child = fork_paired_run(
                parent_run_dir=session.run_dir,
                new_condition='foreign_retaliation',
                config=self.config,
                runs_root=self.runs_root,
                client=client,
            )
            self.addCleanup(child.close)
            for _ in range(total_steps - anon_case['branch_after_index']):
                child.advance()
            session.lock()
            child.lock()
            compared = compare_paired_runs(session.run_dir, child.run_dir)
            self.assertIsNotNone(compared['held_out_history'])
            self.assertEqual(set(compared['held_out_history']['products'].keys()), {p['hts'] for p in anon_case['products']})

        # 验证红线 1 拦截匿名目标国主语错位、红线 4 拦截现实国别/企业反匿名泄漏
        tariff_anon = load_v2_case('tariff_anonymized_eval')
        non_target_actor = next(a for a in tariff_anon['actors'] if a['camp'] == 'interest_group')
        with self.assertRaises(GuardrailViolation):
            check_redline_1_subject_mismatch(non_target_actor, '该关税会对东海共和国中小企业造成不成比例损害', tariff_anon)
        with self.assertRaises(GuardrailViolation):
            check_redline_4_no_future_spoilers(tariff_anon, '这类似于美国USTR的301关税调查。')

    def test_strict_cutoff_validates_custom_variable_on_start_fork_and_resume(self):
        root = Path(self.temp.name) / 'strict_custom_var'
        runs_root = root / 'runs'
        client = ScriptedV2Client()
        service = WebService(
            client=client,
            output_root=root / 'records',
            archives_root=root / 'archives',
            runs_root=runs_root,
            custom_cases_dir=root / 'custom_cases',
            model='mock',
        )
        self.addCleanup(lambda: service.executor.shutdown(wait=True))
        http = TestClient(create_app(service=service))
        headers = {'X-Demo-Action': 'local'}

        cases_to_test = [
            (
                'section301_2018_strict_cutoff',
                ['2018-07-06 已正式生效', '首批生效清单维持340亿美元', '2018年8月23日升级'],
                '假设审查委员会在听证后更加重视下游零售商短期成本压力',
                '2018-07-06 已正式生效',
            ),
            (
                'section301_2018_en_demo',
                [
                    'Tariffs officially took effect on July 6, 2018',
                    'Tariffs take effect 23 August 2018',
                    'Assume negotiators reach a phase one deal',
                    'Flat-panel TVs are removed from list 1',
                ],
                'Assume the review committee prioritizes near-term U.S. retail price sensitivity',
                'Tariffs officially took effect on July 6, 2018',
            ),
        ]

        for case_id, bad_notes, good_note, legacy_bad_note in cases_to_test:
            with self.subTest(case_id=case_id):
                before_dirs = set(p.name for p in runs_root.iterdir()) if runs_root.is_dir() else set()
                # 1. Start endpoint blocks post-cutoff dates and spoilers without leaving run directories
                for note in bad_notes:
                    res = http.post(
                        '/api/v2/runs',
                        json={'case_id': case_id, 'condition': 'baseline', 'custom_variable_note': note},
                        headers=headers,
                    )
                    self.assertEqual(res.status_code, 400, f'{case_id} start should reject: {note}')
                    self.assertIn('严格历史截点拦截', res.json()['detail'])
                after_bad_start = set(p.name for p in runs_root.iterdir()) if runs_root.is_dir() else set()
                self.assertEqual(before_dirs, after_bad_start)

                # 2. Start endpoint allows clean pre-cutoff custom variable
                ok_start = http.post(
                    '/api/v2/runs',
                    json={'case_id': case_id, 'condition': 'baseline', 'custom_variable_note': good_note},
                    headers=headers,
                )
                self.assertEqual(ok_start.status_code, 200)

                # 3. Advance baseline parent to branch point and test fork validation
                parent = http.post(
                    '/api/v2/runs',
                    json={'case_id': case_id, 'condition': 'baseline'},
                    headers=headers,
                ).json()
                parent_id = parent['manifest']['run_id']
                branch_idx = parent['case']['branch_after_index']
                for _ in range(branch_idx):
                    adv = http.post(f'/api/v2/runs/{parent_id}/advance', json={'retry': False}, headers=headers)
                    self.assertEqual(adv.status_code, 200)

                dirs_before_bad_fork = set(p.name for p in runs_root.iterdir())
                for note in bad_notes:
                    bad_fork = http.post(
                        f'/api/v2/runs/{parent_id}/fork',
                        json={'condition': 'baseline', 'custom_variable_note': note},
                        headers=headers,
                    )
                    self.assertEqual(bad_fork.status_code, 400, f'{case_id} fork should reject: {note}')
                    self.assertIn('严格历史截点拦截', bad_fork.json()['detail'])
                self.assertEqual(dirs_before_bad_fork, set(p.name for p in runs_root.iterdir()))

                # Valid custom variable fork succeeds and appears in post-branch prompt
                good_fork = http.post(
                    f'/api/v2/runs/{parent_id}/fork',
                    json={'condition': 'baseline', 'custom_variable_note': good_note},
                    headers=headers,
                )
                self.assertEqual(good_fork.status_code, 200)
                child_id = good_fork.json()['manifest']['run_id']
                step_req, *_ = build_v2_step_request(
                    good_fork.json()['case'], good_fork.json()['state'], branch_idx,
                )
                self.assertIn(good_note, step_req['messages'][0]['content'])

                # 4. Simulated legacy run containing a post-cutoff custom_variable_note is blocked before LLM call
                sess = service.v2_sessions.pop(child_id)
                sess.close()
                child_dir = runs_root / child_id
                tainted_state = json.loads((child_dir / 'state_latest.json').read_text(encoding='utf-8'))
                tainted_state['custom_variable_note'] = legacy_bad_note
                (child_dir / 'state_latest.json').write_text(
                    json.dumps(tainted_state, ensure_ascii=False, indent=2), encoding='utf-8',
                )
                (child_dir / 'checkpoint.sqlite').unlink()

                # Read-only snapshot/resume remains viewable, while build_v2_step_request & advance are blocked
                snap_res = http.get(f'/api/v2/runs/{child_id}')
                self.assertEqual(snap_res.status_code, 200)
                with self.assertRaises(CabinetError):
                    build_v2_step_request(snap_res.json()['case'], snap_res.json()['state'], branch_idx)

                calls_before = len(client.calls)
                adv_tainted = http.post(f'/api/v2/runs/{child_id}/advance', json={'retry': False}, headers=headers)
                self.assertEqual(adv_tainted.status_code, 400)
                self.assertIn('严格历史截点拦截', adv_tainted.json()['detail'])
                self.assertEqual(len(client.calls), calls_before)

        # 5. Anonymized strict-cutoff case also rejects real-world country/agency leak in custom variable
        anon_bad = http.post(
            '/api/v2/runs',
            json={'case_id': 'tariff_anonymized_eval', 'condition': 'baseline', 'custom_variable_note': '假设美国USTR施压维持税率'},
            headers=headers,
        )
        self.assertEqual(anon_bad.status_code, 400)
        self.assertIn('严格历史截点拦截', anon_bad.json()['detail'])

        # 6. Teaching simulation mode still permits arbitrary counterfactual text
        teach_ok = http.post(
            '/api/v2/runs',
            json={'case_id': 'section301_2018_v2', 'condition': 'baseline', 'custom_variable_note': '2018-07-06 教学假设情景'},
            headers=headers,
        )
        self.assertEqual(teach_ok.status_code, 200)
