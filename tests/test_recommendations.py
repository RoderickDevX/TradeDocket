from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from sanctions_demo.case_data import load_case
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.recommendations import load_recommendation_context,recommendation_example,build_recommendation_request,validate_recommendation_output


class RecommendationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case=load_case();cls.samples,cls.responses,cls.provenance=load_recommendation_context(cls.case)

    def setUp(self):
        self.value=recommendation_example(self.case,self.responses)
        for item in self.value['product_recommendations']:
            item['recommendation']='needs_more_info'
            if item['reviewed_response_ids']:item['evidence_ids'].append(item['reviewed_response_ids'][0])

    def validate(self,value):
        return validate_recommendation_output(json.dumps(value,ensure_ascii=False),self.case,self.samples,self.responses)

    def test_accepts_eight_answers_and_each_allowed_recommendation(self):
        self.assertEqual(len(self.responses),8)
        self.assertEqual(len(self.provenance),9)
        for option in ['retain','delete','needs_more_info']:
            value=deepcopy(self.value);value['product_recommendations'][0]['recommendation']=option
            self.validate(value)

    def test_rejects_policy_update_decision_or_effective_date(self):
        for key,new in [('policy_state_changed',True),('decisions',[]),('effective_date','2018-07-06')]:
            value=deepcopy(self.value);value[key]=new
            with self.assertRaises(AgentOutputError):self.validate(value)

    def test_requires_related_answer_coverage_and_citation(self):
        for field,new in [('reviewed_response_ids',[]),('reviewed_response_ids',['R_mindray_CQ5']),('evidence_ids',['F02'])]:
            value=deepcopy(self.value);value['product_recommendations'][0][field]=new
            with self.assertRaises(AgentOutputError):self.validate(value)

    def test_rejects_new_tax_code_unknown_reference_or_missing_product(self):
        value=deepcopy(self.value);value['product_recommendations'][0]['hts']='8541.40.60'
        with self.assertRaises(AgentOutputError):self.validate(value)
        value=deepcopy(self.value);value['product_recommendations'][0]['evidence_ids'].append('historical_answer')
        with self.assertRaises(AgentOutputError):self.validate(value)
        value=deepcopy(self.value);value['product_recommendations'].pop()
        with self.assertRaises(AgentOutputError):self.validate(value)

    def test_solar_stays_pending_without_code_and_with_both_responses(self):
        for field,new in [('hts','8541.40.60'),('status','approved'),('reviewed_response_ids',[])]:
            value=deepcopy(self.value);value['solar_addition_review'][field]=new
            with self.assertRaises(AgentOutputError):self.validate(value)

    def test_no_automatic_new_evidence_or_extra_reads_and_no_input_mutation(self):
        original=deepcopy(self.responses)
        with patch('pathlib.Path.open',side_effect=AssertionError('不得读取额外文件')):
            request=build_recommendation_request(self.case,self.samples,self.responses)
            self.validate(self.value)
        self.assertEqual(self.responses,original)
        self.assertTrue(all(r['new_verified_evidence_added'] is False for r in self.responses))
        for token in ['response_content_sha256','local_path','2018-06-20']:
            self.assertNotIn(token,request['messages'][1]['content'])

    def test_condition_only_changes_committee_instruction(self):
        a=json.loads(build_recommendation_request(self.case,self.samples,self.responses)['messages'][1]['content'])
        b=json.loads(build_recommendation_request(self.case,self.samples,self.responses,'domestic_cost_review')['messages'][1]['content'])
        self.assertNotEqual(a['actor_packet'].pop('committee_review_instruction'),b['actor_packet'].pop('committee_review_instruction'))
        self.assertEqual(a,b)


if __name__=='__main__':unittest.main()
