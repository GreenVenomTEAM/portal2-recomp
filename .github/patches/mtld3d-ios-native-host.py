#!/usr/bin/env python3
"""Port the iOS native-host glue onto the pinned upstream mtld3d tree."""
from pathlib import Path
import re
import subprocess
import sys

root = Path(sys.argv[1]).resolve()
glue_ref = sys.argv[2]

def read(rel):
    return (root / rel).read_text()

def write(rel, content):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)

def patch(rel, old, new):
    content = read(rel)
    if new in content:
        return
    if old not in content:
        raise SystemExit(f"{rel}: patch anchor not found: {old[:100]!r}")
    write(rel, content.replace(old, new, 1))

def glue_file(rel):
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"{glue_ref}:{rel}"],
        check=True, capture_output=True, text=True,
    )
    write(rel, result.stdout)

for rel in (
    "windows/core/src/native_host.rs",
    "unix/unix/src/metal/host_layer.rs",
    "native/Cargo.toml",
    "native/d3d9metal/Cargo.toml",
    "native/d3d9metal/build.rs",
    "native/d3d9metal/src/lib.rs",
):
    glue_file(rel)

# The modern upstream D3D9 host glue installs a Lock-memory callback backed by
# mtld3d-lock-memory. iOS intentionally has no such dependency or Mach VM heap:
# use the system allocator and initialize the native host without that callback.
write("windows/d3d9/src/host.rs", r'''pub fn attach() -> bool {
    crate::platform::init_once();
    true
}

pub const fn pin_image() {}
''')

patch(
    "native/d3d9metal/src/lib.rs",
    "    d3d9::host::attach();",
    """    if !d3d9::host::attach() {
        return -4;
    }""",
)

native_manifest = read("native/Cargo.toml")
native_manifest = native_manifest.replace('version = "0.15.1"', 'version = "0.19.0"')
native_manifest = native_manifest.replace('rust-version = "1.99"', 'rust-version = "1.100"')
write("native/Cargo.toml", native_manifest)

patch(
    "windows/core/Cargo.toml",
    'disk-cache = ["dep:zstd"]',
    """disk-cache = ["dep:zstd"]
native-host = []""",
)
core_lib = read("windows/core/src/lib.rs")
if "pub mod native_host;" not in core_lib:
    core_lib += """
#[cfg(feature = "native-host")]
pub mod native_host;
"""
    write("windows/core/src/lib.rs", core_lib)

unix_manifest = read("unix/unix/Cargo.toml")
unix_manifest = unix_manifest.replace('objc2-app-kit = { workspace = true }\n', '')
unix_manifest = unix_manifest.replace('snmalloc-rs = { workspace = true }\n', '')
if "native-host = [" not in unix_manifest:
    unix_manifest += """
[features]
native-host = ["mtld3d-core/native-host"]
"""
if 'target_os = "macos"' not in unix_manifest:
    unix_manifest += """
[target.'cfg(target_os = "macos")'.dependencies]
objc2-app-kit = { workspace = true }
"""
if 'target_os = "ios"' not in unix_manifest:
    unix_manifest += """
[target.'cfg(not(target_os = "ios"))'.dependencies]
snmalloc-rs = { workspace = true }
"""
write("unix/unix/Cargo.toml", unix_manifest)

patch(
    "unix/unix/src/lib.rs",
    """#[global_allocator]
static ALLOCATOR: snmalloc_rs::SnMalloc = snmalloc_rs::SnMalloc;""",
    """#[cfg(not(target_os = "ios"))]
#[global_allocator]
static ALLOCATOR: snmalloc_rs::SnMalloc = snmalloc_rs::SnMalloc;"""
)

patch(
    "windows/d3d9/src/device/mem_watch.rs",
    """    let stats = snmalloc_rs::SnMalloc::memory_stats();
    HeapFigures {
        committed: stats.current_memory_usage as u64,
        committed_peak: stats.peak_memory_usage as u64,""",
    """    #[cfg(not(target_os = "ios"))]
    let (committed, committed_peak) = {
        let stats = snmalloc_rs::SnMalloc::memory_stats();
        (stats.current_memory_usage as u64, stats.peak_memory_usage as u64)
    };
    #[cfg(target_os = "ios")]
    let (committed, committed_peak) = (0, 0);
    HeapFigures {
        committed,
        committed_peak,"""
)

