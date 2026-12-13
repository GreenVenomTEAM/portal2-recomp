#!/usr/bin/env python3
"""Tune mtld3d's retained texture-version pool for iOS memory pressure."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
source = root / "windows/core/src/texture_versions.rs"
text = source.read_text()

old_budget = "            pressure_above: working_set / 4 * VERSION_POOL_PRESSURE_QUARTERS,"
new_budget = """            // iOS reports memory pressure well before Metal reaches the
            // desktop-oriented 75% working-set line. Start returning spare
            // texture versions at one third of the recommended working set.
            pressure_above: if cfg!(target_os = "ios") {
                working_set / 3
            } else {
                working_set / 4 * VERSION_POOL_PRESSURE_QUARTERS
            },"""
if new_budget not in text:
    if text.count(old_budget) != 1:
        raise SystemExit("texture_versions.rs: expected one VersionBudget pressure threshold anchor")
    text = text.replace(old_budget, new_budget, 1)

old_log = """            "texture versions: {} MiB of GPU memory allocated, past the {} MiB pressure \\
             line; the rename pool parks nothing and gives its spares back",
            allocated >> 20,
            self.budget.pressure_above >> 20,"""
new_log = """            "texture versions: {} MiB of GPU memory allocated, past the {} MiB pressure \\
             line; returning spares ({} MiB parked, {} MiB already queued, {} textures with spares)",
            allocated >> 20,
            self.budget.pressure_above >> 20,
            self.parked_bytes >> 20,
            self.doomed_bytes >> 20,
            self.with_spares.len(),"""
if new_log not in text:
    if text.count(old_log) != 1:
        raise SystemExit("texture_versions.rs: expected one pressure diagnostic log anchor")
    text = text.replace(old_log, new_log, 1)

source.write_text(text)
print("Patched iOS texture-version pressure threshold to 1/3 of the recommended working set.")
print("Pressure diagnostics now include parked and queued texture-version bytes.")
