from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.case_data import load_case
from sanctions_demo.ustr import load_ustr_context,ustr_example,build_ustr_request,validate_ustr_output


class USTRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case=load_case();cls.samples,cls.context,cls.provenance=load_ustr_context(cls.case)

    def setUp(self):self.output=ustr_example(self.case)

    def validate(self,value):
        return validate_ustr_output(json.dumps(value,ensure_ascii=False),self.case,self.samples,self.context)

    def test_accepts_scoped_supplement_request_with_no_final_advice(self):
        self.assertEqual(self.validate(self.output),self.output)
        self.assertFalse(self.context['enterprise_responses_available'])
        self.assertFalse(self.context['final_recommendations_available'])
        self.assertEqual(len(self.provenance),5)

    def test_rejects_policy_decision_extra_fields_or_changed_state(self):
        for key,value in [('action','decide_policy'),('policy_state_changed',True),('effective_date','2018-07-06'),('decisions',[])]:
            bad=deepcopy(self.output);bad[key]=value
            with self.assertRaises(AgentOutputError):self.validate(bad)
        for outcome in ['delete','retain']:
            bad=deepcopy(self.output);bad['product_assessments'][0]['outcome']=outcome
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_duplicate_or_extra_product(self):
        for code in ['9018.12.00','8541.40.60']:
            bad=deepcopy(self.output);bad['product_assessments'][0]['hts']=code
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_requires_corresponding_committee_product_reference(self):
        bad=deepcopy(self.output);bad['product_assessments'][0]['evidence_ids']=['F02']
        with self.assertRaises(AgentOutputError):self.validate(bad)
        bad=deepcopy(self.output);bad['product_assessments'][0]['evidence_ids']=['C_REVIEW_8528.72.64','tcl_response_1']
        with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_solar_request_cannot_gain_tax_code_or_approval(self):
        for key,value in [('hts','8541.40.60'),('status','approved')]:
            bad=deepcopy(self.output);bad['solar_addition_handling'][key]=value
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_next_step_is_committee_and_source_note_must_exist(self):
        bad=deepcopy(self.output);bad['next_step']['target_actor']='tcl'
        with self.assertRaises(AgentOutputError):self.validate(bad)
        bad=deepcopy(self.output);bad['source_quality_notes'][0]['evidence_id']='historical_answer'
        with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_build_and_validation_do_not_read_history_or_mutate_context(self):
        original=deepcopy(self.context)
        with patch('pathlib.Path.open',side_effect=AssertionError('不得额外读取文件')):
            request=build_ustr_request(self.case,self.samples,self.context)
            self.validate(self.output)
        self.assertEqual(self.context,original)
        text=request['messages'][1]['content']
        for token in ['local_path','response_content_sha256','2018-06-20']:
            self.assertNotIn(token,text)

    def test_current_entry_rejects_fake_completed_recommendation_context(self):
        for key in ['enterprise_responses_available','final_recommendations_available']:
            bad=deepcopy(self.context);bad[key]=True
            with self.assertRaises(AgentOutputError):build_ustr_request(self.case,self.samples,bad)


if __name__=='__main__':unittest.main()
