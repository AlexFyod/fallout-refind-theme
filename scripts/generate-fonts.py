#!/usr/bin/env python3
"""Convert the original GRUB Fixedsys Excelsior PFF2 into a rEFInd PNG font."""

from pathlib import Path
import shutil
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "masters/font/fixedsys-regular-32.pf2"
GLYPHS = (*range(32, 127), 0xFFFD)
GLYPH_INDEX = struct.Struct(">IBI")
GLYPH_HEADER = struct.Struct(">HHhhh")


def read_sections(font):
    sections = {}
    offset = 0
    while offset < len(font):
        name, size = struct.unpack_from(">4sI", font, offset)
        start = offset + 8
        if name == b"DATA":
            break
        sections[name] = font[start:start + size]
        offset = start + size
    if sections.get(b"FILE") != b"PFF2":
        raise ValueError("expected a GRUB PFF2 font")
    return sections


def render_atlas(font):
    sections = read_sections(font)
    ascent = int.from_bytes(sections[b"ASCE"], "big")
    descent = int.from_bytes(sections[b"DESC"], "big")
    glyph_index = {
        codepoint: (flags, offset)
        for codepoint, flags, offset in GLYPH_INDEX.iter_unpack(sections[b"CHIX"])
    }
    cell_width = GLYPH_HEADER.unpack_from(font, glyph_index[32][1])[-1]
    width = cell_width * len(GLYPHS)
    height = ascent + descent
    # rEFInd inverts the glyph RGB channels against a dark background.
    pixels = bytearray(width * height * 4)

    for cell, codepoint in enumerate(GLYPHS):
        flags, offset = glyph_index[codepoint]
        glyph_width, glyph_height, x, y, advance = GLYPH_HEADER.unpack_from(font, offset)
        top = ascent - y - glyph_height
        if flags or advance != cell_width:
            raise ValueError(f"unexpected compression or advance for U+{codepoint:04X}")
        if x < 0 or x + glyph_width > cell_width or top < 0 or top + glyph_height > height:
            raise ValueError(f"glyph U+{codepoint:04X} does not fit in its cell")

        bitmap_offset = offset + GLYPH_HEADER.size
        for row in range(glyph_height):
            for column in range(glyph_width):
                bit = row * glyph_width + column
                if font[bitmap_offset + bit // 8] & (0x80 >> (bit % 8)):
                    destination = ((top + row) * width + cell * cell_width + x + column) * 4
                    pixels[destination + 3] = 255
    return pixels, width, height


def main():
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is required")
    pixels, width, height = render_atlas(SOURCE.read_bytes())
    output_dir = ROOT / "fonts"
    output_dir.mkdir(exist_ok=True)
    for filename, scale in (("fixedsys.png", 1), ("fixedsys-hidpi.png", 2)):
        output = output_dir / filename
        output_width, output_height = width * scale, height * scale
        png = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "rawvideo", "-pix_fmt", "rgba", "-video_size", f"{width}x{height}",
                "-i", "-", "-frames:v", "1",
                "-vf", f"scale={output_width}:{output_height}:flags=neighbor",
                "-c:v", "png", "-f", "image2pipe", "-",
            ],
            input=pixels, stdout=subprocess.PIPE, check=True,
        ).stdout
        output.write_bytes(png)
        print(
            f"{output.relative_to(ROOT)} "
            f"({output_width}x{output_height}, {len(GLYPHS)} glyph cells)"
        )


if __name__ == "__main__":
    main()
