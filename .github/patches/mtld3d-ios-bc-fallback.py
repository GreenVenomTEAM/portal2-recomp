#!/usr/bin/env python3
"""Patch the pinned mtld3d source with an iOS BC1/2/3 Metal upload fallback.

The patch keeps DXT bytes in the normal D3D9 staging layout and expands each
4x4 block to BGRA8 in the existing Metal upload-quad render pass. It is
intentionally applied only to the iOS build tree.
"""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()

def patch(rel, old, new):
    path = root / rel
    text = path.read_text()
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{rel}: expected one patch anchor, found {count}: {old[:100]!r}")
    path.write_text(text.replace(old, new, 1))
    print(f"patched {rel}")

patch(
    "windows/core/src/format.rs",
    "pub fn map_d3d_format_device(d3d_format: u32, native_packed16: bool) -> Option<FormatMapping> {\n    if !native_packed16 {",
    """pub fn map_d3d_format_device(d3d_format: u32, native_packed16: bool) -> Option<FormatMapping> {
    #[cfg(target_os = "ios")]
    {
        let bc_fallback = match d3d_format {
            D3DFMT_DXT1 => Some(FormatMapping {
                metal_pixel_format: PixelFormat::Bgra8Unorm,
                bytes_per_pixel: 0,
                block_width: 4,
                block_height: 4,
                block_bytes: 8,
                swizzle: None,
                has_alpha: false,
            }),
            D3DFMT_DXT2 | D3DFMT_DXT3 | D3DFMT_DXT4 | D3DFMT_DXT5 => Some(FormatMapping {
                metal_pixel_format: PixelFormat::Bgra8Unorm,
                bytes_per_pixel: 0,
                block_width: 4,
                block_height: 4,
                block_bytes: 16,
                swizzle: None,
                has_alpha: true,
            }),
            _ => None,
        };
        if let Some(mapping) = bc_fallback {
            return Some(mapping);
        }
    }
    if !native_packed16 {"""
)

patch(
    "windows/core/src/upload_pass.rs",
    """use mtld3d_types::{
    D3DFMT_A1R5G5B5, D3DFMT_A4R4G4B4, D3DFMT_A8R8G8B8, D3DFMT_R5G6B5, D3DFMT_R8G8B8,
    D3DFMT_X1R5G5B5,
};""",
    """use mtld3d_types::{
    D3DFMT_A1R5G5B5, D3DFMT_A4R4G4B4, D3DFMT_A8R8G8B8, D3DFMT_DXT1, D3DFMT_DXT2,
    D3DFMT_DXT3, D3DFMT_DXT4, D3DFMT_DXT5, D3DFMT_R5G6B5, D3DFMT_R8G8B8,
    D3DFMT_X1R5G5B5,
};"""
)
patch(
    "windows/core/src/upload_pass.rs",
    """    /// 3 bpp `R8G8B8` widened to `Bgra8Unorm`, alpha forced opaque.
    R8G8B8 = 5,
}""",
    """    /// 3 bpp R8G8B8 widened to Bgra8Unorm, alpha forced opaque.
    R8G8B8 = 5,
    /// BC1/DXT1 4x4 blocks (8 source bytes) decoded to BGRA8.
    Bc1 = 6,
    /// BC2/DXT2/DXT3 4x4 blocks (16 source bytes) decoded to BGRA8.
    Bc2 = 7,
    /// BC3/DXT4/DXT5 4x4 blocks (16 source bytes) decoded to BGRA8.
    Bc3 = 8,
}"""
)
patch(
    "windows/core/src/upload_pass.rs",
    """            Self::R8G8B8 => 3,
            Self::CopyBgra8 => 4,
        }
    }
}""",
    """            Self::R8G8B8 => 3,
            Self::CopyBgra8 => 4,
            Self::Bc1 => 8,
            Self::Bc2 | Self::Bc3 => 16,
        }
    }

    /// Whether this decode reads 4x4 compressed blocks rather than individual texels.
    #[must_use]
    pub const fn is_block_compressed(self) -> bool {
        matches!(self, Self::Bc1 | Self::Bc2 | Self::Bc3)
    }
}"""
)
patch(
    "windows/core/src/upload_pass.rs",
    """        D3DFMT_R8G8B8 => Some(UploadDecode::R8G8B8),
        D3DFMT_A8R8G8B8 => Some(UploadDecode::CopyBgra8),
        _ => None,""",
    """        D3DFMT_R8G8B8 => Some(UploadDecode::R8G8B8),
        D3DFMT_A8R8G8B8 => Some(UploadDecode::CopyBgra8),
        D3DFMT_DXT1 => Some(UploadDecode::Bc1),
        D3DFMT_DXT2 | D3DFMT_DXT3 => Some(UploadDecode::Bc2),
        D3DFMT_DXT4 | D3DFMT_DXT5 => Some(UploadDecode::Bc3),
        _ => None,"""
)
patch(
    "windows/core/src/upload_pass.rs",
    """            | UploadDecode::X1R5G5B5
            | UploadDecode::R8G8B8
    )""",
    """            | UploadDecode::X1R5G5B5
            | UploadDecode::R8G8B8
            | UploadDecode::Bc1
            | UploadDecode::Bc2
            | UploadDecode::Bc3
    )"""
)
patch(
    "windows/core/src/upload_pass.rs",
    """pub const fn is_expanded_upload(src_d3d_format: u32, gpu_format: PixelFormat) -> bool {
    match upload_decode(src_d3d_format, gpu_format) {
        Some(decode) => is_expansion(decode),
        None => false,
    }
}""",
    """pub const fn is_expanded_upload(src_d3d_format: u32, gpu_format: PixelFormat) -> bool {
    matches!(
        upload_decode(src_d3d_format, gpu_format),
        Some(
            UploadDecode::R5G6B5
                | UploadDecode::A1R5G5B5
                | UploadDecode::A4R4G4B4
                | UploadDecode::X1R5G5B5
                | UploadDecode::R8G8B8
        )
    )
}

/// True when a DXT source is decoded from 4x4 blocks by the upload pass.
#[must_use]
pub const fn is_block_compressed_upload(src_d3d_format: u32, gpu_format: PixelFormat) -> bool {
    matches!(
        upload_decode(src_d3d_format, gpu_format),
        Some(UploadDecode::Bc1 | UploadDecode::Bc2 | UploadDecode::Bc3)
    )
}"""
)