patch(
    "unix/unix/build.rs",
    """    let target = std::env::var("TARGET").unwrap();
    if !target.contains("apple") || native_d3d {
        return;
    }""",
    """    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    if target_os != "macos" || native_d3d {
        return;
    }""",
)

# iOS is always a native host target. Do not rely on an inherited environment
# flag to select the native D3D path in Cargo build scripts.
patch(
    "unix/unix/build.rs",
    """    let native_d3d = std::env::var("MTLD3D_NATIVE_D3D").is_ok_and(|v| !v.is_empty() && v != "0");
    if native_d3d {
        println!("cargo:rustc-cfg=native_d3d");
    }""",
    """    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let native_d3d = target_os == "ios"
        || std::env::var("MTLD3D_NATIVE_D3D").is_ok_and(|v| !v.is_empty() && v != "0");
    if native_d3d {
        println!("cargo:rustc-cfg=native_d3d");
    }"""
)

patch(
    "windows/d3d9/build.rs",
    """    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        native_d3d_set();
    }""",
    """    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    if target_os != "windows" && target_os != "ios" {
        native_d3d_set();
    }"""
)

d3d9_manifest = read("windows/d3d9/Cargo.toml")
# This workspace links d3d9 into native/d3d9metal, which owns the exported
# mtld3d_unix_call dispatcher. Building d3d9 as a standalone cdylib as well
# creates a second, incomplete linkage unit with that symbol unresolved.
# Keep d3d9 as an rlib here; d3d9metal is the final native static library.
d3d9_manifest = d3d9_manifest.replace('crate-type = ["cdylib"]', 'crate-type = ["rlib"]')
d3d9_manifest = d3d9_manifest.replace('snmalloc-rs = { workspace = true }\n', '')
d3d9_manifest = d3d9_manifest.replace('objc2-app-kit = { workspace = true }\n', '')
d3d9_manifest = d3d9_manifest.replace('mtld3d-lock-memory = { workspace = true }\n', '')
if 'target_os = "ios"' not in d3d9_manifest:
    d3d9_manifest += """
[target.'cfg(not(target_os = "ios"))'.dependencies]
snmalloc-rs = { workspace = true }
"""
if 'target_os = "macos"' not in d3d9_manifest:
    d3d9_manifest += """
[target.'cfg(target_os = "macos")'.dependencies]
objc2-app-kit = { workspace = true }
mtld3d-lock-memory = { workspace = true }
"""
write("windows/d3d9/Cargo.toml", d3d9_manifest)

patch(
    "windows/d3d9/src/platform.rs",
    """#[cfg_attr(windows, path = "platform/win32.rs")]
#[cfg_attr(not(windows), path = "platform/native.rs")]
mod imp;""",
    """#[cfg_attr(windows, path = "platform/win32.rs")]
#[cfg_attr(target_os = "ios", path = "platform/ios.rs")]
#[cfg_attr(all(not(windows), not(target_os = "ios")), path = "platform/native.rs")]
mod imp;""",
)
platform_rs = read("windows/d3d9/src/platform.rs")
if "pub(crate) use imp::{direct3d_create9, init_once, set_lock_memory_source};" not in platform_rs:
    platform_rs += """
#[cfg(target_os = "ios")]
pub(crate) use imp::{direct3d_create9, init_once, set_lock_memory_source};
"""
    write("windows/d3d9/src/platform.rs", platform_rs)

ios_platform = read("windows/d3d9/src/platform/native.rs")
ios_platform = ios_platform.replace('#[path = "native/cursor.rs"]', '#[path = "ios/cursor.rs"]')
ios_platform = ios_platform.replace('#[path = "native/fullscreen.rs"]', '#[path = "ios/fullscreen.rs"]')
ios_platform = ios_platform.replace('#[path = "native/view.rs"]', '#[path = "ios/view.rs"]')
ios_platform = ios_platform.replace("fn init_once()", "pub(crate) fn init_once()", 1)
# iOS has no exclusive display-mode switching, but fullscreen D3D requests
# must still be accepted: UIKit owns the screen and the iOS fullscreen shim
# deliberately keeps the existing host view/layer without changing its mode.
old_fullscreen_policy = """/// Exclusive fullscreen is not offered: `CreateDevice` and `Reset` refuse `Windowed = FALSE`.
pub const fn exclusive_fullscreen() -> bool {
    false
}"""
new_fullscreen_policy = """/// Accept D3D fullscreen requests; UIKit owns the display mode on iOS.
pub const fn exclusive_fullscreen() -> bool {
    true
}"""
if new_fullscreen_policy not in ios_platform:
    if old_fullscreen_policy not in ios_platform:
        raise SystemExit("platform/native.rs: exclusive_fullscreen policy anchor not found")
    ios_platform = ios_platform.replace(old_fullscreen_policy, new_fullscreen_policy, 1)
