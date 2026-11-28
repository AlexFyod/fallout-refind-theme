#!/usr/bin/env python3
"""Build native-size boot-menu mockups and per-profile icon contact sheets."""

import argparse
from base64 import b64encode
from functools import cache
import json
import math
import re
import shutil
import subprocess

from asset_validation import ROOT, decode_png, png_dimensions


LOADERS = tuple(f"os_{name}.png" for name in ("arch", "fedora", "ubuntu", "windows", "freebsd", "nixos"))
TOOLS = ("tool_shell.png", "func_firmware.png", "func_shutdown.png", "func_reset.png")
LABELS = ("Boot Arch Linux", "Boot Fedora", "Boot Ubuntu", "Boot Windows", "Boot FreeBSD", "Boot NixOS")
HORIZONTAL_GAP = 8
VERTICAL_GAP = 16


@cache
def image_source(path):
    return "data:image/png;base64," + b64encode(path.read_bytes()).decode("ascii")


def image(path, x, y, width, height):
    return (
        f'<image x="{x}" y="{y}" width="{width}" height="{height}" '
        f'xlink:href="{image_source(path)}"/>'
    )


@cache
def glyph_paths(path):
    width, height = png_dimensions(path)
    cell_width = width // 96
    alpha = decode_png(path, (width, height))[3::4]
    glyphs = []
    for cell in range(96):
        pieces = []
        for row in range(height):
            offset = row * width + cell * cell_width
            for run in re.finditer(rb"[\x80-\xff]+", alpha[offset:offset + cell_width]):
                length = run.end() - run.start()
                pieces.append(f"M{run.start()} {row}h{length}v1h-{length}z")
        glyphs.append("".join(pieces))
    return cell_width, height, glyphs


def text_line(font, text, center_x, top_y, color, scale=1):
    cell, _, glyphs = font
    x = center_x - cell * len(text) * scale / 2
    paths = []
    for index, character in enumerate(text):
        glyph = ord(character) - 32 if 32 <= ord(character) <= 126 else 95
        if glyphs[glyph]:
            paths.append(f'<path d="{glyphs[glyph]}" transform="translate({index * cell})"/>')
    return (
        f'<g fill="{color}" transform="translate({x} {top_y}) scale({scale})">'
        + "".join(paths) + "</g>"
    )


def render(filename, width, height, layers):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        + "".join(layers) + "</svg>"
    )
    destination = ROOT / "previews" / filename
    subprocess.run(["rsvg-convert", "--output", str(destination)], input=svg.encode(), check=True)
    print(f"Wrote {destination.relative_to(ROOT)}")


def tile_row(width, tile_size, icon_size, icons, top, selected=None, selection=None):
    row_width = len(icons) * (tile_size + HORIZONTAL_GAP) - HORIZONTAL_GAP
    if row_width > width:
        raise ValueError("preview row is wider than the screen")
    left = (width - row_width) // 2
    inset = (tile_size - icon_size) // 2
    layers = []
    for index, path in enumerate(icons):
        x = left + index * (tile_size + HORIZONTAL_GAP)
        if index == selected:
            layers.append(image(selection, x, top, tile_size, tile_size))
        layers.append(image(path, x + inset, top + inset, icon_size, icon_size))
    return layers


