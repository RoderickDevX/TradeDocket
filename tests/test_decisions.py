from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.case_data import load_case
from sanctions_demo.decisions import (load_decision_context, decision_example, build_decision_request,
                                     validate_decision_output, RECOMMENDATION_TRIAL, ROOT)


class DecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = load_case()
        cls.samples, cls.responses, cls.context, cls.provenance = load_decision_context(cls.case)

    def setUp(self):
        self.value = decision_example(self.case, self.responses, self.context)
        self.value['all_products_resolved'] = False
        for item in self.value['product_decisions']:
            item['outcome'] = 'needs_more_info'
            item['relationship_to_committee'] = 'adopts'

    def validate(self, value):
        return validate_decision_output(json.dumps(value, ensure_ascii=False), self.case,
                                        self.samples, self.responses, self.context)

    def test_accepts_all_options_and_consistent_independent_departure(self):
        self.assertEqual(len(self.provenance), 10)
        for outcome in ('retain', 'delete', 'needs_more_info'):
            value = deepcopy(self.value)
            for item in value['product_decisions']:
                item.update(outcome=outcome, relationship_to_committee='adopts' if outcome == 'needs_more_info' else 'departs')
                if outcome != 'needs_more_info': item['remaining_gaps'] = []
            value['all_products_resolved'] = outcome != 'needs_more_info'
            self.validate(value)

    def test_rejects_rewritten_advice_false_agreement_and_false_completion(self):
        for field, new in [('committee_recommendation', 'delete'), ('relationship_to_committee', 'departs'), ('outcome', 'approve')]:
            bad = deepcopy(self.value); bad['product_decisions'][0][field] = new
            with self.assertRaises(AgentOutputError): self.validate(bad)
        bad = deepcopy(self.value); bad['all_products_resolved'] = True
        with self.assertRaises(AgentOutputError): self.validate(bad)

    def test_requires_corresponding_recommendation_and_enterprise_response(self):
        for cites in [['F02', 'R_tcl_CQ1'], ['C_REC_8528.72.64'], ['C_REC_8528.72.64', 'R_mindray_CQ5'], ['C_REC_8528.72.64', 'historical_answer']]:
            bad = deepcopy(self.value); bad['product_decisions'][0]['evidence_ids'] = cites
            with self.assertRaises(AgentOutputError): self.validate(bad)
        bad = deepcopy(self.value); bad['product_decisions'][0]['reviewed_response_ids'].pop()
        with self.assertRaises(AgentOutputError): self.validate(bad)

    def test_rejects_extra_product_implementation_and_changed_state(self):
        for field, new in [('policy_state_changed', True), ('effective_date', '2018-07-06'), ('collecting_duty', True)]:
            bad = deepcopy(self.value); bad[field] = new
            with self.assertRaises(AgentOutputError): self.validate(bad)
        for code in ['8541.40.60', '9018.12.00']:
            bad = deepcopy(self.value); bad['product_decisions'][0]['hts'] = code
            with self.assertRaises(AgentOutputError): self.validate(bad)

    def test_unresolved_requires_gap_and_solar_stays_pending(self):
        bad = deepcopy(self.value); bad['product_decisions'][0]['remaining_gaps'] = []
        with self.assertRaises(AgentOutputError): self.validate(bad)
        for field, new in [('hts', '8541.40.60'), ('status', 'approved'), ('evidence_ids', ['C_REC_SOLAR'])]:
            bad = deepcopy(self.value); bad['solar_addition_handling'][field] = new
            with self.assertRaises(AgentOutputError): self.validate(bad)

    def test_input_isolated_from_history_paths_and_does_not_mutate(self):
        original = deepcopy((self.samples, self.responses, self.context))
        with patch('pathlib.Path.open', side_effect=AssertionError('不得额外读取')):
            request = build_decision_request(self.case, self.samples, self.responses, self.context)
            self.validate(self.value)
        self.assertEqual((self.samples, self.responses, self.context), original)
        for token in ['response_content_sha256', 'local_path', '2018-06-20']:
            self.assertNotIn(token, request['messages'][1]['content'])
        bad = deepcopy(self.context); bad['enterprise_responses_available'] = False
        with self.assertRaises(AgentOutputError): build_decision_request(self.case, self.samples, self.responses, bad)

    def test_loader_rejects_altered_advice_and_source_hash(self):
        folder = ROOT/'records'/RECOMMENDATION_TRIAL
        with tempfile.TemporaryDirectory() as temporary:
            testroot = Path(temporary)
            target = testroot/'records'/RECOMMENDATION_TRIAL; target.mkdir(parents=True)
            for name in ('record.json', 'recommendation.json', 'input_provenance.json'):
                (target/name).write_bytes((folder/name).read_bytes())
            with patch('sanctions_demo.decisions.ROOT', testroot):
                bad = json.loads((target/'recommendation.json').read_text())
                bad['product_recommendations'][0]['rationale'] = '人工改写'
                (target/'recommendation.json').write_text(json.dumps(bad))
                with self.assertRaises(AgentOutputError): load_decision_context(self.case)
                (target/'recommendation.json').write_bytes((folder/'recommendation.json').read_bytes())
                bad = json.loads((target/'input_provenance.json').read_text())
                bad['tcl_response']['response_content_sha256'] = 'modified'
                (target/'input_provenance.json').write_text(json.dumps(bad))
                with self.assertRaises(AgentOutputError): load_decision_context(self.case)


if __name__ == '__main__': unittest.main()
