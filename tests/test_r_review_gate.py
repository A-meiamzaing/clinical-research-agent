"""只用临时合成文件检查关卡，不生成真实研究审签或执行R。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from agent.review.r_review_gate import (DIMENSIONS, POST_DIMENSIONS, check_code_review,
                                 prepare_code_review, source_manifest, _static)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CodeReviewGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'project'
        self.script = self.project / '代码/analysis.R'
        self.script.parent.mkdir(parents=True)
        self.script.write_text('x <- 1\nprint(x)\n', encoding='utf-8')
        source = self.root / '参考代码/source.R'
        source.parent.mkdir()
        source.write_bytes(self.script.read_bytes())
        other = self.root / '参考代码/other.R'
        other.write_text('library(survival)\n', encoding='utf-8')
        dump(self.root / '参考代码/来源.json', {'sources': [
            {'id': 'MVX', 'reference': str(source), 'sha256': sha(source)},
            {'id': 'r', 'reference': str(other), 'sha256': sha(other)}]})
        self.mapping = self.project / '方案/R代码改写映射.json'
        dump(self.mapping, {'version': 1, 'script_sha256': sha(self.script),
             'producer_context_ids': ['synthetic-author'], 'modules': [{
                 'id': 'M1', 'kind': 'adapted', 'task': '合成常数显示', 'target_lines': [1, 2],
                 'source_path': str(source), 'source_sha256': sha(source), 'source_lines': [1, 2]}]})
        (self.project / '方案/输入条件.md').write_text('合成测试；没有临床数据。', encoding='utf-8')
        self.input = self.root / 'synthetic.csv'
        self.input.write_text('x\n1\n', encoding='utf-8')
        dump(self.project / '方案/R输入文件映射.json', {'synthetic.csv': str(self.input)})
        dump(self.project / '方案/R输入版本.json', {'synthetic.csv': sha(self.input)})

    def sign(self, phase='pre'):
        static, authors = _static(self.root, self.project)
        manifest = source_manifest(self.root, self.project, phase)
        value = {'role': 'r_code_review', 'phase': phase, 'verdict': 'PASS',
                 'reviewer': 'synthetic test only', 'reviewed_at': '2020-01-01T12:00:00+08:00' if phase == 'post' else '2020-01-01T10:00:00+08:00',
                 'context_id': 'synthetic-reviewer', 'producer_context_ids': authors,
                 'harness_trace': 'SYNTHETIC fixture only', 'input_sha256': manifest,
                 'static_sha256': hashlib.sha256(json.dumps(static, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                 'dimensions': {k: {'status': 'PASS', 'evidence': [{
                     'source': '代码/analysis.R', 'location': '1-2', 'observation': 'Synthetic fixture'}]}
                     for k in DIMENSIONS + (POST_DIMENSIONS if phase == 'post' else ())}}
        filename = self.project / ('复核/R代码前审.json' if phase == 'pre' else '复核/R代码后审.json')
        dump(filename, value)
        return filename, value

    def replay(self):
        folder = self.project / '复核'
        folder.mkdir(exist_ok=True)
        (folder / 'R环境版本.txt').write_text('SYNTHETIC R environment fixture only', encoding='utf-8')
        (folder / 'stdout.txt').write_text('SYNTHETIC NOT ACTUAL R EXECUTION', encoding='utf-8')
        (self.project / '结果').mkdir()
        (self.project / '结果/value.csv').write_text('x\n1\n', encoding='utf-8')
        (self.project / '结果/original.csv').write_text('x\n1\n', encoding='utf-8')
        (folder / 'R关键结果对照.csv').write_text(
            'item,original_result,replayed_result,tolerance,agrees,original_source_output,original_source_sha256,original_location,replay_source_output,replay_source_sha256,replay_location\n'
            f'synthetic_x,1,1,0,TRUE,结果/original.csv,{sha(self.project / "结果/original.csv")},row=2;column=x,结果/value.csv,{sha(self.project / "结果/value.csv")},row=2;column=x\n', encoding='utf-8')
        versions = {'synthetic.csv': sha(self.input)}
        dump(folder / 'R输入版本.json', versions)
        receipt = {'script_sha256': sha(self.script), 'input_versions': versions,
                   'clean_session': True, 'started_at': '2020-01-01T11:00:00+08:00',
                   'finished_at': '2020-01-01T11:01:00+08:00', 'exit_code': 0,
                   'command': 'SYNTHETIC fixture only', 'session_id': 'synthetic-session',
                   'execution_context_id': 'synthetic-executor', 'random_methods': False,
                   'seed': None, 'stdout_file': '复核/stdout.txt',
                   'comparison_file': '复核/R关键结果对照.csv', 'output_files': {}}
        for name in ('复核/R环境版本.txt', '复核/R关键结果对照.csv', '复核/stdout.txt', '结果/value.csv'):
            receipt['output_files'][name] = sha(self.project / name)
        dump(folder / 'R复现运行凭据.json', receipt)
        first = folder / '首次分析执行记录.json'
        dump(first, {'analysis_started_at': '2020-01-01T10:10:00+08:00', 'r_script_sha256': sha(self.script)})
        dump(folder / 'R原分析结果清单.json', {
            'first_analysis_receipt_sha256': sha(first), 'script_sha256': sha(self.script),
            'input_versions': versions, 'exit_code': 0, 'session_id': 'original-synthetic-session',
            'started_at': '2020-01-01T10:11:00+08:00', 'finished_at': '2020-01-01T10:12:00+08:00',
            'recorded_at': '2020-01-01T10:13:00+08:00',
            'output_files': {'结果/original.csv': sha(self.project / '结果/original.csv')}})
        return receipt

    def test_missing_review_blocks_and_prepare_remains_pending(self):
        with self.assertRaisesRegex(ValueError, '未通过'):
            check_code_review(self.root, self.project)
        report = prepare_code_review(self.root, self.project, self.root / 'prepared')
        self.assertEqual(report['verdict'], 'PENDING')
        self.assertFalse(report['scientific_analysis_executed'])

    def test_bound_review_accepts_structural_fixture_without_claiming_identity(self):
        self.sign()
        result = check_code_review(self.root, self.project)
        self.assertEqual(result['verdict'], 'PASS')
        self.assertEqual(result['context_isolation'], 'REQUIRES_EXTERNAL_HARNESS_TRACE')

    def test_author_cannot_self_review(self):
        path, value = self.sign()
        value['context_id'] = 'synthetic-author'
        dump(path, value)
        with self.assertRaisesRegex(ValueError, '作者分离'):
            check_code_review(self.root, self.project)

    def test_old_signature_invalid_after_input_conditions_change(self):
        self.sign()
        (self.project / '方案/输入条件.md').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本改变'):
            check_code_review(self.root, self.project)

    def test_unregistered_source_rejected_even_identical_content(self):
        impostor = self.root / 'impostor.R'
        impostor.write_bytes(self.script.read_bytes())
        value = json.loads(self.mapping.read_text(encoding='utf-8'))
        value['modules'][0]['source_path'] = str(impostor)
        dump(self.mapping, value)
        with self.assertRaisesRegex(ValueError, '不是两份'):
            check_code_review(self.root, self.project)

    def test_excessive_change_blocks_before_review(self):
        self.script.write_text('x <- 2\nprint(x)\n', encoding='utf-8')
        value = json.loads(self.mapping.read_text(encoding='utf-8'))
        value['script_sha256'] = sha(self.script)
        dump(self.mapping, value)
        with self.assertRaisesRegex(ValueError, '10%'):
            check_code_review(self.root, self.project)

    def test_post_needs_actual_artifacts_but_not_manuscript_or_delivery(self):
        self.sign()
        with self.assertRaises((ValueError, OSError)):
            check_code_review(self.root, self.project, 'post')
        self.replay()
        self.sign('post')
        self.assertEqual(check_code_review(self.root, self.project, 'post')['verdict'], 'PASS')
        self.assertFalse((self.project / '交付').exists())

    def test_changed_replay_output_invalidates_post_signature(self):
        self.sign()
        self.replay()
        self.sign('post')
        (self.project / '结果/value.csv').write_text('x\n2\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '指纹不一致'):
            check_code_review(self.root, self.project, 'post')

    def test_numeric_comparison_cannot_lie_with_true_flag(self):
        self.sign()
        receipt = self.replay()
        path = self.project / '复核/R关键结果对照.csv'
        path.write_text(path.read_text(encoding='utf-8').replace('1,1,0,TRUE', '1,2,0,TRUE'), encoding='utf-8')
        receipt['output_files']['复核/R关键结果对照.csv'] = sha(path)
        dump(self.project / '复核/R复现运行凭据.json', receipt)
        self.sign('post')
        with self.assertRaisesRegex(ValueError, '超出容差'):
            check_code_review(self.root, self.project, 'post')

    def test_changed_actual_input_fails_even_when_both_reported_versions_match(self):
        self.sign()
        self.input.write_text('x\n2\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '实际输入与预冻结'):
            check_code_review(self.root, self.project)

    def test_frozen_input_mapping_is_signed(self):
        self.sign()
        clone = self.root / 'clone.csv'
        clone.write_bytes(self.input.read_bytes())
        dump(self.project / '方案/R输入文件映射.json', {'synthetic.csv': str(clone)})
        with self.assertRaisesRegex(ValueError, '版本改变'):
            check_code_review(self.root, self.project)

    def test_timezone_and_future_review_time_rejected(self):
        for when in ('2020-01-01T10:00:00', '9999-01-01T10:00:00+08:00'):
            path, review = self.sign()
            review['reviewed_at'] = when
            dump(path, review)
            with self.assertRaisesRegex(ValueError, '时区|未来'):
                check_code_review(self.root, self.project)

    def test_replay_before_pre_review_rejected(self):
        self.sign()
        receipt = self.replay()
        receipt['started_at'] = '2020-01-01T09:00:00+08:00'
        dump(self.project / '复核/R复现运行凭据.json', receipt)
        self.sign('post')
        with self.assertRaisesRegex(ValueError, '时间链'):
            check_code_review(self.root, self.project, 'post')

    def test_post_review_before_replay_end_rejected(self):
        self.sign()
        self.replay()
        path, review = self.sign('post')
        review['reviewed_at'] = '2020-01-01T10:59:00+08:00'
        dump(path, review)
        with self.assertRaisesRegex(ValueError, '时间链'):
            check_code_review(self.root, self.project, 'post')

    def test_same_session_is_not_clean_independent_replay(self):
        self.sign()
        self.replay()
        path = self.project / '复核/R原分析结果清单.json'
        original = json.loads(path.read_text(encoding='utf-8'))
        original['session_id'] = 'synthetic-session'
        dump(path, original)
        self.sign('post')
        with self.assertRaisesRegex(ValueError, '不同会话'):
            check_code_review(self.root, self.project, 'post')

    def test_two_equal_claims_cannot_replace_actual_original_number(self):
        self.sign()
        receipt = self.replay()
        comparison = self.project / '复核/R关键结果对照.csv'
        comparison.write_text(comparison.read_text(encoding='utf-8').replace('1,1,0,TRUE', '2,2,0,TRUE'), encoding='utf-8')
        receipt['output_files']['复核/R关键结果对照.csv'] = sha(comparison)
        dump(self.project / '复核/R复现运行凭据.json', receipt)
        self.sign('post')
        with self.assertRaisesRegex(ValueError, '不是原分析或复跑'):
            check_code_review(self.root, self.project, 'post')

    def test_original_and_replay_cannot_point_to_same_output_file(self):
        self.sign()
        self.replay()
        path = self.project / '复核/R原分析结果清单.json'
        original = json.loads(path.read_text(encoding='utf-8'))
        original['output_files'] = {'结果/value.csv': sha(self.project / '结果/value.csv')}
        dump(path, original)
        self.sign('post')
        with self.assertRaisesRegex(ValueError, '分别保存'):
            check_code_review(self.root, self.project, 'post')

    def test_first_analysis_receipt_cannot_change_under_original_anchor(self):
        self.sign()
        self.replay()
        path = self.project / '复核/首次分析执行记录.json'
        first = json.loads(path.read_text(encoding='utf-8'))
        first['analysis_started_at'] = '2020-01-01T10:11:00+08:00'
        dump(path, first)
        self.sign('post')
        with self.assertRaisesRegex(ValueError, '未锚定首次'):
            check_code_review(self.root, self.project, 'post')

    def test_hashing_uses_stream_not_read_bytes(self):
        from unittest.mock import patch
        from agent.review.r_review_gate import _hash
        expected = sha(self.input)
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('must stream')):
            self.assertEqual(_hash(self.input), expected)


if __name__ == '__main__':
    unittest.main()
