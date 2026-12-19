from pathlib import Path
import json
import re
import tempfile
import unittest

from agent.research import definition_source as ds


class DefinitionSourceTests(unittest.TestCase):
    def setUp(self):
        self.value = {'version': 1, 'coding_system': 'ICD-10',
            'dot_policy': 'remove_for_constants_only',
            'primary_codes': ['A41.9', 'A400'],
            'broad_codes': ['A41.9', 'A400', 'B37.7']}

    def test_normalization_and_exact_boundaries(self):
        value = ds.normalized_definition(self.value)
        self.assertEqual(value['primary_codes'], ['A400', 'A419'])
        pattern = re.compile(value['candidate_regex'])
        for text in ('A419', 'I100|B377|A400', 'A400|I100'):
            self.assertIsNotNone(pattern.search(text))
        for text in ('A4190', 'XA419', 'A41', 'B3770', 'A41.9'):
            self.assertIsNone(pattern.search(text))
        # 三位码也仅精确匹配，不能被当成自动展开的前缀。
        self.value.update(primary_codes=['A41'], broad_codes=['A41'])
        pattern = re.compile(ds.normalized_definition(self.value)['candidate_regex'])
        self.assertIsNone(pattern.search('A4100'))

    def test_invalid_empty_duplicate_and_uncovered_fail(self):
        for codes in ([], [''], ['a419'], ['A41..9'], ['A41.'], ['A419', 'A41.9'], ['A419";x()']):
            with self.subTest(codes=codes), self.assertRaises(ValueError):
                ds.compile_definition({**self.value, 'primary_codes': codes})
        with self.assertRaisesRegex(ValueError, '覆盖'):
            ds.compile_definition({**self.value, 'broad_codes': ['B377']})

    def test_policy_must_be_explicit(self):
        with self.assertRaises(ValueError):
            ds.compile_definition({**self.value, 'dot_policy': 'silently_rewrite_data'})

    def test_exact_r_and_stale_regex(self):
        code = ds.compile_definition(self.value)
        self.assertEqual(ds.audit_r(code, self.value)['status'], 'DEFINITION_BOUND')
        with self.assertRaisesRegex(ValueError, '不一致'):
            ds.audit_r(code.replace('B377', 'B378'), self.value)
        with self.assertRaisesRegex(ValueError, '重新赋值'):
            ds.audit_r(code + 'candidate_regex <- "stale"\n', self.value)
        with self.assertRaisesRegex(ValueError, '重新赋值'):
            ds.audit_r(code + 'print(1); candidate_regex <- "stale"\n', self.value)
        with self.assertRaisesRegex(ValueError, '唯一'):
            ds.audit_r(code + code, self.value)

    def test_project_optional_and_fingerprinted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(ds.validate_project_definition(root, {})['sources'], {})
            (root / '方案').mkdir()
            path = root / ds.SOURCE
            path.write_text(json.dumps(self.value), encoding='utf-8')
            checked = ds.validate_project_definition(root, {'definitions': ds.compile_definition(self.value)})
            self.assertIn(ds.SOURCE, checked['sources'])
            with self.assertRaises(ValueError):
                ds.validate_project_definition(root, {'definitions': 'x <- 1'})


if __name__ == '__main__':
    unittest.main()
