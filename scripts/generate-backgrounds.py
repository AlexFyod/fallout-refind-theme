#!/usr/bin/env python3
"""Recompose the original Fallout CRT in each native display resolution."""

import argparse
import base64
import json
from pathlib import Path
import shutil
from statistics import median
import subprocess


ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "masters/background/grub-background.png"
SOURCE_WIDTH = 1920
SOURCE_HEIGHT = 1080


def run(arguments, data=None):
    return subprocess.run(arguments, input=data, stdout=subprocess.PIPE, check=True).stdout


def decode_source():
    pixels = run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(MASTER),
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
    )
    if len(pixels) != SOURCE_WIDTH * SOURCE_HEIGHT * 3:
        raise ValueError(f"{MASTER.name} must be {SOURCE_WIDTH}x{SOURCE_HEIGHT} RGB artwork")
    return pixels


def extract_art(pixels, bounds, color):
    left, top, right, bottom = bounds
    matte = bytearray()
    for row in range(top, bottom):
        row_start = row * SOURCE_WIDTH * 3
        reds = pixels[row_start + left * 3:row_start + right * 3:3]

        # Estimate the blank phosphor in this source scanline. The foreground
        # red channel separates the graphic cleanly from the dark-green field.
        floor = median(pixels[row_start + x * 3] for x in (260, 360, 483, 1350))
        bright = sorted(value for value in reds if value > 70)
        foreground = bright[9 * len(bright) // 10] if bright else 105
        foreground = max(96, foreground)
        for red in reds:
            alpha = (red - floor) / (foreground - floor)
            matte.extend((*color, round(255 * max(0, min(1, (alpha - 0.10) / 0.87)))))
    return bytes(matte), right - left, bottom - top


def artwork_image(art, width, height, left, top):
    pixels, original_width, original_height = art
    png = run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-video_size", f"{original_width}x{original_height}", "-i", "-",
            "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=lanczos",
            "-c:v", "png", "-f", "image2pipe", "-",
        ],
        pixels,
    )
    data = base64.b64encode(png).decode("ascii")
    return (
        f'<image x="{left}" y="{top}" width="{width}" height="{height}"'
        f' xlink:href="data:image/png;base64,{data}"/>'
    )