patch(
    "windows/core/src/upload_pass/tests.rs",
    """    D3DFMT_A1R5G5B5, D3DFMT_A4R4G4B4, D3DFMT_A8B8G8R8, D3DFMT_A8R8G8B8, D3DFMT_DXT1, D3DFMT_R5G6B5,
    D3DFMT_R8G8B8, D3DFMT_X1R5G5B5, D3DFMT_X8R8G8B8,""",
    """    D3DFMT_A1R5G5B5, D3DFMT_A4R4G4B4, D3DFMT_A8B8G8R8, D3DFMT_A8R8G8B8, D3DFMT_DXT1,
    D3DFMT_DXT2, D3DFMT_DXT3, D3DFMT_DXT4, D3DFMT_DXT5, D3DFMT_R5G6B5, D3DFMT_R8G8B8,
    D3DFMT_X1R5G5B5, D3DFMT_X8R8G8B8,"""
)
patch(
    "windows/core/src/upload_pass/tests.rs",
    """    upload_decode, upload_pass_decode,
};""",
    """    is_block_compressed_upload, upload_decode, upload_pass_decode,
};"""
)
with (root / "windows/core/src/upload_pass/tests.rs").open("a") as f:
    f.write("""
#[test]
fn dxt_formats_decode_to_bgra8_on_the_upload_pass() {
    for (format, expected) in [
        (D3DFMT_DXT1, UploadDecode::Bc1),
        (D3DFMT_DXT2, UploadDecode::Bc2),
        (D3DFMT_DXT3, UploadDecode::Bc2),
        (D3DFMT_DXT4, UploadDecode::Bc3),
        (D3DFMT_DXT5, UploadDecode::Bc3),
    ] {
        assert_eq!(upload_decode(format, PixelFormat::Bgra8Unorm), Some(expected));
        assert!(is_expansion(expected));
        assert!(expected.is_block_compressed());
        assert!(is_block_compressed_upload(format, PixelFormat::Bgra8Unorm));
        assert!(!is_expanded_upload(format, PixelFormat::Bgra8Unorm));
        assert!(needs_render_target(format, PixelFormat::Bgra8Unorm, 512, 1, 16));
        assert_eq!(
            upload_pass_decode(format, PixelFormat::Bgra8Unorm, 1024, 16),
            Some(expected)
        );
    }
}
""")