old_dispatch = """pub unsafe fn dispatch_unix_call(code: u32, args: *mut c_void) -> i32 {
    let handler =
        mtld3d_unix::DISPATCH_TABLE[usize::try_from(code).expect("a u32 thunk code fits usize")];
    // SAFETY: the caller's contract is the handler's.
    unsafe { handler(args) }
}"""
new_dispatch = """pub unsafe fn dispatch_unix_call(code: u32, args: *mut c_void) -> i32 {
    // SAFETY: the native wrapper owns thunk dispatch and releases the guest gate around waits.
    unsafe { mtld3d_unix_call(code, args) }
}"""
if new_dispatch not in ios_platform:
    if old_dispatch not in ios_platform:
        raise SystemExit("platform/native.rs: dispatch_unix_call anchor not found")
    ios_platform = ios_platform.replace(old_dispatch, new_dispatch, 1)
ios_platform = ios_platform.replace(
    'use crate::{LOG_TARGET, create9, create9_ex, surface::SurfaceDcSource};',
    """use crate::{LOG_TARGET, create9, create9_ex, surface::SurfaceDcSource};

unsafe extern "C" {
    fn mtld3d_unix_call(code: u32, args: *mut c_void) -> i32;
}""",
    1,
)
# iOS has no host-provided Lock address-space heap; use the system allocator.
ios_platform = ios_platform.replace(
    "use mtld3d_lock_memory::{LockHeap, Reserve};",
    """type Reserve = unsafe extern "C" fn(user: *mut c_void, len: usize, align: usize) -> *mut c_void;""",
    1,
)
ios_platform = ios_platform.replace(
    "    // SAFETY: the caller's contract is the one the heap relies on.\n    if unsafe { mtld3d_lock_memory::set_source(reserve, user) } {\n        D3D_OK\n    } else {\n        D3DERR_INVALIDCALL\n    }",
    """    let _ = (reserve, user);
    D3DERR_INVALIDCALL""",
    1,
)
ios_platform = ios_platform.replace(
    """pub fn lock_pages() -> PageSource {
    if mtld3d_lock_memory::has_source() {
        PageSource::Heap(&LockHeap)
    } else {
        PageSource::Global
    }
}""",
    """pub fn lock_pages() -> PageSource {
    PageSource::Global
}""",
    1,
)
ios_platform = ios_platform.replace(
    "    let host_lock_memory = mtld3d_lock_memory::seal();",
    "    let host_lock_memory = false;",
    1,
)
ios_platform = ios_platform.replace(
    """            if host_lock_memory {
                "from the host's source"
            } else {
                "from the global allocator"
            },""",
    """            if host_lock_memory {
                "from the host's source"
            } else {
                "from the iOS system allocator"
            },""",
    1,
)
write("windows/d3d9/src/platform/ios.rs", ios_platform)

write("windows/d3d9/src/platform/ios/view.rs", r'''use core::{
    ffi::c_void,
    sync::atomic::{AtomicU64, Ordering},
};

use mtld3d_core::native_host;
use mtld3d_shared::mtl::ClientSurfaceRequest;

use crate::LOG_TARGET;

pub fn is_device_window(window: *mut c_void) -> bool {
    if window.is_null() {
        return true;
    }
    let valid = native_host::get()
        .and_then(|host| host.metal_layer(window as usize))
        .is_some();
    if !valid {
        log::warn!(
            target: LOG_TARGET,
            "device window {window:p} has no host CAMetalLayer → INVALIDCALL",
        );
    }
    valid
}

pub fn client_size(window: *mut c_void, resize: Option<&AtomicU64>) -> Option<(u32, u32)> {
    if window.is_null() {
        return None;
    }
    let host = native_host::get()?;
    let (_, width, height) = host.metal_layer(window as usize)?;
    if let Some(word) = resize {
        drop_resize(word);
    }
    if width == 0 || height == 0 {
        log::warn!(
            target: LOG_TARGET,
            "host CAMetalLayer for window {window:p} has an empty drawable ({width}x{height})",
        );
        return None;
    }
    Some((width, height))
}

pub fn ask_missed_resize(
    window: *mut c_void,
    measured: Option<(u32, u32)>,
    word: &AtomicU64,
) {
    if window.is_null() {
        return;
    }
    let Some(host) = native_host::get() else {
        return;
    };
    let pixels = host
        .metal_layer(window as usize)
        .map(|(_, width, height)| (width, height));
    if pixels == measured {
        return;
    }
    ClientSurfaceRequest::CLIENT_AREA_CHANGED.add_to_word(word, pixels);
}

pub fn drop_resize(word: &AtomicU64) {
    word.fetch_and(!ClientSurfaceRequest::RESIZE, Ordering::AcqRel);
}
''')

