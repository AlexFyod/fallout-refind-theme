#!/usr/bin/env python3
"""Compare the generated pack to the reference and decode every themed asset."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

from asset_validation import ROOT, decode_png, png_dimensions


PROFILE_NAME = re.compile(r"[0-9]+-[0-9]+")
VISIBLE_ALPHA = re.compile(rb"[\x20-\xff]")


def filenames(directory):
    return {path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_file()}


def discover_profiles(directory):
    return {
        path.name: filenames(path)
        for path in sorted(directory.iterdir())
        if path.is_dir() and PROFILE_NAME.fullmatch(path.name)
    }


def image_size(name, big, small):
    if name.startswith("selection"):
        side = big * 9 // 8 if name.endswith("-big.png") else small * 4 // 3
    elif name.startswith("os_"):
        side = big
    elif name.startswith("vol_"):
        side = big // 4
    else:
        side = small
    return side, side


def visible_bounds(alpha, width, height):
    rows = [
        row for row in range(height)
        if VISIBLE_ALPHA.search(alpha[row * width:(row + 1) * width])
    ]
    cols = [col for col in range(width) if VISIBLE_ALPHA.search(alpha[col::width])]
    if not rows or not cols:
        raise ValueError("empty or almost transparent graphic")
    return cols[0], rows[0], width - cols[-1] - 1, height - rows[-1] - 1


def validate_image(job):
    path, expected, kind = job
    try:
        actual = png_dimensions(path)
        if expected is not None and actual != expected:
            return "dimensions", f"{path.name} is {actual[0]}x{actual[1]}, expected {expected[0]}x{expected[1]}"

        raw = decode_png(path, actual, "rgb24" if kind == "preview" else "rgba")
        if kind == "preview":
            return "ok", None

        alpha = raw[3::4]
        if kind == "background":
            if alpha.count(255) != len(alpha):
                return "appearance", f"{path.name} has unexpected transparency"
            return "ok", None

        if 0 not in alpha:
            return "appearance", f"{path.name} has no transparent pixels"

        width, height = actual
        if kind == "font":
            if any(raw[channel::4].count(0) != len(alpha) for channel in range(3)):
                return "appearance", f"{path.name} must use black glyphs for rEFInd's contrast inversion"
            for cell in range(96):
                lo = cell * (width // 96)
                hi = lo + width // 96
                has_pixels = any(
                    VISIBLE_ALPHA.search(alpha[row * width + lo:row * width + hi])
                    for row in range(height)
                )
                if has_pixels != (cell != 0):
                    return "appearance", f"{path.name} has incorrect glyph coverage at cell {cell}"
            return "ok", None

        left, top, right, bottom = visible_bounds(alpha, width, height)
        if min(left, top, right, bottom) < 1:
            return "appearance", f"{path.name} touches the canvas edge"
        if kind == "icon" and max(abs(left - right), abs(top - bottom)) > width * 0.20:
            return "appearance", f"{path.name} has asymmetric margins {(left, top, right, bottom)}"
        return "ok", hashlib.sha256(raw).digest() if kind == "icon" else None
    except (OSError, ValueError) as error:
        return "invalid", f"{path.name} ({error})"


def show_list(label, items):
    print(f"  {label}: {', '.join(sorted(items)) if items else 'none'}")


def validate_profiles(inventory, reference, pool):
    expected_profiles = set(reference)
    expected_source_profiles = set(inventory["reference_profiles"])
    actual_icons = discover_profiles(ROOT / "icons")
    actual_selections = discover_profiles(ROOT / "selections")
    missing_profiles = expected_profiles - (actual_icons.keys() & actual_selections.keys())
    unexpected_profiles = (actual_icons.keys() | actual_selections.keys()) - expected_profiles
    show_list("Missing profiles", missing_profiles)
    show_list("Unexpected profiles", unexpected_profiles)
    errors = len(missing_profiles) + len(unexpected_profiles)
    if expected_profiles != expected_source_profiles:
        print("  Reference profile directories differ from inventory.json")
        errors += 1

    for profile, names in sorted(reference.items()):
        big, small = map(int, profile.split("-"))
        icons = {name for name in names if name.startswith(("os_", "tool_", "func_", "arrow_", "vol_"))}
        selection = {name for name in names if name.startswith("selection")}
        backgrounds = set(inventory["replaced_reference_banners"])
        unexpected_mapping = names - icons - selection - backgrounds
        if unexpected_mapping:
            show_list("Unclassified reference files", unexpected_mapping)
            errors += len(unexpected_mapping)

        expected_icons = icons | set(inventory["additional_icons"])
        generated_icons = actual_icons.get(profile, set())
        generated_selection = actual_selections.get(profile, set())
        missing_icons = expected_icons - generated_icons
        unexpected_icons = generated_icons - expected_icons
        missing_selection = selection - generated_selection
        unexpected_selection = generated_selection - selection
        print(
            f"{profile}: {len(icons)} reference icons, {len(expected_icons)} expected with supplements, "
            f"{len(generated_icons)} generated. {len(selection)} selectors expected, "
            f"{len(generated_selection)} generated."
        )
        show_list("Missing filenames", missing_icons | missing_selection)
        show_list("Unexpected filenames", unexpected_icons | unexpected_selection)
        counts = [missing_icons, unexpected_icons, missing_selection, unexpected_selection]
        errors += sum(map(len, counts))

        jobs = [
            (ROOT / directory / profile / name, image_size(name, big, small), kind)
            for directory, kind, files in (
                ("icons", "icon", generated_icons),
                ("selections", "selection", generated_selection),
            )
            for name in sorted(files)
        ]
        findings = {"dimensions": [], "invalid": [], "appearance": [], "duplicate": []}
        by_digest = {}
        for (path, _, kind), (status, detail) in zip(jobs, pool.map(validate_image, jobs)):
            if status != "ok":
                findings[status].append(detail)
            elif kind == "icon":
                if detail in by_digest:
                    findings["duplicate"].append(f"{by_digest[detail]} / {path.name}")
                by_digest[detail] = path.name
        show_list("Incorrect dimensions", findings["dimensions"])
        show_list("Invalid images", findings["invalid"])
        show_list("Transparency or alignment issues", findings["appearance"])
        show_list("Pixel-identical icons", findings["duplicate"])
        errors += sum(map(len, findings.values()))
    return errors


def validate_backgrounds(inventory, pool):
    expected = {f"background-{mode}.png" for mode in inventory["resolutions"]}
    actual = filenames(ROOT / "backgrounds")
    missing, unexpected = expected - actual, actual - expected
    print(f"Backgrounds: {len(expected)} expected, {len(actual)} generated.")
    show_list("Missing filenames", missing)
    show_list("Unexpected filenames", unexpected)
    jobs = [
        (
            ROOT / "backgrounds" / name,
            tuple(map(int, name.removeprefix("background-").removesuffix(".png").split("x"))),
            "background",
        )
        for name in sorted(expected & actual)
    ]
    findings = [detail for status, detail in pool.map(validate_image, jobs) if status != "ok"]
    show_list("Image errors", findings)
    return len(missing) + len(unexpected) + len(findings)


def validate_previews(previews):
    jobs = ((ROOT / "previews" / name, spec, "preview") for name, spec in previews.items())
    findings = [detail for status, detail in map(validate_image, jobs) if status != "ok"]
    print(f"Previews: {len(previews) - len(findings)}/{len(previews)} validated.")
    show_list("Image errors", findings)
    return len(findings)


def validate_manual_config(inventory):
    prefix = "themes/fallout-refind-theme"
    path = ROOT / "theme.conf"
    try:
        settings = {}
        for line in path.read_text().splitlines():
            fields = line.partition("#")[0].split(maxsplit=1)
            if not fields:
                continue
            key, value = fields
            if key in settings:
                raise ValueError(f"duplicate directive {key}")
            settings[key] = value
        mode = Path(settings["banner"]).stem.removeprefix("background-")
        profile = Path(settings["icons_dir"]).name
        if mode not in inventory["resolutions"] or profile not in inventory["reference_profiles"]:
            raise ValueError("unknown display mode or icon profile")
        big, small = profile.split("-")
        font = "fixedsys-hidpi.png" if int(mode.split("x")[1]) >= 2160 else "fixedsys.png"
        expected = {
            "banner": f"{prefix}/backgrounds/background-{mode}.png",
            "banner_scale": "noscale",
            "icons_dir": f"{prefix}/icons/{profile}",
            "big_icon_size": big,
            "small_icon_size": small,
            "selection_big": f"{prefix}/selections/{profile}/selection-big.png",
            "selection_small": f"{prefix}/selections/{profile}/selection-small.png",
            "font": f"{prefix}/fonts/{font}",
        }
        if "resolution" in settings:
            expected["resolution"] = mode.replace("x", " ")
        if settings != expected:
            raise ValueError("directives or relative paths do not match the selected mode and profile")
        for key in ("banner", "icons_dir", "selection_big", "selection_small", "font"):
            if not (ROOT / settings[key].removeprefix(prefix + "/")).exists():
                raise ValueError(f"missing bundled {key} asset")
    except (OSError, KeyError, ValueError) as error:
        print(f"Manual theme.conf validation failed: {error}")
        return 1
    print("Manual theme.conf: relative paths and directives validated.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--reference", type=Path, help="reference checkout to compare")
    source.add_argument("--snapshot", action="store_true",
                        help="compare to the bundled inventory without reading a reference checkout")
    parser.add_argument("--with-previews", action="store_true", help="also validate required previews")
    args = parser.parse_args()
    if shutil.which("ffmpeg") is None:
        parser.error("ffmpeg is required for PNG decoding")
    inventory = json.loads((ROOT / "inventory.json").read_text())
    if args.reference is not None and not (args.reference / "icons").is_dir():
        parser.error(f"no icons directory in {args.reference}")
    reference_path = args.reference or ROOT.parent / "refind-theme-regular"
    using_checkout = not args.snapshot and (reference_path / "icons").is_dir()
    if using_checkout:
        print(f"Reference: {reference_path}")
        reference = discover_profiles(reference_path / "icons")
    else:
        print("Reference: bundled inventory.json")
        reference = {profile: set(names) for profile, names in inventory["reference_profiles"].items()}

    if not (ROOT / "icons").is_dir() or not (ROOT / "selections").is_dir():
        parser.error("generated icons and selections are missing")

    if using_checkout:
        snapshot = {profile: set(names) for profile, names in inventory["reference_profiles"].items()}
        if snapshot != reference:
            print("Reference checkout differs from the bundled inventory.", file=sys.stderr)
            inventory_error = 1
        else:
            inventory_error = 0
    else:
        inventory_error = 0

    print("Reference bg.png and bg_dark.png are represented by the native-resolution background set.")
    with ThreadPoolExecutor(max_workers=4) as pool:
        errors = inventory_error + validate_backgrounds(inventory, pool)
        errors += validate_profiles(inventory, reference, pool)
    for font, size in (("fixedsys.png", (1536, 34)), ("fixedsys-hidpi.png", (3072, 68))):
        status, detail = validate_image((ROOT / "fonts" / font, size, "font"))
        print(f"{font} 96-cell font: {'validated' if status == 'ok' else detail}")
        errors += status != "ok"
    errors += validate_manual_config(inventory)
    if args.with_previews:
        modes = inventory["resolutions"]
        previews = {f"preview-{mode}.png": tuple(map(int, mode.split("x"))) for mode in modes}
        for profile in inventory["reference_profiles"]:
            suffix = "" if profile == "128-48" else f"-{profile}"
            previews[f"icon-contact-sheet{suffix}.png"] = None
        errors += validate_previews(previews)
    print(f"Validation {'failed with ' + str(errors) + ' issue(s)' if errors else 'passed'}.")
    return bool(errors)


if __name__ == "__main__":
    sys.exit(main())
