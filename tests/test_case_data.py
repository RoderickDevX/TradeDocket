"""仅核验第二阶段资料边界与初始状态，不运行模型或听证程序。"""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from sanctions_demo.case_data import load_case, actor_packet, initial_state, CaseDataError, validate_case


class PreparationTests(unittest.TestCase):
    def setUp(self): self.case = load_case()

    def test_enterprise_initial_materials(self):
        expected = {'tcl': 'TCL_SETTING', 'best_buy': 'BESTBUY_SETTING',
                    'mindray': 'MINDRAY_SETTING', 'solarworld': 'SOLARWORLD_SETTING'}
        for actor, own in expected.items():
            materials = actor_packet(self.case, actor)['materials']
            self.assertEqual({m['id'] for m in materials if m['category'] == 'teaching_setting'}, {own})

    def test_government_sees_all_settings(self):
        for actor in ('committee', 'ustr'):
            m = actor_packet(self.case, actor)['materials']
            self.assertEqual(sum(i['category'] == 'teaching_setting' for i in m), 4)

    def test_reviewer_metadata_not_serialized(self):
        p = json.dumps(actor_packet(self.case, 'committee'), ensure_ascii=False)
        for token in ('review_ref', 'source_catalog', 'local_path', 'http', '2018-05-17', 'R_MINDRAY'):
            self.assertNotIn(token, p)

    def test_history_file_not_read_for_actor_or_state(self):
        with patch('pathlib.Path.open', side_effect=AssertionError('不得额外读取文件')):
            p = actor_packet(self.case, 'ustr')
            s = initial_state(self.case)
        self.assertFalse(s['history_opened'])
        self.assertNotIn('historical_comparison', json.dumps(p))

    def test_source_after_cutoff_rejected(self):
        bad = deepcopy(self.case)
        bad['facts'][0]['public_date'] = '2018-06-20'
        with self.assertRaises(CaseDataError): validate_case(bad)

    def test_history_category_in_runtime_facts_rejected(self):
        bad = deepcopy(self.case)
        bad['facts'][0]['category'] = 'historical_comparison'
        with self.assertRaises(CaseDataError): validate_case(bad)

    def test_unknown_answer_top_field_rejected(self):
        bad = deepcopy(self.case); bad['final_result'] = {'television': 'deleted'}
        with self.assertRaises(CaseDataError): validate_case(bad)

    def test_bad_source_assignment_rejected(self):
        bad = deepcopy(self.case); bad['actors'][0]['setting_ids'] = ['MINDRAY_SETTING']
        with self.assertRaises(CaseDataError): validate_case(bad)

    def test_initial_state_is_empty_and_proposed(self):
        s = initial_state(self.case)
        self.assertFalse(s['run_started']); self.assertEqual(s['model_calls'], 0)
        for key in ('opinions', 'questions', 'responses', 'reviews', 'decisions', 'out_of_scope_requests', 'action_log'):
            self.assertEqual(s[key], [])
        for product in s['products'].values():
            self.assertEqual(product['status'], 'proposed')
            self.assertEqual(product['additional_rate_pct'], 25)
            self.assertIsNone(product['ustr_decision']); self.assertFalse(product['collecting_duty'])

    def test_initial_states_and_memories_are_independent(self):
        a = initial_state(self.case); b = initial_state(self.case, 'domestic_cost_review')
        a['actor_memories']['tcl'].append('test')
        a['products']['8528.72.64']['status'] = 'changed'
        self.assertEqual(a['actor_memories']['best_buy'], [])
        self.assertEqual(b['actor_memories']['tcl'], [])
        self.assertEqual(b['products']['8528.72.64']['status'], 'proposed')

    def test_only_committee_instruction_differs(self):
        for actor in ('tcl', 'best_buy', 'mindray', 'solarworld', 'ustr'):
            self.assertEqual(actor_packet(self.case, actor), actor_packet(self.case, actor, 'domestic_cost_review'))
        a = actor_packet(self.case, 'committee'); b = actor_packet(self.case, 'committee', 'domestic_cost_review')
        self.assertNotEqual(a.pop('committee_review_instruction'), b.pop('committee_review_instruction'))
        self.assertEqual(a, b)

    def test_solarworld_not_assigned_unverified_tax_code(self):
        a = actor_packet(self.case, 'solarworld')['actor']
        self.assertEqual(a['product_scope'], []); self.assertFalse(a['policy_update_authority'])
        self.assertIn('未核对', a['out_of_scope_request'])

if __name__ == '__main__': unittest.main()