write("windows/d3d9/src/platform/ios/cursor.rs", r'''use core::{ffi::c_void, fmt, ptr::NonNull};

use mtld3d_core::cursor::BitmapLayout;
use mtld3d_shared::{
    MetalHandle,
    mtl::ClientSurfaceRequest,
    mtl_handle::NSViewKind,
};

use crate::{
    device::{DeviceInner, cursor::DisplaySinks},
    platform::cursor::SystemCursorOps,
};

use super::view;

#[derive(Clone, Copy)]
pub struct CursorImage(Option<NonNull<c_void>>);

impl fmt::Pointer for CursorImage {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let pointer = self.0.map_or(core::ptr::null_mut(), NonNull::as_ptr);
        fmt::Pointer::fmt(&pointer, f)
    }
}

pub const fn current_thread_id() -> u32 {
    0
}

pub struct SystemCursor {
    view: *mut c_void,
}

impl SystemCursor {
    pub const HAS_OVERLAY: bool = false;

    pub fn new(view: *mut c_void) -> Self {
        Self { view }
    }

    pub const fn window(&self) -> *mut c_void {
        self.view
    }

    pub const fn set_window(&mut self, view: *mut c_void) {
        self.view = view;
    }

    pub fn present_client_surface(
        view_handle: MetalHandle<NSViewKind>,
        reasons: ClientSurfaceRequest,
        pixels: Option<(u32, u32)>,
    ) -> Option<(u32, u32)> {
        if !reasons.intersects(ClientSurfaceRequest::CLIENT_AREA_CHANGED) {
            return None;
        }
        log::debug!(
            "view {view_handle:?} resized ({reasons:?}): {pixels:?} pixels",
        );
        pixels
    }

    pub fn drop_pending_resize(sinks: &DisplaySinks) {
        view::drop_resize(sinks.client_surface_request());
    }
}

impl SystemCursorOps for SystemCursor {
    fn native_hidden(&self) -> Option<bool> {
        None
    }

    fn blank(&mut self) -> Option<CursorImage> {
        Some(CursorImage(None))
    }

    unsafe fn select(
        &mut self,
        _hash: u64,
        _unchanged: bool,
        _layout: &BitmapLayout,
        _src: *const u8,
        _pitch: usize,
        _scale: u32,
    ) -> Option<(CursorImage, &'static str)> {
        Some((CursorImage(None), "host-managed cursor"))
    }

    fn rebuild(
        &mut self,
        _hash: u64,
        _layout: &BitmapLayout,
        _pixels: &[u8],
        _scale: u32,
        _visible: bool,
    ) -> bool {
        false
    }

    fn set_image(&mut self, _image: &CursorImage) {}

    fn image(&self, _shown: bool) -> CursorImage {
        CursorImage(None)
    }

    fn apply(&mut self, _image: &CursorImage) -> u64 {
        0
    }

    fn kick() {}

    fn note_resize(&mut self, _reassert: bool) {}

    fn cache_len(&self) -> usize {
        0
    }

    fn note_transition(&mut self, _shown: bool) {}

    fn note_present(&mut self) {}

    fn note_backing_scale(&mut self, _backing_scale: u32) {}

    fn attach(
        &self,
        _dev_ptr: *mut DeviceInner,
        _scale: u32,
        _view: MetalHandle<NSViewKind>,
    ) {
    }

    fn detach(&self, _dev_ptr: *mut DeviceInner) {}

    fn destroy_images(&mut self, _keep_hidden: bool) {}

    fn set_position(&mut self, _x: i32, _y: i32) {}
}
''')

