#!/usr/bin/env python3
"""Move weights that custom nodes saved inside a ComfyUI instance to shared storage.

Weights inside the instance block pinned ComfyUI updates and are lost with it.
Existing shared files are never replaced; a conflicting file stays where it is.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys

# comfyui_controlnet_aux ignores ComfyUI's models directory.
AUX_CHECKPOINTS = Path("custom_nodes/comfyui_controlnet_aux/ckpts")


def tracked_files(comfy_dir: Path) -> set[Path] | None:
    """Files of the ComfyUI checkout itself, or None when that is unknown."""
    if not (comfy_dir / ".git").exists():
        return None
    result = subprocess.run(["git", "-C", str(comfy_dir), "ls-files", "-z", "--", "models"],
                            capture_output=True)
    if result.returncode:
        return None
    return {comfy_dir / name for name in result.stdout.decode("utf-8").split("\0") if name}


def move_tree(source: Path, destination: Path, keep: set[Path]) -> None:
    for path in sorted(source.rglob("*")):
        if path.is_symlink() or not path.is_file() or path in keep:
            continue
        target = destination / path.relative_to(source)
        if target.exists() or target.is_symlink():
            print(f"Kept in the instance; shared file already exists: {path}", flush=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path, target)
        print(f"Moved to shared models: {target}", flush=True)
    for path in sorted(source.rglob("*"), reverse=True):
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            path.rmdir()


def share_models(comfy_dir: Path, shared_models: Path) -> None:
    tracked = tracked_files(comfy_dir)
    models = comfy_dir / "models"
    if tracked is not None and models.is_dir() and not models.is_symlink():
        # Only per-node folders. A loose file directly below models/ is unexpected.
        for folder in sorted(models.iterdir()):
            if folder.is_dir() and not folder.is_symlink():
                move_tree(folder, shared_models / folder.name, tracked)

    checkpoints = comfy_dir / AUX_CHECKPOINTS
    if checkpoints.parent.is_dir() and not checkpoints.is_symlink():
        shared = shared_models / "controlnet_aux"
        if checkpoints.is_dir():
            move_tree(checkpoints, shared, set())
            if any(checkpoints.iterdir()):
                return
            checkpoints.rmdir()
        shared.mkdir(parents=True, exist_ok=True)
        checkpoints.symlink_to(shared, target_is_directory=True)


if __name__ == "__main__":
    share_models(Path(sys.argv[1]), Path(sys.argv[2]))