patch(
    "unix/unix/src/metal/upload_quad.rs",
    """fragment float4 mtld3d_upload_ps(
    float4 pos [[position]],
    constant uint4 &args [[buffer(0)]],
    device const uchar *src [[buffer(1)]]
) {""",
    """float3 mtld3d_rgb565(uint bits) {
    return float3(
        float((bits >> 11u) & 31u) / 31.0,
        float((bits >> 5u) & 63u) / 63.0,
        float(bits & 31u) / 31.0
    );
}

float4 mtld3d_decode_bc(uint decode, uint block_addr, uint pixel, device const uchar *src) {
    uint color_addr = block_addr + (decode == 6u ? 0u : 8u);
    uint c0 = uint(src[color_addr]) | (uint(src[color_addr + 1u]) << 8u);
    uint c1 = uint(src[color_addr + 2u]) | (uint(src[color_addr + 3u]) << 8u);
    float3 colors[4];
    colors[0] = mtld3d_rgb565(c0);
    colors[1] = mtld3d_rgb565(c1);
    bool four_color = decode != 6u || c0 > c1;
    if (four_color) {
        colors[2] = (2.0 * colors[0] + colors[1]) / 3.0;
        colors[3] = (colors[0] + 2.0 * colors[1]) / 3.0;
    } else {
        colors[2] = (colors[0] + colors[1]) * 0.5;
        colors[3] = float3(0.0);
    }
    uint color_bits =
        uint(src[color_addr + 4u]) |
        (uint(src[color_addr + 5u]) << 8u) |
        (uint(src[color_addr + 6u]) << 16u) |
        (uint(src[color_addr + 7u]) << 24u);
    uint color_index = (color_bits >> (pixel * 2u)) & 3u;
    float alpha = 1.0;
    if (decode == 6u) {
        if (!four_color && color_index == 3u) alpha = 0.0;
    } else if (decode == 7u) {
        ulong alpha_bits = 0ul;
        for (uint i = 0u; i < 8u; ++i) {
            alpha_bits |= ulong(src[block_addr + i]) << (i * 8u);
        }
        alpha = float((alpha_bits >> (pixel * 4u)) & 15ul) / 15.0;
    } else {
        uint a0 = uint(src[block_addr]);
        uint a1 = uint(src[block_addr + 1u]);
        ulong alpha_indices = 0ul;
        for (uint i = 0u; i < 6u; ++i) {
            alpha_indices |= ulong(src[block_addr + 2u + i]) << (i * 8u);
        }
        float alpha_table[8];
        alpha_table[0] = float(a0) / 255.0;
        alpha_table[1] = float(a1) / 255.0;
        if (a0 > a1) {
            for (uint i = 1u; i <= 6u; ++i) {
                alpha_table[i + 1u] = (float(7u - i) * float(a0) + float(i) * float(a1)) / (7.0 * 255.0);
            }
        } else {
            for (uint i = 1u; i <= 4u; ++i) {
                alpha_table[i + 1u] = (float(5u - i) * float(a0) + float(i) * float(a1)) / (5.0 * 255.0);
            }
            alpha_table[6] = 0.0;
            alpha_table[7] = 1.0;
        }
        uint alpha_index = uint((alpha_indices >> (pixel * 3u)) & 7ul);
        alpha = alpha_table[alpha_index];
    }
    return float4(colors[color_index], alpha);
}

fragment float4 mtld3d_upload_ps(
    float4 pos [[position]],
    constant uint4 &args [[buffer(0)]],
    device const uchar *src [[buffer(1)]]
) {"""
)
patch(
    "unix/unix/src/metal/upload_quad.rs",
    """    uint bpp = args.w;
    uint addr = args.x + texel.y * args.y + texel.x * bpp;""",
    """    uint bpp = args.w;
    if (decode >= 6u && decode <= 8u) {
        uint block_addr = args.x + (texel.y >> 2u) * args.y + (texel.x >> 2u) * bpp;
        uint pixel = ((texel.y & 3u) << 2u) | (texel.x & 3u);
        return mtld3d_decode_bc(decode, block_addr, pixel, src);
    }
    uint addr = args.x + texel.y * args.y + texel.x * bpp;"""
)