def mockup(mode, profile, font, selected):
    width, height = map(int, mode.split("x"))
    big, small = map(int, profile.split("-"))
    select_big, select_small = big * 9 // 8, small * 4 // 3
    big_top = height // 2 - select_big // 2
    small_top = big_top + select_big + VERTICAL_GAP
    label_top = small_top + select_small + VERTICAL_GAP
    icons = ROOT / "icons" / profile
    selections = ROOT / "selections" / profile
    max_visible = width // (select_big + HORIZONTAL_GAP) - 1
    if max_visible < 1 or label_top + 2 * (font[1] + 4) > height:
        raise ValueError(f"{profile} cannot display a full mockup at {mode}")
    loaders = LOADERS[:max_visible]
    selected = selected % len(loaders)
    show_tool_selection = mode == "1920x1200"
    layers = [image(ROOT / "backgrounds" / f"background-{mode}.png", 0, 0, width, height)]
    layers += tile_row(
        width, select_big, big, [icons / name for name in loaders], big_top,
        None if show_tool_selection else selected,
        selections / "selection-big.png",
    )
    layers += tile_row(
        width, select_small, small, [icons / name for name in TOOLS], small_top,
        3 if show_tool_selection else None,
        selections / "selection-small.png",
    )
    label = "Reboot" if show_tool_selection else LABELS[selected]
    layers.append(text_line(font, label, width // 2, label_top + 2, "#ffffff"))
    if not show_tool_selection:
        layers.append(text_line(font, "Booting in 8 seconds", width // 2, label_top + font[1] + 6, "#ffffff"))
    layers += [
        text_line(
            font, "Use arrow keys to move cursor; Enter to boot;",
            width // 2, height - 3 * font[1] + 2, "#ffffff",
        ),
        text_line(
            font, "Insert, Tab, or F2 for more options; Esc or Backspace to refresh",
            width // 2, height - 2 * font[1] + 2, "#ffffff",
        ),
        text_line(font, f"PREVIEW / {mode} / {profile}", width // 2, height * 0.155, "#82b58b", 0.75),
    ]
    render(f"preview-{mode}.png", width, height, layers)


def contact_sheet(font, profile="128-48"):
    icons = sorted((ROOT / "icons" / profile).glob("*.png"))
    if not icons:
        raise ValueError(f"no icons found for contact sheet profile {profile}")
    big, small = map(int, profile.split("-"))
    icon_area = min(big, 144)
    columns, cell_width, cell_height = 9, 184, icon_area + 30
    width = cell_width * columns
    height = 76 + cell_height * math.ceil(len(icons) / columns) + 16
    layers = [
        f'<rect width="{width}" height="{height}" fill="#08130b"/>',
        text_line(font, f"FALLOUT rEFInd / ICON PREVIEW / {profile}", width // 2, 20, "#b6edbf"),
    ]
    for index, path in enumerate(icons):
        row, column = divmod(index, columns)
        x, y = column * cell_width, 76 + row * cell_height
        native_size = big if path.name.startswith("os_") else small
        if path.name.startswith("vol_"):
            native_size = big // 4
        size = min(native_size, icon_area)
        layers += [
            image(path, x + (cell_width - size) // 2, y + (icon_area - size) // 2, size, size),
            text_line(font, path.stem, x + cell_width // 2, y + icon_area + 3, "#99c6a2", 0.56),
        ]
    suffix = "" if profile == "128-48" else f"-{profile}"
    render(f"icon-contact-sheet{suffix}.png", width, height, layers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="*", help="specific mode(s) to render, for example 1920x1080")
    parser.add_argument("--profile", help="override the profile used for each specified mode")
    args = parser.parse_args()
    if any(shutil.which(command) is None for command in ("ffmpeg", "rsvg-convert")):
        parser.error("ffmpeg and rsvg-convert are required")
    inventory = json.loads((ROOT / "inventory.json").read_text())
    if args.profile and args.profile not in inventory["reference_profiles"]:
        parser.error(f"unknown profile {args.profile}")
    if args.profile and not args.mode:
        parser.error("--profile requires at least one resolution")
    (ROOT / "previews").mkdir(exist_ok=True)
    normal_font = ROOT / "fonts/fixedsys.png"
    hidpi_font = ROOT / "fonts/fixedsys-hidpi.png"
    for index, mode in enumerate(args.mode or inventory["resolutions"]):
        if mode not in inventory["resolutions"]:
            parser.error(f"unknown resolution {mode}")
        height = int(mode.split("x")[1])
        default = "128-48"
        for minimum, profile in ((1440, "256-96"), (2160, "384-144"), (2880, "512-192")):
            if height >= minimum:
                default = profile
        font = glyph_paths(hidpi_font if height >= 2160 else normal_font)
        mockup(mode, args.profile or default, font, 1 if mode == "1920x1080" else index)
    if not args.mode:
        for profile in inventory["reference_profiles"]:
            contact_sheet(glyph_paths(normal_font), profile)


if __name__ == "__main__":
    main()
