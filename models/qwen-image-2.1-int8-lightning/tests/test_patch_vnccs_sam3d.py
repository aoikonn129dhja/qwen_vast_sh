import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/patch_vnccs_sam3d.py"
spec = importlib.util.spec_from_file_location("patch_vnccs_sam3d", SCRIPT)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)

SOURCE = '''import torch
import torch.nn as nn


class MHRHead(nn.Module):
    def __init__(self, mhr_model_path):
        self.mhr = torch.jit.load(
            mhr_model_path,
            map_location=("cuda" if torch.cuda.is_available() else "cpu"),
        )
'''


def load_head(public=None, private=None):
    """Run the patched constructor against a fake torch."""
    torch = types.ModuleType("torch")
    torch.__version__ = "test"
    torch.jit = types.ModuleType("torch.jit")
    torch.jit._serialization = types.ModuleType("torch.jit._serialization")
    if public:
        torch.jit.load = public
    if private:
        torch.jit._serialization.load = private
    torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    torch.nn = types.ModuleType("torch.nn")
    torch.nn.Module = object
    modules = {
        "torch": torch,
        "torch.jit": torch.jit,
        "torch.jit._serialization": torch.jit._serialization,
        "torch.nn": torch.nn,
    }
    with mock.patch.dict(sys.modules, modules):
        namespace = {"__name__": "mhr_head"}
        exec(patch.apply(SOURCE), namespace)
        return namespace["MHRHead"]("model.pt").mhr


class PatchTest(unittest.TestCase):
    def test_prefers_public_api(self):
        public, private = mock.Mock(), mock.Mock()
        self.assertIs(load_head(public, private), public.return_value)
        public.assert_called_once_with("model.pt", map_location="cpu")
        private.assert_not_called()

    def test_falls_back_when_public_api_is_missing(self):
        private = mock.Mock()
        self.assertIs(load_head(private=private), private.return_value)
        private.assert_called_once_with("model.pt", map_location="cpu")

    def test_reports_missing_loaders(self):
        with self.assertRaisesRegex(RuntimeError, "neither torch.jit.load"):
            load_head()

    def test_apply_is_idempotent_and_reversible(self):
        once = patch.apply(SOURCE)
        self.assertEqual(patch.apply(once), once)
        self.assertEqual(patch.revert(once), SOURCE)

    def test_manual_fix_is_replaced(self):
        manual = SOURCE.replace("torch.jit.load(", "torch.jit._serialization.load(")
        self.assertEqual(patch.revert(manual), SOURCE)
        self.assertEqual(patch.apply(manual), patch.apply(SOURCE))

    def test_revert_keeps_unrelated_edits(self):
        edited = patch.apply(SOURCE) + "# local edit\n"
        self.assertEqual(patch.revert(edited), SOURCE + "# local edit\n")

    def test_unexpected_source_fails_without_writing(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / patch.TARGET
            path.parent.mkdir(parents=True)
            path.write_bytes(b"changed upstream\n")
            with self.assertRaises(SystemExit):
                patch.main(["patch", "apply", root])
            self.assertEqual(path.read_bytes(), b"changed upstream\n")

    def test_missing_checkout(self):
        with tempfile.TemporaryDirectory() as root:
            patch.main(["patch", "revert", root])
            with self.assertRaises(SystemExit):
                patch.main(["patch", "apply", root])


if __name__ == "__main__":
    unittest.main()