patch(
    "unix/unix/src/encoder.rs",
    """        if backing_length == 0 || job.bytes_per_pixel() != decode.bytes_per_texel() {
            return false;
        }""",
    """        if backing_length == 0
            || (!decode.is_block_compressed() && job.bytes_per_pixel() != decode.bytes_per_texel())
        {
            return false;
        }"""
)
patch(
    "windows/d3d9/src/texture.rs",
    """        let bh = self.block_h.max(1);""",
    """        let software_bc = mtld3d_core::upload_pass::is_block_compressed_upload(
            self.d3d_format,
            self.metal_pixel_format,
        );
        // BC textures use BGRA8 GPU storage on iOS without hardware BC support.
        // Charge their actual GPU footprint, not the smaller DXT staging layout.
        let bh = if software_bc { 1 } else { self.block_h.max(1) };"""
)
patch(
    "windows/d3d9/src/texture.rs",
    """        if self.render_scale.is_identity() {
            return (self.mip_bytes_per_row[level], self.mip_heights[level]);
        }""",
    """        if self.render_scale.is_identity() {
            if mtld3d_core::upload_pass::is_block_compressed_upload(
                self.d3d_format,
                self.metal_pixel_format,
            ) {
                return (self.mip_widths[level].saturating_mul(4), self.mip_heights[level]);
            }
            return (self.mip_bytes_per_row[level], self.mip_heights[level]);
        }"""
)
patch(
    "windows/d3d9/src/texture.rs",
    """        (
            block_row_pitch(width, self.block_w, self.block_bytes, self.bytes_per_pixel),
            height,
        )""",
    """        let pitch = if mtld3d_core::upload_pass::is_block_compressed_upload(
            self.d3d_format,
            self.metal_pixel_format,
        ) {
            width.saturating_mul(4)
        } else {
            block_row_pitch(width, self.block_w, self.block_bytes, self.bytes_per_pixel)
        };
        (pitch, height)"""
)

patch(
    "windows/d3d9/src/device.rs",
    """        let this_seq = self.current_seq;
        self.current_seq = self.current_seq.saturating_add(1);""",
    """        let this_seq = self.current_seq;
        {
            let mut pending = self.pending_vram_refunds
                .lock()
                .expect("pending_vram_refunds mutex poisoned");
            for (seq, _, _) in pending.iter_mut() {
                if *seq == 0 {
                    *seq = this_seq;
                }
            }
        }
        self.current_seq = self.current_seq.saturating_add(1);"""
)

patch(
    "windows/d3d9/src/device.rs",
    """    pub fn cancel_departed_texture(&self, id: TextureId) {
        self.departed_textures.cancel(id);
    }""",
    """    pub fn cancel_departed_texture(&self, id: TextureId) {
        if self.departed_textures.cancel(id) {
            self.pending_vram_refunds
                .lock()
                .expect("pending_vram_refunds mutex poisoned")
                .retain(|(_, _, texture_id)| *texture_id != Some(id));
        }
    }"""
)

patch(
    "windows/core/src/departed_textures.rs",
    """    pub fn cancel(&self, id: TextureId) {
        if !self.pending.load(Ordering::Acquire) {
            return;
        }
        let mut ids = self.ids.lock().expect("departed textures mutex poisoned");
        ids.retain(|&filed| filed != id);
        if ids.is_empty() {
            self.pending.store(false, Ordering::Release);
        }
    }""",
    """    pub fn cancel(&self, id: TextureId) -> bool {
        if !self.pending.load(Ordering::Acquire) {
            return false;
        }
        let mut ids = self.ids.lock().expect("departed textures mutex poisoned");
        let old_len = ids.len();
        ids.retain(|&filed| filed != id);
        let removed = ids.len() != old_len;
        if ids.is_empty() {
            self.pending.store(false, Ordering::Release);
        }
        removed
    }"""
)

patch(
    "windows/d3d9/src/device.rs",
    """    /// Running total of bytes occupied by live `D3DPOOL_DEFAULT` resources.""",
    """    /// Running total of bytes occupied by live and not-yet-retired `D3DPOOL_DEFAULT` resources."""
)
patch(
    "windows/d3d9/src/device.rs",
    """    /// Refund a standalone surface's bytes as it retires its Metal textures.""",
    """    /// Queue a standalone surface's refund behind its Metal texture retirement."""
)

