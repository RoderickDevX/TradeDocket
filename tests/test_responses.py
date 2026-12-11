from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from sanctions_demo.case_data import load_case
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.responses import load_response_context,response_example,build_response_request,validate_response_output


class ResponseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case=load_case()
        cls.contexts={a:load_response_context(cls.case,a) for a in ['tcl','best_buy','mindray','solarworld']}

    def setUp(self):
        self.own,self.questions,_=self.contexts['tcl']
        self.value=response_example('tcl',self.questions)
        for answer in self.value['answers']:
            answer['known_materials']=[{'evidence_id':'TCL_SETTING','quote':'以及短期转移生产的困难'}]

    def validate(self,value):
        return validate_response_output(json.dumps(value,ensure_ascii=False),self.case,'tcl',self.own,self.questions)

    def test_accepts_answers_and_all_four_role_contexts(self):
        self.validate(self.value)
        for actor,(own,qs,sources) in self.contexts.items():
            self.assertEqual(own['actor_id'],actor)
            self.assertTrue(all(q['target_actor']==actor for q in qs))
            self.assertEqual(set(sources),{actor,'committee'})
            value=response_example(actor,qs)
            for answer in value['answers']:answer['known_materials']=[]
            validate_response_output(json.dumps(value),self.case,actor,own,qs)

    def test_rejects_omitted_duplicate_or_other_question(self):
        for kind in ['omit','duplicate','foreign']:
            bad=deepcopy(self.value)
            if kind=='omit':bad['answers'].pop()
            elif kind=='duplicate':bad['answers'][1]=deepcopy(bad['answers'][0])
            else:bad['answers'][0]['question_id']='CQ3'
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_altered_quote_and_other_company_evidence(self):
        bad=deepcopy(self.value);bad['answers'][0]['known_materials'][0]['quote']='生产转移成本确定为100万美元'
        with self.assertRaises(AgentOutputError):self.validate(bad)
        for ref in ['BESTBUY_SETTING','O_best_buy_I1','historical_result']:
            bad=deepcopy(self.value);bad['answers'][0]['evidence_ids'].append(ref)
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_falsely_verified_response_and_policy_update(self):
        bad=deepcopy(self.value);bad['answers'][0]['response_status']='verified'
        with self.assertRaises(AgentOutputError):self.validate(bad)
        for field,new in [('policy_state_changed',True),('action','change_policy'),('government_decision','delete')]:
            bad=deepcopy(self.value);bad[field]=new
            with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_rejects_missing_gap_or_missing_question_reference(self):
        bad=deepcopy(self.value);bad['answers'][0]['missing_evidence']=[]
        with self.assertRaises(AgentOutputError):self.validate(bad)
        bad=deepcopy(self.value);bad['answers'][0]['evidence_ids']=['TCL_SETTING']
        with self.assertRaises(AgentOutputError):self.validate(bad)

    def test_solar_response_cannot_add_code_or_approve_request(self):
        own,qs,_=self.contexts['solarworld']
        for field,new in [('hts','8541.40.60'),('review_status','approved')]:
            value=response_example('solarworld',qs)
            for answer in value['answers']:answer['known_materials']=[]
            value['position_after_questions']['out_of_scope_requests'][0][field]=new
            with self.assertRaises(AgentOutputError):validate_response_output(json.dumps(value),self.case,'solarworld',own,qs)

    def test_only_own_trial_and_questions_are_serialized_without_extra_reads(self):
        for actor,(own,qs,_) in self.contexts.items():
            original=deepcopy(own)
            with patch('pathlib.Path.open',side_effect=AssertionError('不得读取额外文件')):
                request=build_response_request(self.case,actor,own,qs)
            task=json.loads(request['messages'][1]['content'])
            self.assertEqual(task['own_previous_trial']['actor_id'],actor)
            self.assertTrue(all(q['target_actor']==actor for q in task['committee_questions']))
            self.assertEqual(own,original)
            for token in ['local_path','response_id','response_content_sha256','2018-06-20']:
                self.assertNotIn(token,request['messages'][1]['content'])

    def test_rejects_cross_company_context(self):
        other,qs,_=self.contexts['best_buy']
        with self.assertRaises(AgentOutputError):build_response_request(self.case,'tcl',other,qs)


if __name__=='__main__':unittest.main()
