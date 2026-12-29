from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared_models import share_models


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@unittest.skipIf(sys.platform == "win32", "symlinks require Linux")
class ShareModelsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.comfy = Path(temporary.name) / "instance/ComfyUI"
        self.shared = Path(temporary.name) / "shared/models"
        self.shared.mkdir(parents=True)
        self.tracked = write(self.comfy / "models/configs/v1.yaml", "tracked")
        for command in (["init", "-q"], ["add", "."],
                        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(self.comfy), *command], check=True)

    def test_node_weights_move_and_tracked_files_stay(self):
        write(self.comfy / "models/sam3dbody/assets/mhr.pt", "weights")
        for _ in range(2):
            share_models(self.comfy, self.shared)
        self.assertEqual((self.shared / "sam3dbody/assets/mhr.pt").read_text(), "weights")
        self.assertFalse((self.comfy / "models/sam3dbody/assets").exists())
        self.assertEqual(self.tracked.read_text(), "tracked")

    def test_existing_shared_file_is_not_replaced(self):
        local = write(self.comfy / "models/sam3dbody/model.ckpt", "local")
        shared = write(self.shared / "sam3dbody/model.ckpt", "shared")
        share_models(self.comfy, self.shared)
        self.assertEqual((local.read_text(), shared.read_text()), ("local", "shared"))

    def test_loose_model_file_stays(self):
        loose = write(self.comfy / "models/embedded.safetensors", "loose")
        share_models(self.comfy, self.shared)
        self.assertEqual(loose.read_text(), "loose")

    def test_dwpose_checkpoints_move_and_later_downloads_are_shared(self):
        node = self.comfy / "custom_nodes/comfyui_controlnet_aux"
        write(node / "ckpts/yzd-v/DWPose/yolox_l.onnx", "yolox")
        for _ in range(2):
            share_models(self.comfy, self.shared)
        self.assertEqual((node / "ckpts/yzd-v/DWPose/yolox_l.onnx").read_text(), "yolox")
        write(node / "ckpts/new.onnx", "new")
        self.assertEqual((self.shared / "controlnet_aux/new.onnx").read_text(), "new")


if __name__ == "__main__":
    unittest.main()