patch(
    "windows/d3d9/src/device.rs",
    """    vram_bytes_used: Arc<AtomicU64>,""",
    """    vram_bytes_used: Arc<AtomicU64>,
    /// Bytes of retired textures/surfaces still held by in-flight Metal work.
    ///
    /// Keep these charged until the submission that carries their destroy has
    /// passed the GPU retirement fence; a level transition can otherwise
    /// advertise their memory before Metal has actually released it.
    pending_vram_refunds: Mutex<Vec<(u64, u64, Option<TextureId>)>>,"""
)
patch(
    "windows/d3d9/src/device.rs",
    """            vram_bytes_used: Arc::new(AtomicU64::new(0)),""",
    """            vram_bytes_used: Arc::new(AtomicU64::new(0)),
            pending_vram_refunds: Mutex::new(Vec::new()),"""
)
patch(
    "windows/d3d9/src/device.rs",
    """    fn stamp_and_swap(&mut self, new_frame: FrameData, no_present: bool) -> (FrameData, u64) {
        // Textures that moved to another device leave this encoder's cache""",
    """    fn stamp_and_swap(&mut self, new_frame: FrameData, no_present: bool) -> (FrameData, u64) {
        self.reclaim_vram_refunds();
        // Textures that moved to another device leave this encoder's cache"""
)
patch(
    "windows/d3d9/src/device.rs",
    """    /// Charge a standalone `D3DPOOL_DEFAULT` surface against the VRAM total.""",
    """    /// Queue a VRAM refund behind the submission that carries the resource destroy.
    ///
    /// The API object can be released before Metal has retired the frame that
    /// still references its texture. Keep the bytes charged until both the draw
    /// and upload command buffers have retired.
    fn retire_vram_bytes(&self, texture_id: Option<TextureId>, bytes: u64) {
        if bytes != 0 {
            // Sequence 0 means the destroy has not yet been stamped into a
            // frame. This avoids reading current_seq across device migration.
            self.pending_vram_refunds
                .lock()
                .expect("pending_vram_refunds mutex poisoned")
                .push((0, bytes, texture_id));
        }
    }

    /// Apply refunds whose destroy submissions have passed the GPU fence.
    ///
    /// A stale read only delays a refund, which is conservative for the
    /// available-memory figure; it can never advertise memory early.
    fn reclaim_vram_refunds(&self) {
        // Texture uploads use a separate command buffer that can outlive
        // the draw command buffer. Resource retention uses the lower of both
        // retirement counters; VRAM refunds must obey the same fence.
        let retired = self.coherent_seq
            .load(Ordering::Acquire)
            .min(self.upload_coherent_seq.load(Ordering::Acquire));
        let mut pending = self.pending_vram_refunds
            .lock()
            .expect("pending_vram_refunds mutex poisoned");
        let mut refund = 0u64;
        pending.retain(|(seq, bytes, _texture_id)| {
            if *seq != 0 && *seq <= retired {
                refund = refund.saturating_add(*bytes);
                false
            } else {
                true
            }
        });
        drop(pending);
        if refund != 0 {
            self.vram_bytes_used.fetch_sub(refund, Ordering::AcqRel);
        }
    }

    /// Charge a standalone `D3DPOOL_DEFAULT` surface against the VRAM total."""
)
patch(
    "windows/d3d9/src/device.rs",
    """            if tex.is_default_pool() {
                self.vram_bytes_used
                    .fetch_sub(tex.allocated_bytes(), Ordering::AcqRel);
            }""",
    """            if tex.is_default_pool() {
                self.retire_vram_bytes(Some(tex.texture_id()), tex.allocated_bytes());
            }"""
)
patch(
    "windows/d3d9/src/device.rs",
    """        self.vram_bytes_used.fetch_sub(
            mtld3d_core::format::standalone_surface_bytes(
                width,
                height,
                d3d_format,
                sample_count,
                kind,
                render_scale,
            ),
            Ordering::AcqRel,
        );""",
    """        self.retire_vram_bytes(None, mtld3d_core::format::standalone_surface_bytes(
            width,
            height,
            d3d_format,
            sample_count,
            kind,
            render_scale,
        ));"""
)
patch(
    "windows/d3d9/src/device.rs",
    """    let dev = obj.inner();
    let budget = match dev.config().vram_budget_cap_bytes {""",
    """    let dev = obj.inner();
    dev.reclaim_vram_refunds();
    let budget = match dev.config().vram_budget_cap_bytes {"""
)

patch(
    "windows/d3d9/src/texture.rs",
    """        || ti.flags.contains(TextureFlags::DEPTH_FORMAT)
        || ti.planar_storage_extent().is_some()
    {""",
    """        || ti.flags.contains(TextureFlags::DEPTH_FORMAT)
        || ti.planar_storage_extent().is_some()
        || mtld3d_core::upload_pass::is_block_compressed_upload(
            ti.d3d_format,
            ti.metal_pixel_format,
        )
    {"""
)
patch(
    "windows/d3d9/src/texture.rs",
    """            && !self.locked[level]
            && !self.level_dc_open(level)""",
    """            && self.block_w == 1
            && !self.locked[level]
            && !self.level_dc_open(level)"""
)

print("Applied iOS BC1/BC2/BC3 Metal upload fallback.")
