"""実行: uv run --no-project --with numpy --with pillow --with aiohttp python tests/test_batch_input.py"""
import asyncio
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
    exists_annotated_filepath=lambda name: os.path.exists(os.path.join(INPUT.name, name)),
    get_temp_directory=lambda: INPUT.name)
sys.modules["nodes"] = types.SimpleNamespace(NODE_CLASS_MAPPINGS={})
sys.modules["server"] = types.SimpleNamespace(PromptServer=types.SimpleNamespace(
    instance=types.SimpleNamespace(routes=types.SimpleNamespace(post=lambda path: lambda function: function))))
spec = importlib.util.spec_from_file_location(
    "batch_input", MODEL_DIR / "custom_nodes/ComfyUI-QwenBatchInput/__init__.py")
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)


def job(**changes):
    return {"image": "a.png", "image_name": "photo 01.png", "prompt": "edit", **changes}


def tearDownModule():
    INPUT.cleanup()


class NodeTests(unittest.TestCase):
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
        self.assertEqual(batch.output_name("sample (1).jpg"), "sample (1)")


class PoseTests(unittest.TestCase):
    def setUp(self):
        class Studio:
            def generate(self, pose_data="{}", camera_prompt="", unique_id=None):
                return json.loads(pose_data), unique_id

        self.studio = Studio
        batch.nodes.NODE_CLASS_MAPPINGS["VNCCS_PoseStudio"] = Studio

    def receive(self, content):
        path = os.path.join(INPUT.name, "vnccs_debug_12_508_abc.json")
        Path(path).write_text(json.dumps(content), encoding="utf-8")

        async def body():
            return {"node_id": "12:508", "token": "abc"}

        response = asyncio.run(batch.receive_pose(types.SimpleNamespace(json=body)))
        self.assertFalse(os.path.exists(path))
        return response.status, json.loads(response.text)

    def test_each_job_uses_the_pose_saved_at_submission(self):
        ids = []
        for image in ("first", "second"):
            status, result = self.receive({"captured_images": [image], "node_id": "x", "sync_token": image})
            self.assertEqual(status, 200)
            ids.append(result["id"])
        for pose_id, image in zip(ids, ("first", "second")):
            text = json.dumps({"captured_images": ["other tab"], batch.POSE_KEY: pose_id})
            data, unique_id = self.studio().generate(pose_data=text, unique_id="508")
            self.assertEqual((data, unique_id), ({"captured_images": [image]}, None))
        data, unique_id = self.studio().generate(pose_data='{"a": 1}', unique_id="508")
        self.assertEqual((data, unique_id), ({"a": 1}, "508"))
        with self.assertRaisesRegex(RuntimeError, "もう一度"):
            self.studio().generate(pose_data=json.dumps({batch.POSE_KEY: "0" * 64}))
        with self.assertRaises(ValueError):
            self.studio().generate(pose_data=json.dumps({batch.POSE_KEY: "../secret"}))

    def test_browser_errors_are_returned(self):
        self.assertEqual(self.receive({"sync_error": "not ready"}), (500, {"error": "not ready"}))


class WorkflowTests(unittest.TestCase):
    def test_links_are_consistent(self):
        path = MODEL_DIR / "workflows/一括生成Qwen-Image-2.1-NSFWLora.json"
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
