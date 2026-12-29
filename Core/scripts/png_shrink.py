#!/usr/bin/env python3
"""Shrink a phone screenshot without any imaging library.

There is no PIL / ImageMagick / ffmpeg on this device, and `rish` truncates a
multi-megabyte binary when it is piped through it — so the reliable path is
`screencap -p /sdcard/Download/x.png`, copy the file, then decode it here.

This implements just enough PNG (IHDR/IDAT/IEND, filters 0-4, 8-bit RGBA) to
read a real `screencap` and write a subsampled copy small enough to look at.
Validated against a real 1080x2401 Android 16 capture.

Usage: python3 scripts/png_shrink.py in.png out.png [step]   (default step 3)
"""

import struct
import sys
import zlib


def read_png(path):
    data = open(path, "rb").read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    pos = 8
    idat = bytearray()
    w = h = bit = color = None
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bit, color = struct.unpack(">IIBB", body[:10])
        elif ctype == b"IDAT":
            idat += body
        elif ctype == b"IEND":
            break
    assert bit == 8 and color == 6, f"unsupported png bit={bit} color={color}"
    raw = zlib.decompress(bytes(idat))
    return w, h, raw


def unfilter(w, h, raw, bpp=4):
    stride = w * bpp
    prev = bytearray(stride)
    out = []
    pos = 0
    for _ in range(h):
        ftype = raw[pos]
        pos += 1
        line = bytearray(raw[pos : pos + stride])
        pos += stride
        if ftype == 0:
            pass
        elif ftype == 1:  # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        else:
            raise ValueError(f"bad filter {ftype}")
        out.append(line)
        prev = line
    return out


def write_png(path, w, h, rows):
    raw = bytearray()
    for row in rows:
        raw.append(0)
        raw += row
    def chunk(tag, body):
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
        )
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(chunk(b"IHDR", ihdr))
        fh.write(chunk(b"IDAT", zlib.compress(bytes(raw), 9)))
        fh.write(chunk(b"IEND", b""))


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    src, dst, step = args[0], args[1], int(args[2])
    w, h, raw = read_png(src)
    rows = unfilter(w, h, raw)
    out_rows = []
    for y in range(0, h, step):
        row = rows[y]
        small = bytearray()
        for x in range(0, w, step):
            base = x * 4
            small += row[base : base + 4]
        out_rows.append(small)
    ow, oh = (w + step - 1) // step, len(out_rows)
    write_png(dst, ow, oh, out_rows)
    print(f"{w}x{h} -> {ow}x{oh}  ({dst})")


if __name__ == "__main__":
    main()
