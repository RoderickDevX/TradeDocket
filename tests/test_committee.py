from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from sanctions_demo.case_data import load_case
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.committee import (load_trial_samples, committee_example,
                                      build_committee_request, validate_committee_output)


class CommitteeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case=load_case()
        cls.samples,cls.provenance=load_trial_samples(cls.case)

    def setUp(self):self.output=committee_example(self.case)

    def validate(self, value):
        return validate_committee_output(json.dumps(value,ensure_ascii=False),self.case,self.samples)

    def test_accepts_three_product_preliminary_review_and_four_targets(self):
        self.assertEqual(self.validate(self.output),self.output)
        self.assertEqual({s['actor_id'] for s in self.samples},{'tcl','best_buy','mindray','solarworld'})
        self.assertEqual(len(self.provenance),4)
        solar=next(s for s in self.samples if s['actor_id']=='solarworld')
        self.assertIsNone(solar['request']['out_of_scope_requests'][0]['hts'])

    def test_rejects_government_decision_or_recommendation_field(self):
        for key in ('decisions','recommendations','effective_date'):
            bad=deepcopy(self.output);bad[key]='delete'
            with self.assertRaises(AgentOutputError):self.validate(bad)
        bad=deepcopy(self.output);bad['product_reviews'][0]['status']='delete'
        with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_missing_enterprise_or_nonenterprise_target(self):
        bad=deepcopy(self.output);bad['questions'][3]['target_actor']='tcl'
        with self.assertRaises(AgentOutputError):self.validate(bad)
        bad=deepcopy(self.output);bad['questions'][0]['target_actor']='ustr'
        with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_future_or_fabricated_response_reference(self):
        for ref in ('20180620_result','tcl_response_1','O_mindray_I999'):
            bad=deepcopy(self.output);bad['questions'][0]['evidence_ids']=[ref]
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_new_or_duplicate_tax_codes(self):
        for code in ('8541.40.60','9018.12.00'):
            bad=deepcopy(self.output);bad['product_reviews'][0]['hts']=code
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_solar_request_stays_pending_without_code(self):
        for key,value in [('hts','8541.40.60'),('status','approved')]:
            bad=deepcopy(self.output);bad['solar_addition_review'][key]=value
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_build_and_validation_do_not_read_additional_files_or_mutate_inputs(self):
        original_case=deepcopy(self.case);original_samples=deepcopy(self.samples)
        with patch('pathlib.Path.open',side_effect=AssertionError('不得读取历史或其他文件')):
            request=build_committee_request(self.case,self.samples)
            self.validate(self.output)
        self.assertEqual(self.case,original_case);self.assertEqual(self.samples,original_samples)
        payload=json.loads(request['messages'][1]['content'])
        self.assertEqual(payload['actor_packet']['public_actions'],[])
        self.assertEqual(payload['actor_packet']['own_memory'],[])
        text=json.dumps(payload,ensure_ascii=False)
        for token in ('local_path','response_id','sample_provenance','2018-06-20'):
            self.assertNotIn(token,text)

    def test_conditions_change_only_review_instruction(self):
        baseline=build_committee_request(self.case,self.samples)
        cost=build_committee_request(self.case,self.samples,'domestic_cost_review')
        a=json.loads(baseline['messages'][1]['content']);b=json.loads(cost['messages'][1]['content'])
        self.assertNotEqual(a['actor_packet'].pop('committee_review_instruction'),b['actor_packet'].pop('committee_review_instruction'))
        self.assertEqual(a,b)


if __name__=='__main__':unittest.main()