def render(width, height, header, mascot):
    # The original is a full-screen CRT. Draw new corners and phosphor without
    # using the source canvas as a fixed-aspect box.
    border = max(12, round(height * 0.017))
    radius = round(height * 0.057)
    stroke = max(1, round(height / 900))
    scanline = max(5, min(16, round(height * 0.008)))
    screen_width = width - 2 * border
    screen_height = height - 2 * border
    screen = (
        f'x="{border}" y="{border}" width="{screen_width}" '
        f'height="{screen_height}" rx="{radius}"'
    )

    # Keep the header well above rEFInd's centered menu. Art scales with
    # height, with a width bound that gives narrow screens more room near the
    # menu. Wide screens gain phosphor field and keep art in the same corners.
    header_width = round(min(width * 0.68, height * 0.65))
    header_height = round(header_width * header[2] / header[1])
    title = artwork_image(
        header, header_width, header_height, (width - header_width) // 2,
        round(height * 0.042),
    )
    mascot_bottom = height - border - round(height * 0.022)
    mascot_height = min(height * 0.36, width * 0.245)
    if width < 1440:
        # The longer stock rEFInd hint spans the mascot on compact displays.
        # Its two lines start 3 and 2 Fixedsys cells above the bottom edge.
        mascot_bottom = min(mascot_bottom, height - 3 * 34 - 8)
        mascot_height = min(mascot_height, mascot_bottom - height * 0.60)
    mascot_height = round(mascot_height)
    mascot_width = round(mascot_height * mascot[1] / mascot[2])
    figure = artwork_image(
        mascot, mascot_width, mascot_height,
        width - mascot_width - border - round(height * 0.029),
        mascot_bottom - mascot_height,
    )

    # One broad phosphor field and darker edges preserve the source treatment.
    # The separate scanlines repeat at an integral pixel pitch, including
    # across the art at reduced opacity.
    return f"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
  width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <clipPath id="screen"><rect {screen}/></clipPath>
    <linearGradient id="phosphor" x2="0" y2="1" gradientUnits="objectBoundingBox">
      <stop stop-color="#20442a"/>
      <stop offset=".13" stop-color="#11321b"/>
      <stop offset=".30" stop-color="#071c0c"/>
      <stop offset=".62" stop-color="#071a0b"/>
      <stop offset=".93" stop-color="#0b2210"/>
      <stop offset="1" stop-color="#113218"/>
    </linearGradient>
    <linearGradient id="shade">
      <stop stop-color="#000a03" stop-opacity=".38"/>
      <stop offset=".13" stop-color="#000a03" stop-opacity="0"/>
      <stop offset=".87" stop-color="#000a03" stop-opacity="0"/>
      <stop offset="1" stop-color="#000a03" stop-opacity=".38"/>
    </linearGradient>
    <linearGradient id="scan" x2="0" y2="1" gradientUnits="objectBoundingBox">
      <stop stop-color="#091b0d" stop-opacity=".70"/>
      <stop offset=".22" stop-color="#173b20" stop-opacity=".38"/>
      <stop offset=".46" stop-color="#4d9b5a" stop-opacity=".23"/>
      <stop offset=".58" stop-color="#4d9b5a" stop-opacity=".23"/>
      <stop offset=".82" stop-color="#173b20" stop-opacity=".44"/>
      <stop offset="1" stop-color="#091b0d" stop-opacity=".70"/>
    </linearGradient>
    <pattern id="lines" width="1" height="{scanline}" patternUnits="userSpaceOnUse">
      <rect width="1" height="{scanline}" fill="url(#scan)"/>
    </pattern>
    <linearGradient id="rim" x2="0" y2="1" gradientUnits="objectBoundingBox">
      <stop stop-color="#437854"/>
      <stop offset=".12" stop-color="#254d30"/>
      <stop offset=".54" stop-color="#102718"/>
      <stop offset="1" stop-color="#23442a"/>
    </linearGradient>
  </defs>
  <rect width="{width}" height="{height}" fill="#030603"/>
  <g clip-path="url(#screen)">
    <rect {screen} fill="url(#phosphor)"/>
    <rect {screen} fill="url(#shade)"/>
    <rect width="{width}" height="{height}" fill="url(#lines)"/>
    {title}
    {figure}
    <rect width="{width}" height="{height}" fill="url(#lines)" opacity=".20"/>
  </g>
  <rect {screen} fill="none" stroke="url(#rim)" stroke-width="{stroke}"/>
</svg>""".encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    supported = json.loads((ROOT / "inventory.json").read_text())["resolutions"]
    parser.add_argument(
        "resolutions", metavar="WIDTHxHEIGHT", nargs="*",
        help="generate only these resolutions (default: all in inventory.json)",
    )
    args = parser.parse_args()
    resolutions = args.resolutions or supported
    for resolution in resolutions:
        if resolution not in supported:
            parser.error(f"{resolution!r} is not in inventory.json")
    for command in ("ffmpeg", "rsvg-convert"):
        if not shutil.which(command):
            parser.error(f"{command} is required")

    pixels = decode_source()
    header = extract_art(pixels, (579, 43, 1288, 135), (112, 222, 133))
    mascot = extract_art(pixels, (1400, 535, 1871, 1034), (103, 217, 122))
    output_dir = ROOT / "backgrounds"
    output_dir.mkdir(exist_ok=True)
    for resolution in resolutions:
        width, height = (int(dimension) for dimension in resolution.split("x"))
        output = output_dir / f"background-{resolution}.png"
        png = run(["rsvg-convert", "--format=png"], render(width, height, header, mascot))
        output.write_bytes(png)
        print(f"{output.relative_to(ROOT)} ({width}x{height})", flush=True)


if __name__ == "__main__":
    main()
