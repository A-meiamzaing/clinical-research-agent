"""协作契约、变更传播和当前系统优化范围的回归检查。"""
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.core.workflow import validate_contracts, affected_stages
spec = importlib.util.spec_from_file_location('workflow_control', ROOT / "agent" / "cli.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class WorkflowTests(unittest.TestCase):
    def copy_config(self, path):
        (path / '配置').mkdir()
        for name in ('协作角色.json', '期刊白名单.json'):
            shutil.copy2(ROOT / '配置' / name, path / '配置' / name)

    def change(self, root, filename, action):
        path = root / '配置' / filename
        value = json.loads(path.read_text(encoding='utf-8'))
        action(value)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def test_lite_has_two_subagents_and_no_pre_review(self):
        result=validate_contracts(ROOT)
        self.assertEqual(result['roles'],3)
        self.assertEqual(result['subagents'],2)
        self.assertEqual(result['journals'],19)
        self.assertFalse(result['manual_pre_review_required'])
        self.assertEqual(result['review_phases'],['results','delivery'])
        self.assertEqual(result['stage_order'][:3],['brief','code','run'])
        self.assertFalse(result['scientific_acceptance'])

    def invalid(self, change, regex):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);self.copy_config(root)
            self.change(root,'协作角色.json',change)
            with self.assertRaisesRegex(ValueError,regex):validate_contracts(root)

    def test_reintroduced_pre_review_rejected(self):
        self.invalid(lambda d:d.update(manual_pre_review_required=True),'人工前审')

    def test_extra_subagent_rejected(self):
        self.invalid(lambda d:d.update(max_subagents=3),'子代理')

    def test_author_cannot_self_approve(self):
        self.invalid(lambda d:d['roles'][1].update(can_decide_pass=True),'自判')

    def test_reviews_not_omitted(self):
        self.invalid(lambda d:d.update(review_phases=['delivery']),'两次')

    def test_writing_cannot_bypass_result_review(self):
        self.invalid(lambda d:next(s for s in d['stages'] if s['id']=='writing').update(depends_on=['run']),'阶段|依赖')

    def test_cycle_rejected(self):
        self.invalid(lambda d:d['stages'][0].update(depends_on=['delivery']),'循环')

    def test_journals_and_broad_novelty_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);self.copy_config(root)
            self.change(root,'期刊白名单.json',lambda d:d.update(novelty_search_restricted_to_whitelist=True))
            with self.assertRaisesRegex(ValueError,'查重'):validate_contracts(root)

    def test_changed_code_invalidates_only_downstream(self):
        affected=affected_stages(ROOT,['code'])
        self.assertNotIn('brief',affected)
        self.assertIn('run',affected)
        self.assertIn('delivery',affected)
        with self.assertRaisesRegex(ValueError,'未知'):affected_stages(ROOT,['unknown'])


class ScopeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / '配置').mkdir()
        (root / '配置/项目配置.json').write_text(json.dumps({
            'active_work_mode': 'system_optimization', 'scientific_execution_enabled': False,
        }), encoding='utf-8')
        patcher = patch.object(control, 'ROOT', root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_current_scope_blocks_models_before_any_scientific_action(self):
        with patch.object(control, 'run_r') as run, \
             patch('agent.research.research_design.check_design') as design:
            with self.assertRaisesRegex(ValueError, '系统优化阶段'):
                control.analyze_project('UKB999')
            run.assert_not_called()
            design.assert_not_called()

    def test_current_scope_blocks_direct_r_and_project_creation(self):
        with patch.object(control.subprocess, 'run') as process:
            with self.assertRaisesRegex(ValueError, '系统优化阶段'):
                control.run_r(Path('does_not_exist.R'))
            with self.assertRaisesRegex(ValueError, '系统优化阶段'):
                control.init_project('UKB999')
            process.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