write("windows/d3d9/src/platform/ios/fullscreen.rs", r'''use core::ffi::c_void;

use mtld3d_core::{
    display_mode::ModeRequest,
    fullscreen_log::LeaveReason,
    native_host,
};

use crate::{LOG_TARGET, device::LeaveKind, direct3d9::DisplayModeInfo};

const BITS_PER_PEL: u32 = 32;

pub struct SavedWindow {
    view: *mut c_void,
}

impl SavedWindow {
    pub const fn window(&self) -> *mut c_void {
        self.view
    }
}

pub const fn held_mode(_saved: &SavedWindow) -> Option<ModeRequest> {
    None
}

fn mode_info((width, height, refresh_hz): (u32, u32, u32)) -> DisplayModeInfo {
    DisplayModeInfo {
        width,
        height,
        refresh_hz,
        bits_per_pel: BITS_PER_PEL,
    }
}

pub fn current_display_mode() -> Option<DisplayModeInfo> {
    native_host::get()?
        .display_modes()
        .first()
        .copied()
        .map(mode_info)
}

pub fn enumerate_display_modes() -> Vec<DisplayModeInfo> {
    native_host::get()
        .map(|host| host.display_modes().into_iter().map(mode_info).collect())
        .unwrap_or_default()
}

pub fn primary_monitor() -> *mut c_void {
    mtld3d_shared::log_once_info!(
        target: LOG_TARGET,
        "GetAdapterMonitor: the iOS host has no HMONITOR → NULL"
    );
    core::ptr::null_mut()
}

pub const fn warn_if_dpi_scaled(_view: *mut c_void) {}

pub const fn is_maximized(_view: *mut c_void) -> bool {
    false
}

pub const fn activate_focus_window(_focus: *mut c_void) {}

pub fn enter(
    view: *mut c_void,
    _manage_window: bool,
    _mode: Option<ModeRequest>,
    _held: Option<ModeRequest>,
) -> SavedWindow {
    mtld3d_shared::log_once_warn!(
        target: LOG_TARGET,
        "exclusive fullscreen requested on iOS view {view:p}; the host owns display mode",
    );
    SavedWindow { view }
}

pub fn update(saved: &SavedWindow, _mode: Option<ModeRequest>) {
    mtld3d_shared::log_once_warn!(
        target: LOG_TARGET,
        "exclusive fullscreen kept across Reset on iOS view {:p}; no display mode was changed",
        saved.view,
    );
}

pub fn leave(saved: &SavedWindow, _kind: LeaveKind, reason: &LeaveReason) {
    mtld3d_shared::log_once_warn!(
        target: LOG_TARGET,
        "exclusive fullscreen left ({reason}) on iOS view {:p}; nothing to restore",
        saved.view,
    );
}

pub fn try_leave(
    _saved: &SavedWindow,
    _kind: LeaveKind,
    accept: impl FnOnce() -> bool,
) -> bool {
    accept()
}
''')

write("windows/d3d9/src/host.rs", r'''pub fn attach() -> bool {
    crate::platform::init_once();
    true
}

pub const fn pin_image() {}
''')

d3d9_lib = read("windows/d3d9/src/lib.rs")
if "pub mod host;" not in d3d9_lib:
    marker = "mod platform;"
    if marker not in d3d9_lib:
        raise SystemExit("windows/d3d9/src/lib.rs: mod platform anchor not found")
    d3d9_lib = d3d9_lib.replace(
        marker,
        marker + """
#[cfg(target_os = "ios")]
pub mod host;

#[cfg(target_os = "ios")]
pub fn direct3d_create9(sdk_version: u32) -> *mut core::ffi::c_void {
    platform::direct3d_create9(sdk_version)
}
""",
        1,
    )
    write("windows/d3d9/src/lib.rs", d3d9_lib)

host_layer = read("unix/unix/src/metal/host_layer.rs")
host_layer = host_layer.replace(
    """    mtl_handle::{CAMetalLayerKind, MTLDeviceKind, NSViewKind},
};""",
    """    mtl_handle::{CAMetalLayerKind, MTLDeviceKind, NSViewKind},
    render_size::ScreenSizes,
};""",
    1,
)
host_layer = host_layer.replace(
    """    DisplayCaps, LayerAttachRequest, PresentPacing, min_present_duration, pack_pacing,
    sync_drawable_size, unpack_pacing,""",
    """    DisplayCaps, LayerAttachRequest, PresentPacing, ScreenPixels, min_present_duration,
    pack_pacing, sync_drawable_size, unpack_pacing,""",
    1,
)
if "pub const INSTALLS_CRASH_HANDLER: bool = false;" not in host_layer:
    marker = 'use crate::{LOG_TARGET, metal::handle::IntoRetained};'
    if marker not in host_layer:
        raise SystemExit("host_layer.rs: import anchor not found")
    host_layer = host_layer.replace(
        marker,
        marker + "\n\npub const INSTALLS_CRASH_HANDLER: bool = false;",
        1,
    )
