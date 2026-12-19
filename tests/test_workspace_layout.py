"""Check that nested code participates in review versioning."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent.core.workspace import stage_task


class WorkspaceLayoutTests(unittest.TestCase):
    def test_nested_sources_are_in_review_receipt(self):
        with TemporaryDirectory() as tmp:
            run = stage_task(tmp, "topic", lambda folder: {})
            receipt = Path(run["output_dir"]) / "阶段任务.json"
            keys = json.loads(receipt.read_text(encoding="utf8"))["input_sha256"]
            self.assertIn("system:agent/analysis/result_ledger.py", keys)
            self.assertIn("system:agent/core/workspace.py", keys)
            self.assertTrue(stage_task(tmp, "topic", lambda folder: {})["reused_task"])
