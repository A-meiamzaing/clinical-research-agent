"""Static checks do not execute R or certify semantic task equivalence."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.review.r_code_review import audit_mapping, audit_source, trusted_official_helpers


class RCodeReviewTests(unittest.TestCase):
    def test_literals_and_comments_do_not_trigger_code_rules(self):
        source = '''# 不写循环
x <- "for (function( tryCatch( # lapply("
print(x)
y <- r"---(a ' quote # for(function()---"
print(y)
'''
        self.assertEqual(audit_source(source)["status"], "STATIC_OK")

    def test_loops_anonymous_and_batch_alternatives_rejected(self):
        for source in ("for (x in a) print(x)", "while (TRUE) print(x)",
                       "repeat { print(x) }", "f <- function(x) x", "f <- \\(x) x",
                       "purrr::map_dfr(x, print)", "`lapply`(x, print)",
                       "parallel::parApply(x, 1, print)", "future_map(x, print)",
                       "dplyr::across(x, mean)", "foreach(x=1:2) %dopar% print(x)"):
            with self.subTest(source=source):
                self.assertEqual(audit_source(source)["status"], "REVISE")

    def test_comment_count_includes_latin_and_punctuation(self):
        self.assertEqual(audit_source("# 1234567890\nx <- 1")["status"], "STATIC_OK")
        self.assertEqual(audit_source("x <- 1 # 12345678901")["issues"][0]["code"], "LONG_COMMENT")

    def test_string_hash_and_escaped_quote_are_preserved(self):
        self.assertEqual(audit_source('x <- "a\\\" # not comment"\nprint(x)')["status"], "STATIC_OK")
        self.assertEqual(audit_source('x <- "unterminated')["status"], "REVISE")

    def test_dynamic_execution_and_error_hiding_rejected(self):
        for code in ('source("hidden.R")', "eval(parse(text=x))", "tryCatch(x, error=stop)",
                     "suppressWarnings(x)", 'get("field")'):
            self.assertEqual(audit_source(code)["status"], "REVISE")

    def test_only_current_official_helper_with_explicit_trust_is_allowed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / '.agents/skills/nature-figure/scripts/panel_alignment.R'
            helper.parent.mkdir(parents=True)
            helper.write_text('# Synthetic tool fixture only\n', encoding='utf-8')
            source = 'source(' + json.dumps(helper.as_posix()) + ')\n'
            trust = {str(helper.resolve()): hashlib.sha256(helper.read_bytes()).hexdigest()}
            with patch('agent.review.r_code_review.Path.home', return_value=root):
                self.assertEqual(audit_source(source)['status'], 'REVISE')
                self.assertEqual(audit_source(source, trust)['status'], 'STATIC_OK')
                self.assertEqual(audit_source(source, {str(helper.resolve()): '0' * 64})['status'], 'REVISE')
                helper.write_text('# Changed fixture\n', encoding='utf-8')
                self.assertEqual(audit_source(source, trust)['status'], 'REVISE')

    def test_trust_does_not_allow_local_dynamic_relative_or_wrapped_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / '.agents/skills/nature-figure/scripts/panel_alignment.R'
            helper.parent.mkdir(parents=True)
            helper.write_text('# Synthetic tool fixture only\n', encoding='utf-8')
            local = root / 'panel_gate_local.R'
            local.write_text('f <- function(x) x\n', encoding='utf-8')
            literal = json.dumps(helper.as_posix())
            trust = {str(path.resolve()): hashlib.sha256(path.read_bytes()).hexdigest() for path in (helper, local)}
            examples = ('source(helper_path)', 'source("panel_alignment.R")',
                        'source(' + json.dumps(local.as_posix()) + ')',
                        'source(' + literal + ', local=TRUE)', 'evil::source(' + literal + ')',
                        'x$source(' + literal + ')', 'sys.source(' + literal + ', globalenv())')
            with patch('agent.review.r_code_review.Path.home', return_value=root):
                for source in examples:
                    with self.subTest(source=source):
                        self.assertEqual(audit_source(source, trust)['status'], 'REVISE')

    def test_official_import_never_exempts_forbidden_user_code_or_mapping(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / '.agents/skills/nature-figure/scripts/panel_alignment.R'
            helper.parent.mkdir(parents=True)
            helper.write_text('# Synthetic tool fixture only\n', encoding='utf-8')
            source = 'source(' + json.dumps(helper.as_posix()) + ')\n'
            trust = {str(helper.resolve()): hashlib.sha256(helper.read_bytes()).hexdigest()}
            with patch('agent.review.r_code_review.Path.home', return_value=root):
                for extra in ('f <- function(x) x', 'for (x in 1:2) print(x)',
                              'tryCatch(x, error=stop)', 'eval(x)', 'lapply(x, print)'):
                    with self.subTest(extra=extra):
                        self.assertEqual(audit_source(source + extra, trust)['status'], 'REVISE')
                mapping = self.fixture(root, original=source, current=source)
                (root / 'mapping.json').write_text(json.dumps(mapping), encoding='utf-8')
                self.assertEqual(audit_mapping(root, 'analysis.R', 'mapping.json')['status'], 'REVISE')
                self.assertEqual(audit_mapping(root, 'analysis.R', 'mapping.json', trusted_helpers=trust)['status'], 'STATIC_OK')

    def test_helper_registration_is_pinned_and_no_missing_file_exemption(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch('agent.review.r_code_review.Path.home', return_value=root):
                self.assertEqual(trusted_official_helpers(), {})
                helper = root / '.agents/skills/nature-figure/scripts/panel_alignment.R'
                helper.parent.mkdir(parents=True)
                helper.write_text('# SYNTHETIC ONLY', encoding='utf-8')
                trust = trusted_official_helpers()
                self.assertEqual(trust, {str(helper.resolve()): hashlib.sha256(helper.read_bytes()).hexdigest()})
                helper.write_text('# REVISED SYNTHETIC ONLY', encoding='utf-8')
                self.assertNotEqual(trust, trusted_official_helpers())

    def test_semicolon_packing_rejected_without_literal_false_positives(self):
        self.assertIn("PACKED_STATEMENTS", [issue["code"] for issue in audit_source("x <- 1; y <- 2")["issues"]])
        self.assertEqual(audit_source('x <- "a;b"\nprint(x) # 分号;\n')["status"], "STATIC_OK")
        self.assertEqual(audit_source('x <- r"(a;b)"\nprint(x)')["status"], "STATIC_OK")

    def test_automatic_column_helpers_rejected_explicit_vector_allowed(self):
        for helper in ("contains", "starts_with", "ends_with", "matches", "where", "everything", "any_of"):
            with self.subTest(helper=helper):
                result = audit_source(f'dplyr::select(data, {helper}("age"))')
                self.assertIn("AUTOMATIC_COLUMNS", [issue["code"] for issue in result["issues"]])
        result = audit_source('main_fields <- c("age", "sex")\nprint(main_fields)\ndata <- dplyr::select(data, all_of(main_fields))\nprint(head(data))')
        self.assertEqual(result["status"], "STATIC_OK")
        self.assertEqual(result["semantic_review"], "PENDING")
        self.assertFalse(result["scientific_acceptance"])

    def fixture(self, root, original=None, current=None):
        original = original or "\n".join(f"x{i} <- {i}" for i in range(1, 11)) + "\n"
        current = current or original
        (root / "source.R").write_text(original, encoding="utf-8")
        (root / "analysis.R").write_text(current, encoding="utf-8")
        mapping = {"version": 1, "script_sha256": hashlib.sha256((root / "analysis.R").read_bytes()).hexdigest(),
                   "modules": [{"id": "m1", "kind": "adapted", "task": "明确任务",
                                "target_lines": [1, len(current.splitlines())],
                                "source_path": "source.R", "source_sha256": hashlib.sha256((root / "source.R").read_bytes()).hexdigest(),
                                "source_lines": [1, len(original.splitlines())]}]}
        return mapping

    def audit(self, root, mapping):
        (root / "mapping.json").write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
        return audit_mapping(root, "analysis.R", "mapping.json")

    def test_exact_ten_percent_allowed_without_semantic_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root, current="\n".join(f"x{i} <- {i if i < 10 else 20}" for i in range(1, 11)) + "\n")
            result = self.audit(root, mapping)
            self.assertEqual(result["status"], "STATIC_OK")
            self.assertEqual(result["modules"][0]["change_ratio"], .1)
            self.assertEqual(result["semantic_review"], "PENDING")
            self.assertFalse(result["scientific_acceptance"])

    def test_above_ten_percent_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root, current="\n".join(f"x{i} <- {i if i < 9 else 20}" for i in range(1, 11)) + "\n")
            self.assertIn("OVER_TEN_PERCENT", [item["code"] for item in self.audit(root, mapping)["issues"]])

    def test_source_and_target_hashes_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root)
            (root / "source.R").write_text("x <- 2", encoding="utf-8")
            self.assertEqual(self.audit(root, mapping)["status"], "REVISE")
            mapping = self.fixture(root)
            (root / "analysis.R").write_text("x <- 2", encoding="utf-8")
            self.assertEqual(self.audit(root, mapping)["status"], "REVISE")

    def test_all_executable_lines_must_be_mapped_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root)
            mapping["modules"][0]["target_lines"] = [1, 9]
            self.assertIn("UNMAPPED_LINES", [item["code"] for item in self.audit(root, mapping)["issues"]])
            mapping["modules"].append(dict(mapping["modules"][0], id="m2"))
            self.assertEqual(self.audit(root, mapping)["status"], "REVISE")

    def test_new_module_requires_reason_and_cannot_dilute_ratio(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root, original="x <- 1\n", current="x <- 2\nprint(x)\n")
            mapping["modules"][0]["target_lines"] = [1, 1]
            mapping["modules"].append({"id": "m2", "kind": "new", "task": "查看结果", "target_lines": [2, 2], "reason": "原段缺少结果查看"})
            result = self.audit(root, mapping)
            self.assertEqual(result["modules"][0]["change_ratio"], 1.0)
            self.assertEqual(result["status"], "REVISE")
            mapping["modules"][1]["reason"] = ""
            self.assertIn("INVALID_MAPPING", [item["code"] for item in self.audit(root, mapping)["issues"]])

    def test_comment_whitespace_not_counted_but_paths_and_literals_are(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root, original='# 原输入\nx <- "a b.csv"\n', current='# 输入\n   x <- "a b.csv" # 输出\n')
            self.assertEqual(self.audit(root, mapping)["modules"][0]["change_ratio"], 0)
            mapping = self.fixture(root, original='x <- "a b.csv"\n', current='x <- "ab.csv"\n')
            self.assertEqual(self.audit(root, mapping)["modules"][0]["change_ratio"], 1)

    def test_deletion_and_insertion_are_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = "\n".join(f"x{i} <- {i}" for i in range(1, 11)) + "\n"
            mapping = self.fixture(root, original=original, current=original + "print(x1)\n")
            self.assertEqual(self.audit(root, mapping)["modules"][0]["changed_code_lines"], 1)
            mapping = self.fixture(root, original=original, current="\n".join(original.splitlines()[:-1]) + "\n")
            self.assertEqual(self.audit(root, mapping)["modules"][0]["changed_code_lines"], 1)

    def test_source_spans_cannot_overlap(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = self.fixture(root)
            mapping["modules"][0]["target_lines"] = [1, 5]
            mapping["modules"].append(dict(mapping["modules"][0], id="m2", target_lines=[6, 10]))
            self.assertEqual(self.audit(root, mapping)["status"], "REVISE")

    def test_malformed_mapping_returns_rejection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.fixture(root)
            self.assertEqual(self.audit(root, ["not an object"])["status"], "REVISE")
            mapping = self.fixture(root)
            mapping["modules"] = ["not a module"]
            self.assertEqual(self.audit(root, mapping)["status"], "REVISE")


if __name__ == "__main__":
    unittest.main()
