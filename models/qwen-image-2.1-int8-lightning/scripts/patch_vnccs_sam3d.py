"""Patch the pinned VNCCS SAM 3D Body source for PyTorch without torch.jit.load.

Usage: patch_vnccs_sam3d.py {apply|revert} <ComfyUI_VNCCS_Utils directory>

revert undoes only edits known to this script, so runtime_clone_node does not
mistake the patched checkout for a damaged one. Other edits are left alone.
"""
import os
import sys
from pathlib import Path

TARGET = Path("vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py")
ORIGINAL_CALL = "self.mhr = torch.jit.load("
PATCHED_CALL = "self.mhr = _load_mhr_torchscript("
# Manual fix applied to running instances on 2026-12-29.
MANUAL_CALL = "self.mhr = torch.jit._serialization.load("
ANCHOR = "class MHRHead(nn.Module):\n"
HELPER = '''def _load_mhr_torchscript(path, map_location):
    # Some PyTorch builds (seen with 2.16.0+cu132) do not expose torch.jit.load.
    loader = getattr(torch.jit, "load", None)
    if not callable(loader):
        try:
            from torch.jit import _serialization
        except ImportError:
            _serialization = None
        loader = getattr(_serialization, "load", None)
    if not callable(loader):
        raise RuntimeError(
            "Cannot load the SAM 3D Body MHR model: PyTorch "
            f"{torch.__version__} has neither torch.jit.load nor "
            "torch.jit._serialization.load."
        )
    return loader(path, map_location=map_location)


'''


def revert(source):
    return (
        source.replace(HELPER + ANCHOR, ANCHOR)
        .replace(PATCHED_CALL, ORIGINAL_CALL)
        .replace(MANUAL_CALL, ORIGINAL_CALL)
    )


def apply(source):
    source = revert(source)
    for text in (ORIGINAL_CALL, ANCHOR):
        if source.count(text) != 1:
            raise ValueError(f"expected exactly one {text.strip()!r}, found {source.count(text)}")
    return source.replace(ORIGINAL_CALL, PATCHED_CALL).replace(ANCHOR, HELPER + ANCHOR)


def main(argv):
    if len(argv) != 3 or argv[1] not in ("apply", "revert"):
        raise SystemExit(__doc__)
    path = Path(argv[2]) / TARGET
    if argv[1] == "revert" and not path.is_file():
        return  # Not installed yet.
    try:
        source = path.read_bytes().decode("utf-8")
        result = apply(source) if argv[1] == "apply" else revert(source)
    except (OSError, ValueError) as error:
        raise SystemExit(f"ERROR: VNCCS SAM 3D patch failed for {path}: {error}")
    if result != source:
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(result.encode("utf-8"))
        os.replace(temporary, path)
    print(f"VNCCS SAM 3D patch {argv[1]}: {path}")


if __name__ == "__main__":
    main(sys.argv)
