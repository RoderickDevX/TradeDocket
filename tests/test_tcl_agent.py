from copy import deepcopy
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from sanctions_demo.agents import (build_tcl_request, build_enterprise_request, validate_tcl_output,
                                   validate_enterprise_output, AgentOutputError, run_enterprise)
from sanctions_demo.case_data import load_case
from sanctions_demo.config import ModelConfig


class EnterpriseAgentTests(unittest.TestCase):
    def setUp(self):
        self.case = load_case()
        self.output = {'simulated': True, 'actor_id': 'tcl', 'action': 'submit_opinion',
                       'product_requests': [{'hts': '8528.72.64', 'request': 'delete'}],
                       'selected_facts': [{'evidence_id': 'F02'}],
                       'selected_enterprise_claims': [{'evidence_id': 'TCL_SETTING', 'quote': '以及短期转移生产的困难'}],
                       'inferences': [{'claim': '成本可能影响美国业务，仍有待验证。', 'evidence_ids': ['TCL_SETTING']}],
                       'uncertainties': ['缺少独立成本数据'], 'questions_to_committee': ['拟议加税如何影响美国业务？']}

    def check_output(self, value):
        return validate_tcl_output(json.dumps(value, ensure_ascii=False), self.case)

    def test_accepts_scoped_separated_output(self):
        self.assertEqual(self.check_output(self.output), self.output)

    def test_rejects_unauthorized_action_product_and_decision(self):
        for field, value in [('action','change_policy'), ('product_requests',[{'hts':'9018.12.00','request':'delete'}]), ('ustr_decision','delete')]:
            bad=deepcopy(self.output);bad[field]=value
            with self.assertRaises(AgentOutputError):self.check_output(bad)

    def test_rejects_rewritten_or_foreign_enterprise_claim(self):
        for quote,ref in [('短期转移生产将造成10万人失业','TCL_SETTING'),('以及短期转移生产的困难','BESTBUY_SETTING')]:
            bad=deepcopy(self.output);bad['selected_enterprise_claims']=[{'quote':quote,'evidence_id':ref}]
            with self.assertRaises(AgentOutputError):self.check_output(bad)

    def test_rejects_enterprise_material_in_official_fact(self):
        bad=deepcopy(self.output);bad['selected_facts']=[{'evidence_id':'TCL_SETTING'}]
        with self.assertRaises(AgentOutputError):self.check_output(bad)

    def test_rejects_foreign_or_unknown_inference_reference(self):
        for ref in ['MINDRAY_SETTING','historical_result']:
            bad=deepcopy(self.output);bad['inferences'][0]['evidence_ids']=[ref]
            with self.assertRaises(AgentOutputError):self.check_output(bad)

    def test_rejects_unqualified_inference_and_missing_unknowns(self):
        bad=deepcopy(self.output);bad['inferences'][0]['claim']='加税必定导致失业'
        with self.assertRaises(AgentOutputError):self.check_output(bad)
        bad=deepcopy(self.output);bad['uncertainties']=[]
        with self.assertRaises(AgentOutputError):self.check_output(bad)

    def test_each_role_receives_only_own_setting_without_case_mutation(self):
        original=deepcopy(self.case)
        for actor,setting in [('tcl','TCL_SETTING'),('best_buy','BESTBUY_SETTING'),('mindray','MINDRAY_SETTING'),('solarworld','SOLARWORLD_SETTING')]:
            task=json.loads(build_enterprise_request(self.case,actor)['messages'][1]['content'])
            settings=[m['id'] for m in task['actor_packet']['materials'] if m['category']=='teaching_setting']
            self.assertEqual(settings,[setting])
            self.assertEqual(task['output_schema_example']['actor_id'],actor)
        self.assertEqual(self.case,original)
        self.assertEqual(build_tcl_request(self.case),build_enterprise_request(self.case,'tcl'))

    def test_bestbuy_output_is_scoped_and_rejects_tcl_claim(self):
        value=deepcopy(self.output);value['actor_id']='best_buy'
        value['selected_enterprise_claims']=[{'evidence_id':'BESTBUY_SETTING','quote':'消费者负担、短期替代来源'}]
        value['inferences'][0]['evidence_ids']=['BESTBUY_SETTING']
        validate_enterprise_output(json.dumps(value,ensure_ascii=False),self.case,'best_buy')
        value['selected_enterprise_claims'][0]={'evidence_id':'TCL_SETTING','quote':'以及短期转移生产的困难'}
        with self.assertRaises(AgentOutputError):validate_enterprise_output(json.dumps(value,ensure_ascii=False),self.case,'best_buy')

    def test_invalid_real_response_is_retained_without_opinion_or_policy_change(self):
        with tempfile.TemporaryDirectory() as folder, patch('sanctions_demo.agents.ROOT',Path(folder)), patch('sanctions_demo.agents.DeepSeekClient') as client:
            client.return_value.available_models.return_value=['test-model']
            client.return_value.generate.return_value={'id':'test-fixture','model':'test-model','choices':[{'message':{'content':'{"ustr_decision":"delete"}'},'finish_reason':'stop'}]}
            out,record=run_enterprise(ModelConfig('fixture-key','test-model','https://api.deepseek.com','test-fixture'),'tcl')
            self.assertEqual(record['status'],'failed');self.assertFalse(record['policy_state_changed'])
            self.assertTrue((out/'response.json').exists());self.assertFalse((out/'opinion.json').exists())
            self.assertNotIn('fixture-key',(out/'record.json').read_text())
            client.return_value.generate.assert_called_once()

    def actor_output(self, actor):
        value=deepcopy(self.output)
        value['actor_id']=actor
        if actor=='mindray':
            value['product_requests']=[{'hts':'9018.12.00','request':'delete'}]
            setting,quote='MINDRAY_SETTING','该企业强调中国制造与美国医疗业务联系、医院采购压力及技术成熟度'
        else:
            value['action']='submit_addition_request'
            value['product_requests']=[]
            value['position']='support_301_action'
            value['out_of_scope_requests']=[{'product_label':'太阳能电池和组件','hts':None,'request':'add','review_status':'pending_separate_review'}]
            setting,quote='SOLARWORLD_SETTING','本情景中的SolarWorld Americas支持301行动，并请求新增太阳能电池和组件'
        value['selected_enterprise_claims']=[{'evidence_id':setting,'quote':quote}]
        value['inferences'][0]['evidence_ids']=[setting]
        return value

    def test_mindray_accepts_only_ultrasound_request(self):
        value=self.actor_output('mindray')
        validate_enterprise_output(json.dumps(value,ensure_ascii=False),self.case,'mindray')
        value['product_requests']=[{'hts':'8528.72.64','request':'delete'}]
        with self.assertRaises(AgentOutputError):validate_enterprise_output(json.dumps(value),self.case,'mindray')

    def test_solarworld_addition_stays_outside_product_decisions(self):
        value=self.actor_output('solarworld')
        validate_enterprise_output(json.dumps(value,ensure_ascii=False),self.case,'solarworld')
        for field,new in [('hts','8541.40.60'),('review_status','approved'),('product_label','全部中国商品')]:
            bad=deepcopy(value);bad['out_of_scope_requests'][0][field]=new
            with self.assertRaises(AgentOutputError):validate_enterprise_output(json.dumps(bad),self.case,'solarworld')
        bad=deepcopy(value);bad['product_requests']=[{'hts':'8458.11.00','request':'retain'}]
        with self.assertRaises(AgentOutputError):validate_enterprise_output(json.dumps(bad),self.case,'solarworld')

    def test_role_rendering_matches_distinct_applications(self):
        from sanctions_demo.agents import render_opinion
        mindray=render_opinion(self.actor_output('mindray'),self.case)
        solar=render_opinion(self.actor_output('solarworld'),self.case)
        self.assertIn('9018.12.00',mindray);self.assertNotIn('申请删除电视',mindray)
        self.assertIn('编码尚未核对',solar);self.assertIn('未批准',solar)


if __name__ == '__main__':unittest.main()
