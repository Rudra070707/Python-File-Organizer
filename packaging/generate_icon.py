"""Deterministic, stdlib-only generator for Python File Organizer's original icon.

Generates a multi-resolution Windows ICO file (16, 24, 32, 48, 64, 128, and
256 px, 32-bit RGBA) using signed-distance-field (SDF) geometry with
supersampled anti-aliasing. Zero third-party dependencies required.

Artwork concept (original project artwork, MIT License):
    - Rounded slate-navy badge matching the v2.0 application palette.
    - Three neat color-coded file cards representing organized categories
      (Documents amber, Archives teal, Images violet).
    - Stylized front folder flap with crisp horizontal organizer bars.

Usage:
    python packaging/generate_icon.py [--output assets/icon.ico] [--preview preview.png]
"""

from __future__ import annotations

import argparse
import math
import struct
import zlib
from pathlib import Path

ICO_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)
PNG_MIN_SIZE = 128


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if val < lo else hi if val > hi else val


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _blend_over(
    dst: tuple[float, float, float, float],
    src: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    sr, sg, sb, sa = src
    dr, dg, db, da = dst
    out_a = sa + da * (1.0 - sa)
    if out_a <= 1e-6:
        return (0.0, 0.0, 0.0, 0.0)
    out_r = (sr * sa + dr * da * (1.0 - sa)) / out_a
    out_g = (sg * sa + dg * da * (1.0 - sa)) / out_a
    out_b = (sb * sa + db * da * (1.0 - sa)) / out_a
    return (out_r, out_g, out_b, out_a)


def _sd_round_box(
    px: float, py: float, cx: float, cy: float, hx: float, hy: float, r: float
) -> float:
    qx = abs(px - cx) - hx + r
    qy = abs(py - cy) - hy + r
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    inside = min(max(qx, qy), 0.0)
    return outside + inside - r


def _coverage(dist: float, feather: float) -> float:
    return _clamp(0.5 - dist / feather)


def _sample_icon(u: float, v: float, feather: float) -> tuple[float, float, float, float]:
    """Evaluate normalized icon coordinates (u, v) in [0, 1]^2."""
    col: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    # 1. Outer rounded-square badge with subtle dark-navy-to-slate gradient.
    d_badge = _sd_round_box(u, v, 0.50, 0.50, 0.455, 0.455, 0.21)
    a_badge = _coverage(d_badge, feather)
    if a_badge > 0.0:
        t = _clamp(0.55 * v + 0.45 * u)
        br = _lerp(0.09, 0.05, t)
        bg = _lerp(0.16, 0.09, t)
        bb = _lerp(0.32, 0.19, t)
        # Subtle inner border highlight.
        rim = _coverage(abs(d_badge + 0.014) - 0.008, feather) * 0.20
        br = _clamp(br + rim * 0.35)
        bg = _clamp(bg + rim * 0.55)
        bb = _clamp(bb + rim * 0.90)
        col = _blend_over(col, (br, bg, bb, a_badge))

    # 2. Folder back panel + left tab.
    d_tab = _sd_round_box(u, v, 0.305, 0.265, 0.135, 0.060, 0.032)
    d_back = _sd_round_box(u, v, 0.50, 0.545, 0.335, 0.265, 0.058)
    d_folder_back = min(d_tab, d_back)
    a_back = _coverage(d_folder_back, feather)
    if a_back > 0.0:
        col = _blend_over(col, (0.11, 0.31, 0.69, a_back))

    # 3. Three neat color-coded category cards peeking above the front flap.
    cards = (
        (0.34, 0.39, 0.115, 0.10, 0.98, 0.74, 0.20),  # Documents (amber)
        (0.50, 0.365, 0.115, 0.10, 0.18, 0.78, 0.66),  # Archives (teal)
        (0.66, 0.395, 0.115, 0.10, 0.67, 0.54, 0.98),  # Images (violet)
    )
    for cx, cy, hx, hy, cr, cg, cb in cards:
        d_card = _sd_round_box(u, v, cx, cy, hx, hy, 0.028)
        a_card = _coverage(d_card, feather)
        if a_card > 0.0:
            # Subtle vertical sheen on each card.
            ct = _clamp((v - (cy - hy)) / (2.0 * hy))
            col = _blend_over(
                col,
                (
                    _clamp(cr + (1.0 - ct) * 0.08),
                    _clamp(cg + (1.0 - ct) * 0.08),
                    _clamp(cb + (1.0 - ct) * 0.08),
                    a_card,
                ),
            )

    # 4. Soft drop shadow just behind the front folder flap.
    d_flap_sh = _sd_round_box(u, v, 0.50, 0.595, 0.335, 0.208, 0.056)
    a_sh = _coverage(d_flap_sh, feather * 3.0) * 0.32
    if a_sh > 0.0 and a_back > 0.0:
        col = _blend_over(col, (0.02, 0.05, 0.12, a_sh))

    # 5. Crisp front folder flap with blue gradient.
    d_flap = _sd_round_box(u, v, 0.50, 0.610, 0.335, 0.202, 0.056)
    a_flap = _coverage(d_flap, feather)
    if a_flap > 0.0:
        ft = _clamp((v - 0.408) / 0.404)
        fr = _lerp(0.30, 0.15, ft)
        fg = _lerp(0.60, 0.39, ft)
        fb = _lerp(0.98, 0.92, ft)
        # Subtle top edge highlight for clean depth.
        edge_hi = _coverage(abs(v - 0.418) - 0.008, feather) * 0.25
        col = _blend_over(
            col, (_clamp(fr + edge_hi), _clamp(fg + edge_hi), _clamp(fb + edge_hi * 0.5), a_flap)
        )

    # 6. Three crisp horizontal organizer bars inside the front flap.
    bars = (
        (0.455, 0.548, 0.175, 0.024, 0.98),
        (0.500, 0.625, 0.220, 0.024, 0.94),
        (0.415, 0.702, 0.135, 0.024, 0.88),
    )
    for cx, cy, hx, hy, alpha in bars:
        d_bar = _sd_round_box(u, v, cx, cy, hx, hy, 0.022)
        a_bar = _coverage(d_bar, feather) * alpha
        if a_bar > 0.0:
            col = _blend_over(col, (1.0, 1.0, 1.0, a_bar))

    # Small accent dot on right side of bottom row (suggests categorization).
    d_dot = math.hypot(u - 0.665, v - 0.702) - 0.032
    a_dot = _coverage(d_dot, feather)
    if a_dot > 0.0:
        col = _blend_over(col, (0.98, 0.82, 0.30, a_dot))

    return col


def render_rgba(size: int) -> bytes:
    """Render an ``size x size`` RGBA byte buffer using supersampled anti-aliasing."""
    samples = 4 if size <= 64 else 2
    inv_s2 = 1.0 / (samples * samples)
    feather = 1.15 / float(size)
    buf = bytearray(size * size * 4)
    idx = 0
    for y in range(size):
        for x in range(size):
            ar = ag = ab = aa = 0.0
            for sy in range(samples):
                v = (y + (sy + 0.5) / samples) / size
                for sx in range(samples):
                    u = (x + (sx + 0.5) / samples) / size
                    r, g, b, a = _sample_icon(u, v, feather)
                    ar += r * a
                    ag += g * a
                    ab += b * a
                    aa += a
            aa *= inv_s2
            if aa > 1e-6:
                r_out = int(_clamp(round((ar * inv_s2 / aa) * 255.0), 0.0, 255.0))
                g_out = int(_clamp(round((ag * inv_s2 / aa) * 255.0), 0.0, 255.0))
                b_out = int(_clamp(round((ab * inv_s2 / aa) * 255.0), 0.0, 255.0))
                a_out = int(_clamp(round(aa * 255.0), 0.0, 255.0))
            else:
                r_out = g_out = b_out = a_out = 0
            buf[idx] = r_out
            buf[idx + 1] = g_out
            buf[idx + 2] = b_out
            buf[idx + 3] = a_out
            idx += 4
    return bytes(buf)


def encode_png(size: int, rgba: bytes) -> bytes:
    """Encode an RGBA buffer into a standard 8-bit PNG (no metadata chunks)."""
    stride = size * 4
    raw = bytearray((stride + 1) * size)
    pos = 0
    for y in range(size):
        raw[pos] = 0
        raw[pos + 1 : pos + 1 + stride] = rgba[y * stride : (y + 1) * stride]
        pos += stride + 1

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def encode_dib(size: int, rgba: bytes) -> bytes:
    """Encode a bottom-up 32-bpp BGRA DIB with AND mask for classic Windows ICO entries."""
    header = struct.pack(
        "<IIIHHIIIIII",
        40,  # biSize
        size,  # biWidth
        size * 2,  # biHeight (XOR + AND)
        1,  # biPlanes
        32,  # biBitCount
        0,  # BI_RGB
        size * size * 4,  # biSizeImage
        0,
        0,
        0,
        0,
    )
    xor_buf = bytearray(size * size * 4)
    row_stride_and = ((size + 31) // 32) * 4
    and_buf = bytearray(row_stride_and * size)
    dst = 0
    for y in range(size - 1, -1, -1):
        src_row = y * size * 4
        and_row = (size - 1 - y) * row_stride_and
        for x in range(size):
            si = src_row + x * 4
            r, g, b, a = rgba[si], rgba[si + 1], rgba[si + 2], rgba[si + 3]
            xor_buf[dst] = b
            xor_buf[dst + 1] = g
            xor_buf[dst + 2] = r
            xor_buf[dst + 3] = a
            dst += 4
            if a == 0:
                and_buf[and_row + (x // 8)] |= 0x80 >> (x % 8)
    return header + bytes(xor_buf) + bytes(and_buf)


def build_ico(sizes: tuple[int, ...] = ICO_SIZES) -> tuple[bytes, dict[int, bytes]]:
    """Build a multi-resolution Windows ICO byte stream and return rendered RGBA frames."""
    frames: dict[int, bytes] = {}
    entries: list[bytes] = []
    for sz in sizes:
        rgba = render_rgba(sz)
        frames[sz] = rgba
        entries.append(encode_png(sz, rgba) if sz >= PNG_MIN_SIZE else encode_dib(sz, rgba))

    header = struct.pack("<HHH", 0, 1, len(sizes))
    dir_bytes = bytearray()
    offset = 6 + 16 * len(sizes)
    for sz, payload in zip(sizes, entries, strict=True):
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        dir_bytes.extend(
            struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(payload), offset)
        )
        offset += len(payload)

    return header + bytes(dir_bytes) + b"".join(entries), frames


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate Python File Organizer's original multi-resolution icon."
    )
    parser.add_argument(
        "--output", type=Path, default=Path("assets/icon.ico"), help="Destination ICO file path."
    )
    parser.add_argument(
        "--preview", type=Path, default=None, help="Optional 256x256 PNG preview output path."
    )
    args = parser.parse_args()

    ico_bytes, frames = build_ico(ICO_SIZES)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(ico_bytes)
    print(f"Wrote {args.output} ({len(ico_bytes)} bytes, sizes={ICO_SIZES})")

    if args.preview is not None:
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        args.preview.write_bytes(encode_png(256, frames[256]))
        print(f"Wrote preview {args.preview}")


if __name__ == "__main__":
    main()