patch(
    "unix/unix/src/metal/host_layer.rs",
    """pub fn attach_metal_layer(
    device_handle: MetalHandle<MTLDeviceKind>,
    request: LayerAttachRequest,
) -> Option<(""",
    """pub fn attach_metal_layer(
    device_handle: MetalHandle<MTLDeviceKind>,
    request: &LayerAttachRequest,
) -> Option<("""
)
old_request = """    let LayerAttachRequest {
        hwnd,
        width,
        height,
        pacing,
        hdr_enable,
        color_space,
        backing_scale_sink_ptr,
        software_cursor,
    } = request;"""
new_request = """    let hwnd = request.hwnd;
    let width = request.width;
    let height = request.height;
    let pacing = PresentPacing {
        vsync_requested: request.pacing.vsync_requested,
        max_fps: request.pacing.max_fps,
        mode_hz: request.pacing.mode_hz,
    };
    let clock_micro_hz = request.clock_micro_hz;
    let hdr_enable = request.hdr_enable;
    let color_space = request.color_space.clone();
    let backing_scale_sink_ptr = request.backing_scale_sink_ptr;
    let cursor_kick_sink_ptr = request.cursor_kick_sink_ptr;
    let client_surface_request_sink_ptr = request.client_surface_request_sink_ptr;
    let screen_sizes_sink_ptr = request.screen_sizes_sink_ptr;
    let software_cursor = request.software_cursor.clone();"""
if new_request not in host_layer:
    if old_request not in host_layer:
        raise SystemExit("host_layer.rs: LayerAttachRequest destructure not found")
    host_layer = host_layer.replace(old_request, new_request, 1)
host_layer = host_layer.replace(
    'let Some((raw_layer, _, _)) = host.metal_layer(window) else {',
    'let Some((raw_layer, host_width, host_height)) = host.metal_layer(window) else {',
    1,
)
host_layer = host_layer.replace(
    """    let panel_hz = host.display_modes().first().map_or(60, |&(_, _, hz)| hz);
    let min_duration = min_present_duration(f64::from(panel_hz), &pacing);""",
    """    let (panel_width, panel_height, panel_hz) = host
        .display_modes()
        .first()
        .copied()
        .unwrap_or((host_width, host_height, 60));
    let panel = Some((panel_width, panel_height));
    let backing = Some((host_width, host_height));
    let min_duration = min_present_duration(f64::from(panel_hz), &pacing);""",
    1,
)
old_latches = """        &AttachLatches {
            hwnd,
            flags: AttachFlags::empty(),
            pacing_bits: pack_pacing(&pacing),
            backing_scale: 1,
            backing_scale_sink: usize::try_from(backing_scale_sink_ptr)
                .expect("a 64-bit host addresses every sink"),
        },"""
new_latches = """        &AttachLatches {
            hwnd,
            flags: AttachFlags::empty(),
            pacing_bits: pack_pacing(&pacing),
            color_space,
            backing_scale: 1,
            backing_scale_sink: usize::try_from(backing_scale_sink_ptr)
                .expect("a 64-bit host addresses every sink"),
            cursor_kick_sink: usize::try_from(cursor_kick_sink_ptr)
                .expect("a 64-bit host addresses every sink"),
            client_surface_request_sink: usize::try_from(client_surface_request_sink_ptr)
                .expect("a 64-bit host addresses every sink"),
            screen_sizes_sink: usize::try_from(screen_sizes_sink_ptr)
                .expect("a 64-bit host addresses every sink"),
            client_surface: 0,
        },"""
if new_latches not in host_layer:
    if old_latches not in host_layer:
        raise SystemExit("host_layer.rs: AttachLatches initializer not found")
    host_layer = host_layer.replace(old_latches, new_latches, 1)
