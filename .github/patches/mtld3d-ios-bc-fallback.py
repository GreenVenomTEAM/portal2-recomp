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
    """    is_block_compressed_upload, snapshot_block_pass_base, upload_decode, upload_pass_decode,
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
    "windows/core/src/upload_pass.rs",
    """pub const fn snapshot_pass_base(
    source_offset: u32,
    origin: (u32, u32),
    pitch: u32,
    bytes_per_texel: u32,
) -> u32 {
    source_offset.wrapping_sub(
        origin
            .1
            .wrapping_mul(pitch)
            .wrapping_add(origin.0.wrapping_mul(bytes_per_texel)),
    )
}""",
    """pub const fn snapshot_pass_base(
    source_offset: u32,
    origin: (u32, u32),
    pitch: u32,
    bytes_per_texel: u32,
) -> u32 {
    source_offset.wrapping_sub(
        origin
            .1
            .wrapping_mul(pitch)
            .wrapping_add(origin.0.wrapping_mul(bytes_per_texel)),
    )
}

/// Snapshot base for a 4x4 block-compressed source (BC1/2/3).
///
/// The upload shader addresses the source by block coordinates, not texels:
/// (texel.x >> 2) * block_bytes + (texel.y >> 2) * pitch.
#[must_use]
pub const fn snapshot_block_pass_base(
    source_offset: u32,
    origin: (u32, u32),
    pitch: u32,
    bytes_per_block: u32,
) -> u32 {
    source_offset.wrapping_sub(
        (origin.1 >> 2)
            .wrapping_mul(pitch)
            .wrapping_add((origin.0 >> 2).wrapping_mul(bytes_per_block)),
    )
}"""
)

patch(
    "unix/unix/src/encoder.rs",
    """            let base = job.snapshot_offset().map_or(0, |offset| {
                mtld3d_core::upload_pass::snapshot_pass_base(
                    offset,
                    (job.origin_x(), job.origin_y()),
                    job.src_pitch(),
                    decode.bytes_per_texel(),
                )
            });""",
    """            let base = job.snapshot_offset().map_or(0, |offset| {
                if decode.is_block_compressed() {
                    mtld3d_core::upload_pass::snapshot_block_pass_base(
                        offset,
                        (job.origin_x(), job.origin_y()),
                        job.src_pitch(),
                        decode.bytes_per_texel(),
                    )
                } else {
                    mtld3d_core::upload_pass::snapshot_pass_base(
                        offset,
                        (job.origin_x(), job.origin_y()),
                        job.src_pitch(),
                        decode.bytes_per_texel(),
                    )
                }
            });"""
)

patch(
    "windows/core/src/upload_pass/tests.rs",
    """    upload_decode, upload_pass_decode,
};""",
    """    is_block_compressed_upload, snapshot_block_pass_base, upload_decode, upload_pass_decode,
};"""
)

patch(
    "unix/unix/src/encoder.rs",
    """        if backing_length == 0 || job.bytes_per_pixel() != decode.bytes_per_texel() {patch(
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

#[test]
fn the_block_compressed_snapshot_base_uses_block_coordinates() {
    // Snapshot begins at block (2, 3) in the original texture.
    let (origin, pitch, block_bytes, offset) = ((8, 12), 64, 8, 24);
    let base = snapshot_block_pass_base(offset, origin, pitch, block_bytes);
    for y in origin.1..origin.1 + 8 {
        for x in origin.0..origin.0 + 8 {
            let block_x = (x >> 2) - (origin.0 >> 2);
            let block_y = (y >> 2) - (origin.1 >> 2);
            let address = base
                .wrapping_add((y >> 2) * pitch)
                .wrapping_add((x >> 2) * block_bytes);
            assert_eq!(address, offset + block_y * pitch + block_x * block_bytes);
        }
    }
}

print("Applied iOS BC1/BC2/BC3 Metal upload fallback.")
