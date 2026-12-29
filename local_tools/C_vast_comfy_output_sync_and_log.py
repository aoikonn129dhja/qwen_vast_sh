#!/usr/bin/env python3
"""Same sync tool as vast_comfy_output_sync_and_log.py, saving to the C drive."""
from __future__ import annotations

import sys
from pathlib import Path

import vast_comfy_output_sync_and_log as sync

sync.OUTPUT_DIR = Path(r"C:\Users\amami\Downloads\vast_temp")


if __name__ == "__main__":
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] != "--salad"):
        raise SystemExit("Usage: python C_vast_comfy_output_sync_and_log.py [--salad]")
    raise SystemExit(sync.main(salad="--salad" in sys.argv[1:]))
