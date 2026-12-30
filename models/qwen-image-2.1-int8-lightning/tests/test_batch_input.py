"""実行: uv run --with numpy --with pillow python tests/test_batch_input.py"""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

from PIL import Image

MODEL_DIR = Path(__file__).resolve().parents[1]
INPUT = tempfile.TemporaryDirectory()

# ComfyUI本体とPyTorchなしで確認するための最小の代役。
sys.modules["torch"] = types.SimpleNamespace(from_numpy=lambda array: array)
sys.modules["node_helpers"] = types.SimpleNamespace(pillow=lambda function, arg: function(arg))
sys.modules["folder_paths"] = types.SimpleNamespace(
    get_annotated_filepath=lambda name: os.path.join(INPUT.name, name),
    exists_annotated_filepath=lambda name: os.path.exists(os.path.join(INPUT.name, name)))
spec = importlib.util.spec_from_file_location(
    "batch_input", MODEL_DIR / "custom_nodes/ComfyUI-QwenBatchInput/__init__.py")
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)


def job(**changes):
    return {"image": "a.png", "image_name": "photo 01.png", "prompt": "edit", **changes}


class NodeTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        INPUT.cleanup()

    def test_load_returns_image_prompt_and_name(self):
        Image.new("RGBA", (6, 4), (255, 0, 0, 128)).save(os.path.join(INPUT.name, "a.png"))
        self.assertIs(batch.QwenBatchInput.VALIDATE_INPUTS(job()), True)
        pixels, prompt, filename = batch.QwenBatchInput().load(job())
        self.assertEqual(pixels.shape, (1, 4, 6, 3))
        self.assertEqual((prompt, filename), ("edit", "photo 01"))

    def test_exif_rotation_is_applied(self):
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (6, 4)).save(os.path.join(INPUT.name, "r.jpg"), exif=exif)
        self.assertEqual(batch.QwenBatchInput().load(job(image="r.jpg"))[0].shape, (1, 6, 4, 3))

    def test_invalid_jobs_are_rejected(self):
        for value in (None, {}, job(prompt=None), job(image="missing.png")):
            self.assertIsInstance(batch.QwenBatchInput.VALIDATE_INPUTS(value), str)

    def test_output_name_is_safe_for_save_image(self):
        self.assertEqual(batch.output_name("a.b/y%z.png"), "a.b_y_z")
        self.assertEqual(batch.output_name("riri41 (1).jpg"), "riri41 (1)")


class WorkflowTests(unittest.TestCase):
    def test_links_are_consistent(self):
        path = MODEL_DIR / "workflows/Qwen-Image-2.1-NSFWLora-一括生成.json"
        workflow = json.loads(path.read_text(encoding="utf-8"))
        nodes = {node["id"]: node for node in workflow["nodes"]}
        links = {link[0]: link for link in workflow["links"]}
        self.assertEqual(len(links), len(workflow["links"]))
        for link_id, source, source_slot, target, target_slot, kind in links.values():
            output = nodes[source]["outputs"][source_slot]
            self.assertIn(link_id, output["links"])
            self.assertEqual(output["type"], kind)
            self.assertEqual(nodes[target]["inputs"][target_slot]["link"], link_id)
        for node in nodes.values():
            for slot in node["inputs"]:
                if slot["link"] is not None:
                    self.assertIn(slot["link"], links)
        node = nodes[518]
        self.assertEqual([slot["type"] for slot in node["outputs"]], list(batch.QwenBatchInput.RETURN_TYPES))
        self.assertEqual(json.loads(node["widgets_values"][0])["images"], [])


if __name__ == "__main__":
    unittest.main()
