from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.case_data import load_case
from sanctions_demo.config import ModelConfig
from sanctions_demo.model import ModelError
from sanctions_demo.workflow import WorkflowSession, apply_action, build_live_request


class FakeClient:
    """程序边界检查专用，不作为真实运行成果。"""
    def __init__(self): self.requests = []; self.fail_next = False; self.illegal_next = False
    def available_models(self): return ['fake']
    def generate(self, request):
        self.requests.append(deepcopy(request))
        if self.fail_next:
            self.fail_next = False; raise ModelError('测试用连接失败')
        body = json.loads(request['messages'][1]['content'])
        value = body['output_schema_example']; actor = value['actor_id']; action = value['action']
        materials = {m['id']: m for m in body['actor_packet']['materials']}
        if action in ('submit_opinion', 'submit_addition_request'):
            claim = value['selected_enterprise_claims'][0]
            claim['quote'] = materials[claim['evidence_id']]['text']
            value['inferences'][0]['claim'] = '替代来源可能影响成本，仍有待验证'
        elif action == 'respond_to_committee':
            for answer in value['answers']:
                quote = answer['known_materials'][0]; quote['quote'] = materials[quote['evidence_id']]['text']
        elif action == 'recommend_after_responses':
            for item in value['product_recommendations']: item['recommendation'] = 'needs_more_info'
        elif action == 'assess_after_recommendation':
            for i, item in enumerate(value['product_decisions']):
                item['outcome'] = ['retain', 'delete', 'needs_more_info'][i]
                item['relationship_to_committee'] = 'adopts' if i == 2 else 'departs'
            value['all_products_resolved'] = False
        if self.illegal_next:
            self.illegal_next = False; value['effective_date'] = '2018-07-06'
        return {'id': 'test-'+str(len(self.requests)), 'model': 'fake',
                'choices': [{'message': {'content': json.dumps(value, ensure_ascii=False)}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        self.client = FakeClient(); self.case = load_case()
        self.session = WorkflowSession(ModelConfig('private-test-key', 'fake', 'https://api.deepseek.com', '测试配置'),
            client=self.client, case=self.case, output_root=Path(self.directory.name))

    def complete(self):
        while self.session.state['next_index'] < 11: self.session.advance()

    def test_pause_resume_and_order_with_no_extra_calls(self):
        self.assertEqual(self.session.state['model_calls'], 0)
        self.session.advance(); self.assertEqual(self.session.state['next_index'], 1)
        before = self.session.state; self.session.pause()
        self.assertEqual(self.session.state, before)
        self.complete()
        self.assertEqual(len(self.client.requests), 11)
        self.assertEqual(self.session.state['model_calls'], 11)
        self.assertEqual([a['task'] for a in self.session.state['action_log']],
                         ['opinion']*4+['questions']+['response']*4+['recommendation', 'decision'])
        with self.assertRaises(AgentOutputError): self.session.advance()

    def test_current_run_transfer_and_enterprise_privacy(self):
        self.complete()
        inputs = [json.loads(r['messages'][1]['content']) for r in self.client.requests]
        for first in inputs[:4]:
            settings = [m for m in first['actor_packet']['materials'] if m['category'] == 'teaching_setting']
            self.assertEqual(len(settings), 1)
        for response in inputs[5:9]:
            actor = response['output_schema_example']['actor_id']
            self.assertEqual(response['own_previous_trial']['actor_id'], actor)
            self.assertTrue(all(q['target_actor'] == actor for q in response['committee_questions']))
            settings = [m for m in response['actor_packet']['materials'] if m['category'] == 'teaching_setting']
            self.assertEqual(len(settings), 1)
            self.assertTrue(all(m['action_id'].startswith(self.session.run_id) for m in response['actor_packet']['own_memory']))
        self.assertEqual(len(inputs[9]['response_trial_samples']), 8)
        self.assertEqual(len(inputs[10]['committee_recommendation_context']['product_recommendations']), 3)
        self.assertEqual(inputs[10]['workflow_context']['run_id'], self.session.run_id)

    def test_only_ustr_changes_product_status_and_pending_stops(self):
        for _ in range(10): self.session.advance()
        self.assertTrue(all(p['status'] == 'proposed' and p['additional_rate_pct'] == 25 and p['ustr_decision'] is None
                            for p in self.session.state['products'].values()))
        self.assertTrue(all(p['committee_recommendation'] == 'needs_more_info' for p in self.session.state['products'].values()))
        self.session.advance(); products = list(self.session.state['products'].values())
        self.assertEqual([p['status'] for p in products], ['retained_proposal', 'removed_from_proposal', 'pending_supplement'])
        self.assertEqual([p['additional_rate_pct'] for p in products], [25, 0, 25])
        self.assertEqual(self.session.state['runtime_status'], 'awaiting_evidence')
        self.assertTrue(all(p['effective_date'] is None and not p['collecting_duty'] for p in products))
        self.assertTrue(all(r['hts'] is None and r['review_status'] == 'pending_separate_review'
                            for r in self.session.state['out_of_scope_requests']))

    def test_failed_generation_retained_and_explicit_retry_does_not_replay(self):
        self.session.advance(); self.client.fail_next = True
        self.session.advance()
        self.assertEqual(self.session.state['runtime_status'], 'failed')
        self.assertEqual(self.session.state['next_index'], 1)
        self.assertEqual(len(self.session.state['opinions']), 1)
        with self.assertRaises(AgentOutputError): self.session.advance()
        self.session.advance(retry=True)
        self.assertEqual(self.session.state['next_index'], 2)
        self.assertEqual(self.session.state['model_calls'], 3)
        self.assertEqual(len(self.session.state['opinions']), 2)

    def test_rejects_illegal_output_and_limits_retries(self):
        self.client.illegal_next = True; self.session.advance()
        self.assertEqual(self.session.state['next_index'], 0)
        self.assertEqual(self.session.state['opinions'], [])
        self.client.illegal_next = True; self.session.advance(retry=True)
        with self.assertRaises(AgentOutputError): self.session.advance(retry=True)
        self.assertEqual(len(self.client.requests), 2)
        files = list(self.session.out.glob('*/模型原始返回.md'))
        self.assertEqual(len(files), 2)

    def test_no_old_trial_or_history_reads_and_no_key_in_records(self):
        with (patch('sanctions_demo.committee.load_trial_samples', side_effect=AssertionError('不得读旧记录')),
             patch('sanctions_demo.responses.load_response_context', side_effect=AssertionError('不得读旧问题')),
             patch('sanctions_demo.decisions.load_decision_context', side_effect=AssertionError('不得读旧建议'))):
            self.complete()
        for path in self.session.out.rglob('*.json'):
            self.assertNotIn('private-test-key', path.read_text())
        for request in self.client.requests:
            self.assertNotIn('historical_results', json.dumps(request))
            self.assertNotIn('response_content_sha256', request['messages'][1]['content'])

    def test_no_out_of_order_apply_or_mutated_input(self):
        state = self.session.state; before = deepcopy(state)
        build_live_request(self.case, state); self.assertEqual(state, before)
        wrong = {'simulated': True, 'actor_id': 'ustr', 'action': 'assess_after_recommendation'}
        with self.assertRaises(AgentOutputError): apply_action(self.case, state, wrong, Path('fake'))
        self.assertEqual(state, before)
        self.session.busy = True
        with self.assertRaises(AgentOutputError): self.session.advance()


if __name__ == '__main__': unittest.main()
