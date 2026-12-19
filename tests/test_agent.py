"""控制层关键边界检查；模拟数据不构成研究证据。"""
import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("ukb_control", ROOT / "agent" / "cli.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)
from agent.delivery.documents import patch_document, sha256
from agent.literature import pubmed


class BoundaryTests(unittest.TestCase):
    def test_incomplete_delivery_fails(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(control, "ROOT", Path(directory)):
            with self.assertRaisesRegex(ValueError, "交付不完整"):
                control.validate_delivery("UKB001")

    def test_invalid_project_cannot_escape_workspace(self):
        with self.assertRaises(ValueError):
            control.project_root("../../outside")

    def test_lock_prevents_parallel_mutation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(control, "ROOT", Path(directory)):
            with control.TaskLock():
                with self.assertRaises(RuntimeError):
                    with control.TaskLock():
                        self.fail("重复任务不应取得锁")
            self.assertFalse((Path(directory) / "状态/任务锁.json").exists())

    def test_template_preserves_package_parts(self):
        reference = ROOT / "模板/Frontiers_指定参考原件.docx"
        original_hash = sha256(reference)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sample.docx"
            patch_document(reference, [dict(role="title", text="[INSERT TITLE]"),
                                      dict(role="body", text="[INSERT BODY]")], output)
            self.assertEqual(original_hash, sha256(reference))
            with zipfile.ZipFile(reference) as source, zipfile.ZipFile(output) as result:
                self.assertEqual(set(source.namelist()), set(result.namelist()))
                for name in source.namelist():
                    if name != "word/document.xml":
                        self.assertEqual(source.read(name), result.read(name), name)
            visible = control.docx_text(output)
            self.assertNotIn("CRD420261430616", visible)
            self.assertNotIn("Ruiheng", visible)

    def test_pubmed_mismatched_ids_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".secrets").mkdir()
            (root / "配置").mkdir()
            (root / ".secrets/ncbi_api_key.txt").write_text("FAKE_TEST_KEY")
            (root / "配置/PubMed检索式.csv").write_text(
                "query_id,purpose,term,retmax\nQ01,test,lung,1\n", encoding="utf-8")
            search = json.dumps(dict(esearchresult=dict(count="1", idlist=["1"]))).encode()
            fetch = b"<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>2</PMID></MedlineCitation></PubmedArticle></PubmedArticleSet>"
            with patch.object(pubmed, "request", side_effect=[search, fetch]):
                with self.assertRaisesRegex(RuntimeError, "PMID"):
                    pubmed.search(root)
            self.assertFalse((root / "资料/PubMed/最近完成目录.txt").exists())

    def test_package_whitelist_excludes_secrets_and_individual_data(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(control, "ROOT", Path(directory)):
            root = Path(directory)
            project = root / "项目/UKB001"
            (project / "交付").mkdir(parents=True)
            (project / "交付/manuscript.docx").write_bytes(b"verified test artifact")
            (project / "代码").mkdir()
            (project / "代码/analysis.R").write_text('print(1)\n',encoding='utf-8')
            (project / "内部数据").mkdir()
            (project / "内部数据/private.csv").write_text("private")
            (root / ".secrets").mkdir()
            (root / ".secrets/ncbi_api_key.txt").write_text("FAKE_TEST_KEY")
            with patch.object(control, "validate_delivery", return_value=dict(files=["manuscript.docx"])):
                result = control.package_delivery("UKB001")
            with zipfile.ZipFile(result["package"]) as archive:
                self.assertEqual(archive.namelist(), ["UKB001/manuscript.docx"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
