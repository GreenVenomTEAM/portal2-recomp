#!/usr/bin/env python3
"""Increase the pinned mtld3d memory-watch sampling cadence for iOS diagnostics."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
source = root / "windows/d3d9/src/device/mem_watch.rs"
text = source.read_text()

replacements = {
    "const SAMPLE_EVERY: u32 = 600;": "const SAMPLE_EVERY: u32 = 120;",
    "const REPORT_EVERY_SAMPLES: u32 = 2;": "const REPORT_EVERY_SAMPLES: u32 = 1;",
}
for old, new in replacements.items():
    if new in text:
        continue
    if old not in text:
        raise SystemExit(f"Expected memory-watch setting not found in {source}: {old}")
    text = text.replace(old, new, 1)

source.write_text(text)
print("Patched mtld3d memory watch: detailed per-renderer snapshot every 120 presents.")
