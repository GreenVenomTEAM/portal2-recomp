#!/usr/bin/env python3
"""iOS fallback: decode BC1/BC2/BC3 source blocks into BGRA8 in Metal."""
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
    """        D3DFMT_DXT1 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bc1Rgba,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 8,
            swizzle: None,
            has_alpha: false,
        }),
        // DXT2 and DXT3 are the same BC2 block layout; DXT2's premultiplied
        // alpha is a sampling convention Metal does not distinguish, so both map
        // to BC2.
        D3DFMT_DXT2 | D3DFMT_DXT3 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bc2Rgba,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 16,
            swizzle: None,
            has_alpha: true,
        }),
        // DXT4 and DXT5 are the same BC3 block layout (DXT4 = premultiplied).
        D3DFMT_DXT4 | D3DFMT_DXT5 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bc3Rgba,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 16,
            swizzle: None,
            has_alpha: true,
        }),""",
    """        #[cfg(target_os = "ios")]
        D3DFMT_DXT1 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bgra8Unorm,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 8,
            swizzle: None,
            has_alpha: false,
        }),
        #[cfg(not(target_os = "ios"))]
        D3DFMT_DXT1 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bc1Rgba,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 8,
            swizzle: None,
            has_alpha: false,
        }),
        // DXT2/3 share BC2 storage; DXT4/5 share BC3 storage.
        #[cfg(target_os = "ios")]
        D3DFMT_DXT2 | D3DFMT_DXT3 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bgra8Unorm,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 16,
            swizzle: None,
            has_alpha: true,
        }),
        #[cfg(not(target_os = "ios"))]
        D3DFMT_DXT2 | D3DFMT_DXT3 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bc2Rgba,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 16,
            swizzle: None,
            has_alpha: true,
        }),
        #[cfg(target_os = "ios")]
        D3DFMT_DXT4 | D3DFMT_DXT5 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bgra8Unorm,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 16,
            swizzle: None,
            has_alpha: true,
        }),
        #[cfg(not(target_os = "ios"))]
        D3DFMT_DXT4 | D3DFMT_DXT5 => Some(FormatMapping {
            metal_pixel_format: PixelFormat::Bc3Rgba,
            bytes_per_pixel: 0,
            block_width: 4,
            block_height: 4,
            block_bytes: 16,
            swizzle: None,
            has_alpha: true,
        }),"""
)

patch(
    "windows/core/src/upload_pass.rs",
    "use mtld3d_types::{D3DFMT_A8R8G8B8, D3DFMT_R8G8B8};",
    """use mtld3d_types::{
    D3DFMT_A8R8G8B8, D3DFMT_DXT1, D3DFMT_DXT2, D3DFMT_DXT3, D3DFMT_DXT4,
    D3DFMT_DXT5, D3DFMT_R8G8B8,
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
    "    matches!(decode, UploadDecode::R8G8B8)\n}",
    "    matches!(decode, UploadDecode::R8G8B8 | UploadDecode::Bc1 | UploadDecode::Bc2 | UploadDecode::Bc3)\n}"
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
        Some(UploadDecode::R8G8B8 | UploadDecode::Bc1 | UploadDecode::Bc2 | UploadDecode::Bc3)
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
    """    UploadDecode, is_expanded_upload, is_expansion, needs_render_target, snapshot_pass_base,
    upload_decode, upload_pass_decode,""",
    """    UploadDecode, is_block_compressed_upload, is_expanded_upload, is_expansion,
    needs_render_target, snapshot_pass_base, upload_decode, upload_pass_decode,"""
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
        assert!(is_expanded_upload(format, PixelFormat::Bgra8Unorm));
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
                let origin = if decode.is_block_compressed() {
                    (job.origin_x() / 4, job.origin_y() / 4)
                } else {
                    (job.origin_x(), job.origin_y())
                };
                mtld3d_core::upload_pass::snapshot_pass_base(
                    offset,
                    origin,
                    job.src_pitch(),
                    decode.bytes_per_texel(),
                )
            });"""
)

patch(
    "windows/d3d9/src/texture.rs",
    "        let bh = self.block_h.max(1);",
    """        let software_bc = mtld3d_core::upload_pass::is_block_compressed_upload(
            self.d3d_format,
            self.metal_pixel_format,
        );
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

print("Applied iOS BC1/BC2/BC3 Metal upload fallback for mtld3d v0.19.")
