#!/usr/bin/env python3
"""Rasterize the Fallout vector icon masters at each native rEFInd size."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
MASTERS = ROOT / "masters/icons"
INVENTORY = ROOT / "inventory.json"
PROFILE_NAME = re.compile(r"[1-9][0-9]*-[1-9][0-9]*")
SVG = "http://www.w3.org/2000/svg"
PHOSPHOR = "#83f795"
SAMPLE_SIDE = 256
LUMA = (0.24, 0.65, 0.11)
RAMP = ((54, 128, 72), (126, 241, 146), (194, 255, 173))
ET.register_namespace("", SVG)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


class PngImage(ctypes.Structure):
    """libpng's public png_image structure for its simplified RGBA API."""

    _fields_ = [
        ("opaque", ctypes.c_void_p),
        ("version", ctypes.c_uint32),
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("format", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("colormap_entries", ctypes.c_uint32),
        ("warning_or_error", ctypes.c_uint32),
        ("message", ctypes.c_char * 64),
    ]


def load_png_library():
    png = ctypes.CDLL("libpng16.so.16")
    image_ptr = ctypes.POINTER(PngImage)
    png.png_image_begin_read_from_memory.argtypes = [image_ptr, ctypes.c_void_p, ctypes.c_size_t]
    png.png_image_finish_read.argtypes = [
        image_ptr, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p,
    ]
    png.png_image_free.argtypes = [image_ptr]
    png.png_image_free.restype = None
    return png


def rasterize(rsvg, artwork, size):
    command = [rsvg, "-w", str(size), "-h", str(size)]
    return subprocess.run(command, input=artwork.encode(), check=True, capture_output=True).stdout


def sample_rgba(png, data):
    image = PngImage(version=1)
    try:
        if not png.png_image_begin_read_from_memory(ctypes.byref(image), data, len(data)):
            raise ValueError(image.message.decode())
        if (image.width, image.height) != (SAMPLE_SIDE, SAMPLE_SIDE):
            raise ValueError("unexpected SVG sample dimensions")
        image.format = 3  # PNG_FORMAT_RGBA
        pixels = (ctypes.c_ubyte * (image.width * image.height * 4))()
        if not png.png_image_finish_read(ctypes.byref(image), None, pixels, 0, None):
            raise ValueError(image.message.decode())
        return bytes(pixels)
    finally:
        png.png_image_free(ctypes.byref(image))


def svg(body):
    return f'<svg xmlns="{SVG}" viewBox="0 0 100 100" color="{PHOSPHOR}">{body}</svg>'


def normalize_source(source, name):
    root = ET.fromstring(source)
    if root.tag != f"{{{SVG}}}svg":
        raise ValueError(f"{name}: master must be an SVG")
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] in {"image", "feImage", "text", "foreignObject"}:
            raise ValueError(f"{name}: use vector paths without images or font-dependent text")
    viewbox = root.get("viewBox")
    if viewbox is None:
        dimensions = [root.get(key, "").removesuffix("px") for key in ("width", "height")]
        if any(not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", dim) for dim in dimensions):
            raise ValueError(f"{name}: SVG needs a viewBox or explicit pixel dimensions")
        viewbox = "0 0 " + " ".join(dimensions)
    root.attrib.update({
        "viewBox": viewbox, "x": "0", "y": "0", "width": "100", "height": "100",
        "preserveAspectRatio": "xMidYMid meet",
    })
    return ET.tostring(root, encoding="unicode")


def sample_style(pixels):
    """Measure visible bounds and source contrast. Only the SVG is rendered to disk."""
    left = top = SAMPLE_SIDE
    right = bottom = -1
    histogram = Counter()
    visible = 0
    for position in range(0, len(pixels), 4):
        red, green, blue, alpha = pixels[position:position + 4]
        if alpha >= 32:
            y, x = divmod(position // 4, SAMPLE_SIDE)
            left = min(left, x)
            top = min(top, y)
            right = max(right, x)
            bottom = max(bottom, y)
        if alpha >= 224:
            light = round(sum(weight * channel for weight, channel in zip(LUMA, (red, green, blue))))
            histogram[light] += 1
            visible += 1
    if not visible:
        raise ValueError("no opaque mark in the vector source")
    levels = sorted(histogram)
    low = high = None
    cumulative = 0
    for value in levels:
        cumulative += histogram[value]
        if low is None and cumulative >= visible * 0.02:
            low = value
        if cumulative >= visible * 0.98:
            high = value
            break
    return (left, top, right + 1, bottom + 1), low, high


def phosphor_filter(low, high):
    # Monochrome artwork keeps one bright emission color. Multi-tone art uses
    # its own contrast range, so blue and red logos stay legible after tinting.
    if high - low < 19:
        rows = ["0 0 0 0 " + str(channel / 255) for channel in (131, 247, 149)]
        effects = f'<feColorMatrix values="{" ".join(rows)} 0 0 0 1 0"/>'
    else:
        span = (high - low) / 255
        gray = " ".join(f"{weight / span:.6f}" for weight in LUMA)
        row = f"{gray} 0 {-low / (high - low):.6f}"
        transfer = []
        for channel, values in zip("RGB", zip(*RAMP)):
            stops = " ".join(f"{value / 255:.6f}" for value in values)
            transfer.append(f'<feFunc{channel} type="table" tableValues="{stops}"/>')
        effects = (
            f'<feColorMatrix values="{row} {row} {row} 0 0 0 1 0"/>'
            f'<feComponentTransfer>{"".join(transfer)}</feComponentTransfer>'
        )
    return (
        '<filter id="fallout-crt-ramp" filterUnits="userSpaceOnUse" '
        'x="0" y="0" width="100" height="100" color-interpolation-filters="sRGB">'
        f"{effects}</filter>"
    )


def glyph_extent(name):
    if name.startswith("os_"):
        return 73
    if name.startswith("arrow_"):
        return 55
    if name.startswith("vol_"):
        return 80
    return 68


def icon_svg(rsvg, png, name, drawings):
    stem = Path(name).stem
    if stem in drawings:
        source = svg(drawings[stem])
    else:
        source = (MASTERS / "reference" / f"{stem}.svg").read_text()
    mark = normalize_source(source, name)
    pixels = sample_rgba(png, rasterize(rsvg, svg(mark), SAMPLE_SIDE))
    bounds, low, high = sample_style(pixels)
    left, top, right, bottom = bounds
    scale = glyph_extent(name) * SAMPLE_SIDE / (100 * max(right - left, bottom - top))
    x = 50 - (left + right) * 50 * scale / SAMPLE_SIDE
    y = 50 - (top + bottom) * 50 * scale / SAMPLE_SIDE
    corners = ""
    if name.startswith("os_"):
        corners = ('<path d="M8 19V8h11m62 0h11v11m0 62v11H81m-62 0H8V81" '
                   'fill="none" stroke="#6ee581" stroke-opacity=".39" stroke-width="1.2"/>')
    return svg(
        f"<defs>{phosphor_filter(low, high)}</defs>{corners}"
        f'<g filter="url(#fallout-crt-ramp)"><g transform="translate({x:.6f} {y:.6f}) '
        f'scale({scale:.6f})">{mark}</g></g>'
    )


def selection_svg(dark):
    glow = ".22" if dark else ".27"
    edge = "#7ded8b" if dark else "#b6f6bc"
    return svg(f"""
        <rect x="4.5" y="4.5" width="91" height="91" rx="6"
              fill="#67d97a" fill-opacity="{glow}"
              stroke="{edge}" stroke-opacity=".62" stroke-width="1"/>
        <path d="M5 24V11a6 6 0 0 1 6-6h13m52 0h13a6 6 0 0 1 6 6v13
                 m0 52v13a6 6 0 0 1-6 6H76m-52 0H11a6 6 0 0 1-6-6V76"
              fill="none" stroke="{edge}" stroke-opacity=".86" stroke-width="2.1"/>
    """)


def resolve_profiles(inventory, reference):
    if reference is None:
        return inventory["reference_profiles"]
    folders = sorted(
        folder for folder in (reference / "icons").iterdir()
        if folder.is_dir() and PROFILE_NAME.fullmatch(folder.name)
    )
    if not folders:
        raise ValueError(f"No icon size profiles in {reference / 'icons'}")
    return {folder.name: sorted(file.name for file in folder.glob("*.png"))
            for folder in folders}


def dimensions(name, large, small):
    if name.startswith("selection"):
        return large * 9 // 8 if name.endswith("-big.png") else small * 4 // 3
    if name.startswith("os_"):
        return large
    if name.startswith("vol_"):
        return large // 4
    return small


def render(task):
    rsvg, output, size, artwork = task
    rendered = rasterize(rsvg, artwork, size)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(rendered)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, metavar="REPOSITORY",
                        help="discover icon profiles from a checked-out reference theme")
    args = parser.parse_args()
    rsvg = shutil.which("rsvg-convert")
    if rsvg is None:
        parser.error("rsvg-convert is required")
    try:
        inventory = json.loads(INVENTORY.read_text())
        drawings = json.loads((MASTERS / "original-glyphs.json").read_text())
        profiles = resolve_profiles(inventory, args.reference)
        skipped = set(inventory["replaced_reference_banners"])
        supplemental = set(inventory["additional_icons"])
        names = {name for files in profiles.values() for name in files} - skipped
        png = load_png_library()
        artwork = {}
        for name in sorted(names | supplemental):
            if name.startswith("selection"):
                artwork[name] = selection_svg("_dark" in name)
            else:
                try:
                    artwork[name] = icon_svg(rsvg, png, name, drawings)
                except (OSError, ValueError, ET.ParseError) as error:
                    raise ValueError(f"{name}: {error}") from error
        tasks = []
        for profile, files in profiles.items():
            large, small = map(int, profile.split("-"))
            for name in sorted((set(files) - skipped) | supplemental):
                directory = "selections" if name.startswith("selection") else "icons"
                output = ROOT / directory / profile / name
                tasks.append((rsvg, output, dimensions(name, large, small), artwork[name]))
        with ThreadPoolExecutor(max_workers=4) as pool:
            for _ in pool.map(render, tasks):
                pass
        print(f"Rendered {len(tasks)} icons and selection graphics across {len(profiles)} profiles.")
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr.decode(errors="replace") or str(error))
    except (OSError, ValueError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
