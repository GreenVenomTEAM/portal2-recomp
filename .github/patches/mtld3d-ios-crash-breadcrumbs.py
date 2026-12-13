#!/usr/bin/env python3
"""Initialize and export iOS crash breadcrumbs in the pinned mtld3d native-host build."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
source = root / "native/d3d9metal/src/lib.rs"
text = source.read_text()
marker = "#[unsafe(no_mangle)]\npub unsafe extern \"C\" fn d3d9metal_init(host: *const NativeHost) -> i32 {"
addition = """/// Dump the recent Metal/D3D9 breadcrumb trail into the configured log sink.
///
/// The iOS app owns the process and deliberately does not install mtld3d's
/// Wine signal handler. Its small C crash hook calls this async-signal-safe
/// function before chaining the signal to the previous disposition.
#[unsafe(no_mangle)]
pub extern "C" fn d3d9metal_dump_breadcrumbs() {
    mtld3d_shared::crumb::dump_recent(256);
}

"""
if "fn d3d9metal_dump_breadcrumbs()" not in text:
    if marker not in text:
        raise SystemExit(f"Expected d3d9metal_init insertion point not found in {source}; pinned source layout changed")
    text = text.replace(marker, addition + marker, 1)
    source.write_text(text)
    print(f"Patched {source}")
else:
    print(f"Already patched: {source}")


host = root / "windows/d3d9/src/host.rs"
host_text = host.read_text()
host_marker = "pub fn attach() -> bool {\n"
host_init = "    mtld3d_shared::crumb::init();\n"
if "mtld3d_shared::crumb::init();" not in host_text:
    if host_marker not in host_text:
        raise SystemExit(f"Expected native-host attach insertion point not found in {host}; pinned source layout changed")
    host_text = host_text.replace(host_marker, host_marker + host_init, 1)
    host.write_text(host_text)
    print(f"Initialized breadcrumb ring in {host}")
else:
    print(f"Breadcrumb ring already initialized in {host}")
