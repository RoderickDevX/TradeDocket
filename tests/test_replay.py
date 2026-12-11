from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from sanctions_demo.agents import AgentOutputError
from sanctions_demo.case_data import load_case
from sanctions_demo.config import ModelConfig
from sanctions_demo.workflow import WorkflowSession
from sanctions_demo.replay import save_run, ReplaySession, load_archive, export_replay, list_saved_runs
from test_workflow import FakeClient

SOURCE = Path(__file__).resolve().parent.parent/'records'/'workflow_20261009_180524_833197'


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name); self.records = self.root/'records'; self.archives = self.root/'archives'
        self.copy = self.records/SOURCE.name; shutil.copytree(SOURCE, self.copy)
        self.archive = save_run(SOURCE.name, records_root=self.records, archives_root=self.archives)

    def test_restart_style_read_after_source_removed_without_model_or_config(self):
        shutil.rmtree(self.records)
        with (patch('sanctions_demo.model.DeepSeekClient._request', side_effect=AssertionError('不得访问模型')),
              patch('sanctions_demo.config.load_config', side_effect=AssertionError('不得读取配置')),
              patch('sanctions_demo.workflow.WorkflowSession.__init__', side_effect=AssertionError('不得启动新场'))):
            session = ReplaySession(self.archive)
            self.assertEqual(session.frame_count, 11)
            session.seek(11)
            self.assertEqual(session.state['runtime_status'], 'awaiting_evidence')
            out, report = export_replay(SOURCE.name, archives_root=self.archives, output_root=self.root/'replays', position=5)
            self.assertEqual(report['model_calls'], 0)
            self.assertEqual(report['original_generation_calls'], 11)
            self.assertEqual(report['position'], 5)
            self.assertEqual(len(list(out.glob('*_回放.md'))), 12)

    def test_per_step_state_no_future_actions_and_ustr_only_update(self):
        session = ReplaySession(self.archive)
        for position in range(12):
            state = session.seek(position)
            self.assertEqual(len(state['action_log']), position)
            self.assertEqual(state['next_index'], position)
            self.assertEqual(len(state['responses']), max(0, min(4, position-5)))
            for product in state['products'].values():
                self.assertEqual(product['status'], 'proposed' if position < 11 else 'pending_supplement')
                self.assertEqual(product['ustr_decision'], None if position < 11 else 'needs_more_info')
                self.assertEqual(product['committee_recommendation'], None if position < 10 else 'needs_more_info')
            detached = session.state; detached['products'].clear()
            self.assertEqual(len(session.state['products']), 3)
        session.previous(); self.assertEqual(session.position, 10)
        session.next(); self.assertEqual(session.position, 11)
        for position in (-1, 12, True):
            with self.assertRaises(AgentOutputError): session.seek(position)

    def test_file_tampering_and_missing_file_rejected(self):
        target = self.archive/'05_committee_questions_attempt1'/'output.json'
        original = target.read_bytes(); target.write_text('{}')
        with self.assertRaises(AgentOutputError): load_archive(self.archive)
        target.write_bytes(original); target.unlink()
        with self.assertRaises(AgentOutputError): load_archive(self.archive)

    def test_state_tamper_rejected_even_after_digest_updated(self):
        path = self.archive/'state.json'; state = json.loads(path.read_text())
        state['products']['8528.72.64']['status'] = 'removed_from_proposal'
        path.write_text(json.dumps(state))
        manifest = json.loads((self.archive/'manifest.json').read_text())
        manifest['files']['state.json'] = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.archive/'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaises(AgentOutputError): load_archive(self.archive)

    def test_saved_archive_idempotent_and_no_source_mutation(self):
        before = {str(p.relative_to(self.copy)): p.read_bytes() for p in self.copy.rglob('*') if p.is_file()}
        manifest = (self.archive/'manifest.json').read_bytes()
        again = save_run(SOURCE.name, records_root=self.records, archives_root=self.archives)
        self.assertEqual(again, self.archive)
        self.assertEqual((again/'manifest.json').read_bytes(), manifest)
        self.assertEqual(before, {str(p.relative_to(self.copy)): p.read_bytes() for p in self.copy.rglob('*') if p.is_file()})
        self.assertTrue(list_saved_runs(archives_root=self.archives)[0]['verified'])

    def test_path_escape_and_bad_position_do_not_export(self):
        for run_id in ('../other', '/tmp/other'):
            with self.assertRaises(AgentOutputError): save_run(run_id, records_root=self.records, archives_root=self.archives)
        output = self.root/'replays'
        with self.assertRaises(AgentOutputError): export_replay(SOURCE.name, archives_root=self.archives, output_root=output, position=99)
        self.assertFalse(output.exists())
        manifest = json.loads((self.archive/'manifest.json').read_text()); manifest['files']['../outside.json'] = 'x'
        (self.archive/'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaises(AgentOutputError): load_archive(self.archive)

    def test_failed_attempt_is_frame_not_accepted_and_retry_remains_saved(self):
        client = FakeClient(); session = WorkflowSession(ModelConfig('test-key', 'fake', 'https://api.deepseek.com', '测试配置'),
            client=client, case=load_case(), output_root=self.root/'test_runs')
        session.advance(); client.fail_next = True; session.advance(); session.advance(retry=True); session.close()
        archive = save_run(session.run_id, records_root=self.root/'test_runs', archives_root=self.archives)
        replay = ReplaySession(archive)
        self.assertEqual(replay.frame_count, 3)
        failed = replay.seek(2)
        self.assertEqual(failed['runtime_status'], 'failed'); self.assertEqual(len(failed['opinions']), 1)
        resumed = replay.seek(3)
        self.assertEqual(len(resumed['opinions']), 2); self.assertEqual(resumed['model_calls'], 3)
        self.assertEqual(len(resumed['errors']), 1)


if __name__ == '__main__': unittest.main()
