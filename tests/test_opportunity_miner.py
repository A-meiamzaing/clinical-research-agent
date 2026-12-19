import copy
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.research.opportunity_miner import run


class OpportunityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "科研数据agent"
        (self.root / "配置").mkdir(parents=True)
        (self.root / "资料").mkdir()
        self.config = json.loads((ROOT / "配置/选题维度.json").read_text(encoding="utf-8"))
        self.config["existing_projects_root"] = self.temp.name
        self.write_config(self.config)
        self.write_csv(self.root / "资料/输入文件.csv", ["file", "path"],
            [{"file": f, "path": str(Path(self.temp.name) / f)} for f in self.config["allowed_files"]])
        self.write_csv(self.root / "配置/项目队列.csv", ["project_id", "title", "status"],
            [{"project_id": "UKB001", "title": "炎症", "status": "CANDIDATE"}])
        self.all_fields = sorted({(file, column) for block in self.config["blocks"]
            for file, columns in block["required"].items() for column in columns})
        self.write_fields(self.all_fields)

    def tearDown(self):
        self.temp.cleanup()

    def write_config(self, value):
        (self.root / "配置/选题维度.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def write_csv(self, path, fields, rows):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def write_fields(self, fields):
        self.write_csv(self.root / "资料/字段目录.csv", ["file", "column"],
            [dict(file=f, column=c) for f, c in fields])

    def test_only_metadata_is_opened(self):
        original = Path.open
        allowed_inputs = {"字段目录.csv", "输入文件.csv", "选题维度.json"}
        opened = []

        def guarded(path, mode="r", *args, **kwargs):
            if "r" in mode:
                opened.append(path.name)
                if path.name not in allowed_inputs:
                    raise AssertionError("不应读取个人数据或其他研究文件")
            return original(path, mode, *args, **kwargs)

        with patch.object(Path, "open", guarded):
            result = run(self.root, Path(self.temp.name) / "out")
        self.assertEqual(result["candidate_count"], 0)
        self.assertEqual(result['candidate_generation'], 'NOT_RUN')
        self.assertEqual(result["approved_count"], 0)
        self.assertNotIn("ukbdata.csv", opened)
        self.assertNotIn('项目队列.csv', opened)

    def test_missing_fields_never_claim_feasible(self):
        self.write_fields([("ukbdata.csv", "eid")])
        out = Path(self.temp.name) / "out"
        result = run(self.root, out)
        self.assertEqual(result["field_supported_only"], 0)
        blocks = json.loads((out / '字段能力.json').read_text(encoding='utf-8'))['blocks']
        self.assertTrue(any(b['missing_fields'] for b in blocks))

    def test_legacy_question_list_does_not_drive_discovery_or_require_ten(self):
        config = copy.deepcopy(self.config)
        config['questions'] = [{'title': '旧题或排除题也不进入发现'}]
        self.write_config(config)
        result = run(self.root, Path(self.temp.name) / 'out')
        self.assertEqual(result['candidate_count'], 0)

    def test_unheld_file_rejected(self):
        self.write_csv(self.root / "资料/输入文件.csv", ["file", "path"],
            [dict(file="proteome.csv", path="nope")])
        with self.assertRaisesRegex(ValueError, "未获准"):
            run(self.root, Path(self.temp.name) / "out")

    def test_existing_project_overlap_is_not_novelty(self):
        (self.root / '配置/项目队列.csv').unlink()
        out = Path(self.temp.name) / 'out'
        result = run(self.root, out)
        self.assertFalse((out / '既有项目与重叠提醒.json').exists())
        self.assertEqual(result["approved_count"], 0)

    def test_output_not_overwritten(self):
        out = Path(self.temp.name) / "out"
        run(self.root, out)
        with self.assertRaises(FileExistsError):
            run(self.root, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