host_layer = host_layer.replace(
    """    att.set_min_present_duration(min_duration);
    attachment::publish_backing_scale(&att, 1);""",
    """    att.set_min_present_duration(min_duration);
    att.set_clock_rate(clock_micro_hz);
    att.set_display_rate(panel_hz.saturating_mul(1_000_000));
    let frame = Some((bounds.size.width as u32, bounds.size.height as u32));
    att.set_screen_pixels(&ScreenPixels { panel, frame });
    attachment::publish_screen_sizes(&att, &ScreenSizes { panel, backing });
    attachment::publish_backing_scale(&att, 1);""",
    1,
)
host_layer = host_layer.replace(
    """        DisplayCaps {
            backing_scale: 1,
            software_cursor_active: false,
        },""",
    """        DisplayCaps {
            backing_scale: 1,
            software_cursor_active: false,
            panel,
            backing,
        },""",
    1,
)
if "pub fn main_display_panel_pixels()" not in host_layer:
    host_layer += """
pub fn main_display_panel_pixels() -> Option<(u32, u32)> {
    let host = mtld3d_core::native_host::get()?;
    let modes = host.display_modes();
    modes.first().map(|&(width, height, _)| (width, height))
}
"""
write("unix/unix/src/metal/host_layer.rs", host_layer)

metal_rs = read("unix/unix/src/metal.rs")
metal_rs = metal_rs.replace(
    "mod macdrv;",
    """#[cfg(all(feature = "native-host", target_os = "ios"))]
#[path = "metal/host_layer.rs"]
mod macdrv;
#[cfg(not(all(feature = "native-host", target_os = "ios")))]
mod macdrv;""",
    1,
)
match = re.search(r"pub use macdrv::\{.*?\};", metal_rs, re.S)
if not match:
    raise SystemExit("unix/unix/src/metal.rs: macdrv re-export block not found")
full_reexport = match.group(0)
ios_reexport = """#[cfg(all(feature = "native-host", target_os = "ios"))]
pub use macdrv::{
    INSTALLS_CRASH_HANDLER, attach_metal_layer, declare_latency_critical_activity,
    detach_metal_layer, main_display_panel_pixels, poll_from_present,
    present_client_surface, retire_metal_view, set_cursor_overlay,
    set_display_sync_enabled,
};"""
metal_rs = metal_rs[:match.start()] + (
    '#[cfg(not(all(feature = "native-host", target_os = "ios")))]\n'
    + full_reexport + '\n' + ios_reexport
) + metal_rs[match.end():]
write("unix/unix/src/metal.rs", metal_rs)

lib_rs = read("unix/unix/src/lib.rs")
old_exports = """pub use metal::{
    f64_to_u32_saturating, retain_attached_view, run_on_main_thread, run_on_main_thread_async,
    view_pixels,
};"""
new_exports = """#[cfg(not(all(feature = "native-host", target_os = "ios")))]
pub use metal::{
    f64_to_u32_saturating, retain_attached_view, run_on_main_thread, run_on_main_thread_async,
    view_pixels,
};
#[cfg(all(feature = "native-host", target_os = "ios"))]
pub use metal::f64_to_u32_saturating;"""
if new_exports not in lib_rs:
    if old_exports not in lib_rs:
        raise SystemExit("unix/unix/src/lib.rs: public metal re-export block not found")
    lib_rs = lib_rs.replace(old_exports, new_exports, 1)
    write("unix/unix/src/lib.rs", lib_rs)



# The native d3d9metal wrapper calls this entry point to dispatch a thunk into
# the Unix-side handler table. Upstream exposes the table for Wine, but does not
# provide this native-host function in the pinned revision.
native_dispatch = """#[cfg(native_d3d)]
pub unsafe fn native_unix_call(code: u32, args: *mut c_void) -> i32 {
    let handler =
        DISPATCH_TABLE[usize::try_from(code).expect("a u32 thunk code fits usize")];
    // SAFETY: the native wrapper forwards the thunk's original argument contract.
    unsafe { handler(args) }
}
"""
if "pub unsafe fn native_unix_call" not in lib_rs:
    lib_rs += "\n" + native_dispatch
    write("unix/unix/src/lib.rs", lib_rs)


