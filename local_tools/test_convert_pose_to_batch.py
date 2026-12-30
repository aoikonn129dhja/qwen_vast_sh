"""実行: python local_tools/test_convert_pose_to_batch.py"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import convert_pose_to_batch as tool

SOURCE = (Path(__file__).resolve().parents[1] /
          "models/qwen-image-2.1-int8-lightning/workflows/Qwen-Image-2.1-VNCCS-ポーズスタジオ.json")


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.before = json.loads(SOURCE.read_text(encoding="utf-8"))

    def test_only_the_loader_changes_and_links_stay_valid(self):
        after = copy.deepcopy(self.before)
        self.assertIsNone(tool.convert(after))
        self.assertEqual(after["links"], self.before["links"])
        changed = [new for old, new in zip(self.before["nodes"], after["nodes"]) if old != new]
        self.assertEqual([node["type"] for node in changed], ["QwenBatchInput"])
        self.assertEqual([(slot["name"], slot["type"]) for slot in changed[0]["outputs"]],
                         [("image", "IMAGE"), ("prompt", "STRING"), ("filename", "STRING")])
        nodes = {node["id"]: node for node in after["nodes"]}
        for link_id, source, slot, target, target_slot, kind in after["links"]:
            self.assertIn(link_id, nodes[source]["outputs"][slot]["links"])
            self.assertEqual(nodes[source]["outputs"][slot]["type"], kind)
            self.assertEqual(nodes[target]["inputs"][target_slot]["link"], link_id)
        self.assertEqual(tool.convert(after), "変換済み")

    def test_unsupported_workflows_are_unchanged(self):
        masked, doubled, other = (copy.deepcopy(self.before) for _ in range(3))
        loader = next(node for node in masked["nodes"] if node["type"] == "LoadImageWithFilename")
        loader["outputs"][1]["links"] = [999]
        doubled["nodes"].append(copy.deepcopy(loader))
        other["nodes"] = [node for node in other["nodes"] if node["type"] != "VNCCS_PoseStudio"]
        for workflow in (masked, doubled, other, [], {"a": 1}):
            original = copy.deepcopy(workflow)
            self.assertIsInstance(tool.convert(workflow), str)
            self.assertEqual(workflow, original)

    def test_command_converts_every_match_in_the_current_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("ポーズ1.json", "ポーズ2.json"):
                (root / name).write_bytes(SOURCE.read_bytes())
            (root / "other.json").write_text("{}", encoding="utf-8")
            (root / "broken.json").write_text("{", encoding="utf-8")
            result = subprocess.run([sys.executable, "-X", "utf8", tool.__file__], cwd=root,
                                    capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 1)
            self.assertIn("変換 2件 / 対象外 1件 / 失敗 1件", result.stdout)
            for name in ("ポーズ1.json", "ポーズ2.json"):
                types = [node["type"] for node in json.loads((root / name).read_text(encoding="utf-8"))["nodes"]]
                self.assertIn("QwenBatchInput", types)
            self.assertEqual((root / "other.json").read_text(encoding="utf-8"), "{}")
            self.assertEqual(len(list(root.iterdir())), 4)


if __name__ == "__main__":
    unittest.main()
