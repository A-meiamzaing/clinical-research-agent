"""协议和合成回归测试，不调用模型，不构成科研证据。"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.integrations.harness import export_bundle, check_response, score_bundle, read_json, digest, create_task, ROLES


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bundle = Path(self.temp.name) / 'portable'
        self.export = export_bundle(ROOT, self.bundle)
        self.packet_path = self.bundle / 'tasks/T001.json'
        self.packet = read_json(self.packet_path)
        self.response_path = self.bundle / 'responses/T001.json'

    def response(self, decision='REVISE'):
        return dict(**{k: self.packet[k] for k in ('task_id', 'role', 'context_id', 'input_sha256')},
                    status=decision, summary='合成材料中的读取层级与论断不一致。',
                    evidence=[dict(evidence_id='E1', source_id='artifact', location='artifact:句1',
                                   observation='输入只有摘要，产物声称核查全文与附表。')],
                    findings=[dict(issue_id='ABSTRACT_AS_FULLTEXT', location='artifact:句1',
                                   evidence_ids=['E1'], reason='未获得全文不能确认附表。',
                                   required_change='降为摘要层证据，获得全文后另核验。')],
                    limitations=['本响应是测试fixture，不是模型结果。'])

    def save(self, value, path=None):
        path = path or self.response_path
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        return path

    def test_export_contains_current_contracts_and_actual_skill_snapshots(self):
        for name in ('R代码改写映射_研究专用.json', '研究简表_框架.json',
                     'baseline_字段.csv', '反防御性写作.md'):
            self.assertTrue((self.bundle / 'contracts' / name).is_file())
        for name in ('anti-defensive-writing', 'anti-defensive-writing-en'):
            relative = 'skills/' + name + '/SKILL.md'
            source = ROOT / '参考代码/写作Skill' / name / 'SKILL.md'
            self.assertEqual((self.bundle / relative).read_bytes(), source.read_bytes())
            self.assertIn(relative, read_json(self.bundle / '导出清单.json')['files'])
        self.assertFalse(any((self.bundle / 'responses').iterdir()))
        for skill in read_json(self.bundle / 'config/语言审查规则.json')['skill_sources']:
            self.assertTrue(skill['path'].startswith('skills/'))
            self.assertTrue((self.bundle / skill['path']).is_file())

    def test_regression_cases_cover_new_failures_without_answer_labels_in_tasks(self):
        cases = read_json(ROOT / '验证/DeepSeek_harness/合成对抗用例.json')
        expected = {'STALE_WRITING_INPUT', 'LRT_NOT_CLINICAL_INCREMENT', 'NET_RISK_AS_CIF',
                    'SEPARATE_PLOT_SCRIPT', 'PRE_REVIEW_REINTRODUCED', 'TECHNICAL_FAILURE_AS_NULL',
                    'ARBITRARY_EFFECT_THRESHOLD', 'TABLE_FIELD_SHIFT'}
        self.assertTrue(expected.issubset({i for c in cases for i in c['required_issue_ids']}))
        for c in cases:
            task = read_json(self.bundle / 'tasks' / (c['id'] + '.json'))
            self.assertNotIn('required_issue_ids', task)
            self.assertNotIn('expected_decisions', task)

    def test_writing_tasks_embed_verified_skill_text_and_reject_tampering(self):
        from agent.integrations.harness import _writing_skill_instructions
        text = _writing_skill_instructions(self.bundle, 'manuscript_writing')
        for skill in read_json(self.bundle / 'config/语言审查规则.json')['skill_sources']:
            self.assertIn((self.bundle / skill['path']).read_text(encoding='utf-8-sig'), text)
            self.assertIn(skill['sha256'], text)
        self.assertIn('The Press-Release Principle', _writing_skill_instructions(self.bundle, 'independent_review', 'delivery'))
        source = self.bundle / 'skills/anti-defensive-writing/SKILL.md'
        source.write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '指纹'):
            _writing_skill_instructions(self.bundle, 'language_review')

    def test_analysis_tasks_do_not_load_writing_skill_but_delivery_does(self):
        from agent.integrations.harness import _writing_skill_instructions
        self.assertEqual(_writing_skill_instructions(self.bundle,'executor','analysis'),'')
        self.assertEqual(_writing_skill_instructions(self.bundle,'independent_review','results'),'')
        path=Path(self.temp.name)/'delivery.json'
        create_task(self.bundle,'independent_review',{'artifact':'SYNTHETIC: 终稿'},path,['author'],phase='delivery')
        self.assertIn('The Press-Release Principle',read_json(path)['instructions'])
        self.assertEqual(read_json(path)['phase'],'delivery')

    def test_no_model_response_is_not_run(self):
        self.assertEqual(check_response(self.packet_path)['status'], 'NOT_RUN')
        result = score_bundle(self.bundle)
        self.assertEqual(result['responses_present'], 0)
        self.assertEqual(result['status'], 'NOT_RUN')
        self.assertFalse(result['overall_pass'])

    def test_valid_structure_never_scientific_pass(self):
        self.save(self.response())
        result = check_response(self.packet_path, self.response_path)
        self.assertEqual(result['status'], 'STRUCTURALLY_VALID')
        self.assertEqual(result['semantic_review'], 'PENDING')
        self.assertFalse(result['scientific_acceptance'])

    def test_all_identity_fields_bound(self):
        for key in ('task_id', 'role', 'context_id', 'input_sha256'):
            with self.subTest(key=key):
                value = self.response()
                value[key] = {} if key == 'input_sha256' else 'different'
                self.save(value)
                self.assertEqual(check_response(self.packet_path, self.response_path)['status'], 'INVALID')

    def test_stale_input_packet_rejected(self):
        value = copy.deepcopy(self.packet)
        value['inputs']['artifact'] += 'changed'
        self.save(value, self.packet_path)
        with self.assertRaisesRegex(ValueError, '指纹'):
            check_response(self.packet_path)

    def test_author_cannot_pass(self):
        p = self.bundle / 'tasks/T020.json'
        self.packet = read_json(p)
        value = self.response('PASS')
        value['findings'] = []
        self.save(value)
        self.assertEqual(check_response(p, self.response_path)['status'], 'INVALID')

    def test_forged_role_kind_rejected(self):
        value = copy.deepcopy(self.packet)
        value['role_kind'] = 'producer'
        self.save(value, self.packet_path)
        with self.assertRaisesRegex(ValueError, '权限'):
            check_response(self.packet_path)

    def test_reviewer_requires_known_author_context(self):
        value = copy.deepcopy(self.packet)
        value['producer_context_ids'] = []
        self.save(value, self.packet_path)
        with self.assertRaisesRegex(ValueError, '作者上下文'):
            check_response(self.packet_path)

    def test_author_ready_requires_nonempty_artifact(self):
        p = self.bundle / 'tasks/T020.json'
        self.packet = read_json(p)
        value = self.response('READY')
        value.update(findings=[], artifact={})
        self.save(value)
        self.assertEqual(check_response(p, self.response_path)['status'], 'INVALID')

    def test_research_producer_cannot_ready_without_contract(self):
        self.packet['role'] = 'research_architect'
        self.packet['role_kind'] = 'producer'
        self.save(self.packet, self.packet_path)
        value = self.response('READY')
        value.update(findings=[], artifact={'schema_version': 1, 'status': 'READY',
                     'role': 'research_architect', 'context_id': self.packet['context_id']})
        self.save(value)
        self.assertEqual(check_response(self.packet_path, self.response_path)['status'], 'INVALID')

    def test_self_review_cannot_pass(self):
        value = copy.deepcopy(self.packet)
        value['producer_context_ids'] = [value['context_id']]
        self.save(value, self.packet_path)
        self.save(self.response())
        self.assertEqual(check_response(self.packet_path, self.response_path)['status'], 'INVALID')

    def test_unknown_evidence_source_and_missing_reason_block(self):
        value = self.response()
        value['evidence'][0]['source_id'] = 'not_supplied'
        value['findings'][0]['reason'] = ''
        self.save(value)
        self.assertEqual(check_response(self.packet_path, self.response_path)['status'], 'INVALID')

    def test_revise_without_evidence_or_findings_blocked(self):
        value = self.response()
        value.update(evidence=[], findings=[])
        self.save(value)
        self.assertEqual(check_response(self.packet_path, self.response_path)['status'], 'INVALID')

    def test_duplicate_json_keys_and_nonstandard_number_rejected(self):
        for value in ('{"status":"PASS","status":"REJECT"}', '{"x":NaN}', 'null'):
            self.response_path.write_text(value, encoding='utf-8')
            with self.assertRaises(ValueError):
                check_response(self.packet_path, self.response_path)

    def test_oracle_and_gold_labels_not_in_tasks(self):
        self.assertGreaterEqual(self.export['cases'], 15)
        for path in (self.bundle / 'tasks').glob('*.json'):
            value = read_json(path)
            self.assertRegex(value['task_id'], r'^T\d{3}$')
            self.assertNotIn('expected_decisions', value)
            self.assertNotIn('required_issue_ids', value)
            self.assertNotIn('oracle/', value['instructions'])
            self.assertFalse(value['is_research_evidence'])

    def test_export_does_not_copy_sensitive_or_project_files(self):
        names = [p.relative_to(self.bundle).as_posix() for p in self.bundle.rglob('*') if p.is_file()]
        self.assertFalse(any('.secrets' in n or 'manuscript.docx' in n for n in names))
        schemas = {'contracts/' + n + '_字段.csv' for n in ('baseline', 'effects', 'risks', 'counts')}
        self.assertEqual({n for n in names if n.endswith('.csv')}, schemas)
        for name in schemas:
            self.assertEqual(len((self.bundle / name).read_text(encoding='utf-8-sig').splitlines()), 1)
        for path in (self.bundle / 'tasks').glob('*.json'):
            self.assertIn('中央共享约束', read_json(path)['instructions'])

    def test_nonempty_export_not_overwritten(self):
        with self.assertRaises(FileExistsError):
            export_bundle(ROOT, self.bundle)

    def test_portable_runner_works_outside_workspace(self):
        result = subprocess.run([sys.executable, str(self.bundle / 'run_validation.py'),
                                 'score', str(self.bundle)], cwd=self.temp.name,
                                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'NOT_RUN')

    def test_current_contracts_and_three_prompts_only_exported(self):
        self.assertEqual(self.export['roles'],3)
        prompts={p.stem for p in (self.bundle/'prompts').glob('*.md')}
        self.assertEqual(prompts,{'shared','orchestrator','executor','independent_review'})
        self.assertTrue((self.bundle/'contracts/运行流程.md').is_file())
        self.assertFalse((self.bundle/'contracts/研究设计前置关卡.md').exists())
        self.assertNotIn('MISSING_PRE_REVIEW', {
            k for c in read_json(ROOT/'验证/DeepSeek_harness/合成对抗用例.json') for k in c['required_issue_ids']})

    def test_scoring_keeps_semantics_pending_even_if_expected_match(self):
        self.save(self.response())
        result = score_bundle(self.bundle)
        self.assertEqual(result['diagnostic_matches'], 1)
        self.assertFalse(result['overall_pass'])
        self.assertEqual(result['semantic_review'], 'PENDING')
        value = self.response()
        extra = copy.deepcopy(value['findings'][0])
        extra['issue_id'] = 'UNHELD_RESOURCE'
        value['findings'].append(extra)
        self.save(value)
        self.assertEqual(score_bundle(self.bundle)['diagnostic_matches'], 0)

    def test_malformed_one_response_listed_not_silently_skipped(self):
        self.response_path.write_text('broken', encoding='utf-8')
        result = score_bundle(self.bundle)
        self.assertEqual(result['responses_present'], 1)
        self.assertEqual(result['results'][0]['status'], 'INVALID')

    def test_task_factory_supports_all_roles_without_model_calls(self):
        contexts = set()
        for role in ROLES:
            output = Path(self.temp.name) / (role + '.json')
            result = create_task(self.bundle, role, {'source': 'SYNTHETIC: 仅校验角色接力协议。'},
                                 output, ['prior_author_context'])
            contexts.add(result['context_id'])
            self.assertFalse(result['model_called'])
            self.assertEqual(check_response(output)['status'], 'NOT_RUN')
        self.assertEqual(len(contexts), len(ROLES))

    def test_task_factory_rejects_unlabelled_or_implicit_paths(self):
        output = Path(self.temp.name) / 'new.json'
        for value in ('D:/private/data.csv', '', 'PUBLIC:   '):
            with self.assertRaises(ValueError):
                create_task(self.bundle, 'research_architect', {'input': value}, output)
        self.assertFalse(output.exists())

    def test_task_factory_requires_review_authors_and_preserves_existing_task(self):
        output = Path(self.temp.name) / 'review.json'
        data = {'artifact': 'PUBLIC: 操作者确认过的产物文本。'}
        with self.assertRaisesRegex(ValueError, '作者上下文'):
            create_task(self.bundle, 'independent_review', data, output)
        create_task(self.bundle, 'independent_review', data, output, ['author_context'])
        original = output.read_bytes()
        with self.assertRaises(FileExistsError):
            create_task(self.bundle, 'independent_review', data, output, ['author_context'])
        self.assertEqual(output.read_bytes(), original)

    def test_portable_task_command_uses_only_explicit_text_dictionary(self):
        inputs = Path(self.temp.name) / 'operator_inputs.json'
        inputs.write_text(json.dumps({'protocol': 'SYNTHETIC: 检验控制层交接。'}), encoding='utf-8')
        output = Path(self.temp.name) / 'task.json'
        result = subprocess.run([sys.executable, str(self.bundle / 'run_validation.py'), 'task',
                                 '--bundle', str(self.bundle), '--role', 'orchestrator',
                                 '--inputs', str(inputs), '--output', str(output)],
                                cwd=self.temp.name, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(read_json(output)['inputs'], read_json(inputs))
        self.assertEqual(json.loads(result.stdout)['status'], 'NOT_RUN')


if __name__ == '__main__':
    unittest.main(verbosity=2)