# Keep AppKit-only attachment helpers out of the iOS target.
patch(
    "unix/unix/src/metal/macdrv/attachment.rs",
    "pub mod clock_ring;",
    '#[path = "attachment/clock_ring.rs"]\npub mod clock_ring;',
)
attachment_rs = read("unix/unix/src/metal/macdrv/attachment.rs")
attachment_rs = attachment_rs.replace(
    "pub fn retain_view(\n",
    "#[cfg(target_os = \"macos\")]\npub fn retain_view(\n",
    1,
)
write("unix/unix/src/metal/macdrv/attachment.rs", attachment_rs)

# Main Thread Checker and proc_pid_rusage are macOS diagnostics, not iOS APIs.
checker = read("unix/unix/src/main_thread_checker.rs")
if '#[cfg(target_os = "ios")]\npub fn load() {}' not in checker:
    checker = checker.replace(
        "pub fn load() {",
        '#[cfg(target_os = "macos")]\npub fn load() {',
        1,
    )
    checker += '\n#[cfg(target_os = "ios")]\npub fn load() {}\n'
    write("unix/unix/src/main_thread_checker.rs", checker)

handlers = read("unix/unix/src/handlers.rs")
old_attach = "    if let Some((view, layer, caps)) = metal::attach_metal_layer(params.device_handle, &request) {"
new_attach = """    #[cfg(all(feature = "native-host", target_os = "ios"))]
    let attached = metal::attach_metal_layer(params.device_handle, request);
    #[cfg(not(all(feature = "native-host", target_os = "ios")))]
    let attached = metal::attach_metal_layer(params.device_handle, &request);
    if let Some((view, layer, caps)) = attached {"""
if new_attach not in handlers:
    if old_attach not in handlers:
        raise SystemExit("handlers.rs: attach call anchor not found")
    handlers = handlers.replace(old_attach, new_attach, 1)

old_footprint = """pub fn process_footprint() -> u64 {
    // SAFETY: rusage_info_v2 is plain data initialized before the kernel fills it."""
new_footprint = """#[cfg(target_os = "macos")]
pub fn process_footprint() -> u64 {
    // SAFETY: rusage_info_v2 is plain data initialized before the kernel fills it."""
if old_footprint in handlers:
    handlers = handlers.replace(old_footprint, new_footprint, 1)
    end = """    if rc == 0 { info.ri_phys_footprint } else { 0 }
}"""
    handlers = handlers.replace(end, end + '\n\n#[cfg(target_os = "ios")]\npub fn process_footprint() -> u64 { 0 }', 1)
write("unix/unix/src/handlers.rs", handlers)

encoder = read("unix/unix/src/encoder.rs")
old_heap = """            unix_heap: u64::try_from(snmalloc_rs::SnMalloc::memory_stats().current_memory_usage)
                .unwrap_or(u64::MAX),"""
new_heap = """            unix_heap: {
                #[cfg(not(target_os = "ios"))]
                { u64::try_from(snmalloc_rs::SnMalloc::memory_stats().current_memory_usage).unwrap_or(u64::MAX) }
                #[cfg(target_os = "ios")]
                { 0 }
            },"""
if new_heap not in encoder:
    if old_heap not in encoder:
        raise SystemExit("encoder.rs: snmalloc memory gauge anchor not found")
    encoder = encoder.replace(old_heap, new_heap, 1)
    write("unix/unix/src/encoder.rs", encoder)

# The native host path uses the by-value request introduced in v0.19.
host_layer = read("unix/unix/src/metal/host_layer.rs")
host_layer = host_layer.replace(
    "    sync_drawable_size(layer);",
    "    sync_drawable_size(layer, &ScreenPixels::UNKNOWN, None);",
    1,
)
old_sync = """pub fn set_display_sync_enabled(
    layer_handle: MetalHandle<CAMetalLayerKind>,
    pacing: &PresentPacing,
) {"""
new_sync = """pub fn set_display_sync_enabled(
    layer_handle: MetalHandle<CAMetalLayerKind>,
    pacing: &PresentPacing,
    clock_micro_hz: u32,
) {"""
if new_sync not in host_layer:
    if old_sync not in host_layer:
        raise SystemExit("host_layer.rs: display sync signature anchor not found")
    host_layer = host_layer.replace(old_sync, new_sync, 1)
    host_layer = host_layer.replace(
        "    att.set_pacing_bits(pack_pacing(pacing));",
        "    att.set_pacing_bits(pack_pacing(pacing));\n    att.set_clock_rate(clock_micro_hz);",
        1,
    )
write("unix/unix/src/metal/host_layer.rs", host_layer)


print("Applied upstream mtld3d iOS native-host integration.")
