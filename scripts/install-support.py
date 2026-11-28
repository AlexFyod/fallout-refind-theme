#!/usr/bin/env python3
"""Validate installer inputs and publish assets before switching refind.conf."""

import argparse
import errno
import fcntl
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import struct
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
THEME = "fallout-refind-theme"
THEME_PATH = Path("themes") / THEME
MANAGED_COMMENT = "# Fallout rEFInd theme (managed by install.sh)"
INCLUDE_NAME = re.compile(r"fallout-refind-theme(?:-[0-9a-f]{24})?\.conf\Z", re.I)
TOKENS = re.compile(r'#[^\r\n]*|"(?:[^"]|"")*"|[^ \t\r\n,=#"]+')
LINE_ENDINGS = re.compile(r"\r\n|\r|\n")
MAX_CONFIG_BYTES = 128 * 1024
EFI_ARCHES = {"x64": 0x8664, "ia32": 0x014C, "aa64": 0xAA64}


@dataclass
class Plan:
    assets: dict
    generation: Path
    include: str
    theme_config: bytes
    old_config: bytes
    new_config: bytes
    warnings: list


def inventory():
    return json.loads((ROOT / "inventory.json").read_text(encoding="utf-8"))


def background_path(resolution):
    return Path("backgrounds") / f"background-{resolution}.png"


def font_path(resolution):
    _, height = dimensions(resolution, "x")
    return Path("fonts") / ("fixedsys-hidpi.png" if height >= 2160 else "fixedsys.png")


def resolutions():
    available = [item for item in inventory()["resolutions"] if (ROOT / background_path(item)).is_file()]
    if not available:
        raise ValueError("No resolution-specific backgrounds were found. Use the complete release directory.")
    return available


def dimensions(setting, separator):
    if not re.fullmatch(rf"[0-9]+{separator}[0-9]+", setting):
        raise ValueError(f"Invalid dimensions {setting!r}.")
    return tuple(map(int, setting.split(separator)))


def read_png_header(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"Missing or unsafe theme asset {path}.")
    with path.open("rb") as image:
        header = image.read(33)
    if len(header) != 33 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR":
        raise ValueError(f"Invalid PNG header in {path}.")
    return struct.unpack_from(">II", header, 16)


def add_asset(assets, path, expected):
    actual = read_png_header(ROOT / path)
    if actual != expected:
        raise ValueError(f"{path} is {actual[0]}x{actual[1]}. Expected {expected[0]}x{expected[1]}.")
    assets[path] = file_hash(ROOT / path)


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.digest()


def profile_fit(resolution, profile):
    width, height = dimensions(resolution, "x")
    big, small = dimensions(profile, "-")
    os_tile, tool_tile = big * 9 // 8, small * 4 // 3
    font_height = read_png_header(ROOT / font_path(resolution))[1]
    # rEFInd centers the large tile vertically, then adds the tool row,
    # selection label and optional countdown in that order.
    os_slots = width // (os_tile + 8) - 1
    label_bottom = height // 2 + os_tile // 2 + tool_tile + 32 + font_height
    countdown_bottom = label_bottom + font_height + 4
    if os_slots < 1 or countdown_bottom > height:
        return False, "does not fit this mode"
    noun = "icon" if os_slots == 1 else "icons"
    detail = f"up to {os_slots} visible OS {noun} before scrolling"
    if countdown_bottom > height - 3 * font_height:
        detail += ". Labels or countdown can crowd the navigation hints."
    return True, detail


def efi_application(path, machine):
    if not path.is_file() or path.is_symlink():
        return False
    with path.open("rb") as binary:
        dos = binary.read(64)
        if len(dos) < 64 or dos[:2] != b"MZ":
            return False
        binary.seek(struct.unpack_from("<I", dos, 60)[0])
        pe = binary.read(94)
    if len(pe) < 94 or pe[:4] != b"PE\0\0":
        return False
    architecture = struct.unpack_from("<H", pe, 4)[0]
    optional_size = struct.unpack_from("<H", pe, 20)[0]
    magic = struct.unpack_from("<H", pe, 24)[0]
    subsystem = struct.unpack_from("<H", pe, 92)[0]
    return architecture == machine and optional_size >= 70 and magic in (0x10B, 0x20B) and subsystem == 10


def check_path(path):
    requested = Path(path).expanduser()
    try:
        directory = requested.resolve(strict=True)
        directory_mode = directory.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError(f"The rEFInd directory does not exist: {requested}") from None
    if not stat.S_ISDIR(directory_mode):
        raise ValueError(f"The rEFInd path is not a directory: {directory}")
    config = directory / "refind.conf"
    try:
        config_mode = config.lstat().st_mode
    except FileNotFoundError:
        config_mode = 0
    if not stat.S_ISREG(config_mode):
        raise ValueError(f"A regular refind.conf file is required in {directory}.")
    candidates = {item.name.casefold(): item for item in directory.iterdir() if item.suffix.lower() == ".efi"}
    for arch, machine in EFI_ARCHES.items():
        standard = candidates.get(f"refind_{arch}.efi")
        if standard is not None and efi_application(standard, machine):
            return directory
        fallback = candidates.get(f"boot{arch}.efi")
        if fallback is not None and efi_application(fallback, machine):
            contents = fallback.read_bytes().lower()
            if b"refind" in contents or "refind".encode("utf-16-le") in contents:
                return directory
    raise ValueError(f"No rEFInd EFI application was found next to {config}. Check the installation directory.")


def writable(path):
    if not (path.stat().st_mode & 0o222) or not os.access(path, os.W_OK):
        raise ValueError(f"The destination is read-only or not writable: {path}. Check mount and file permissions.")


def check_directory(path):
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError(f"Expected a real directory at {path}. Resolve the path before installing.")


def config_text(raw):
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le"), "utf-16-le", raw[:2]
    if raw.startswith(b"\xfe\xff"):
        raise ValueError("rEFInd reads UTF-16 little-endian configuration. Convert refind.conf before installing.")
    if b"\0" in raw:
        raise ValueError("refind.conf contains NUL bytes. Save it as plain text or UTF-16 LE with a BOM.")
    # A byte-for-byte mapping preserves UTF-8 and legacy single-byte files alike.
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    return raw[len(bom):].decode("latin-1"), "latin-1", bom


def read_config_file(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError(f"{path} exceeds rEFInd's 128 KiB configuration limit.")
    return raw


def config_lines(content):
    start = 0
    for newline in LINE_ENDINGS.finditer(content):
        yield content[start:newline.end()]
        start = newline.end()
    if start < len(content):
        yield content[start:]


def tokenize(line):
    fields = []
    for token in TOKENS.findall(line):
        if token.startswith("#"):
            break
        if token.startswith('"'):
            token = token[1:-1].replace('""', '"')
        fields.append(token)
    return fields


def include_path(value):
    return posixpath.normpath(value.replace("\\", "/")).lower()


def is_managed_include(fields):
    if len(fields) != 2 or fields[0].lower() != "include":
        return False
    path = include_path(fields[1])
    return bool(INCLUDE_NAME.fullmatch(path)) or path == f"{THEME_PATH.as_posix()}/theme.conf"


def existing_graphics(directory, lines):
    """Read visual suppressors and resolution from local config includes in rEFInd order."""
    hidden = set()
    settings = {}

    def read_visuals(fields):
        if fields:
            name = fields[0].lower()
            if name == "hideui":
                hidden.update(value.lower() for value in fields[1:])
            if name in {"textonly", "screensaver", "resolution"}:
                settings[name] = [value.lower() for value in fields[1:]]

    for line in lines:
        fields = tokenize(line)
        if len(fields) == 2 and fields[0].lower() == "include":
            relative = Path(fields[1].replace("\\", "/"))
            if relative.is_absolute() or ".." in relative.parts:
                continue
            path = directory / relative
            if path.resolve().is_relative_to(directory) and not path.is_symlink() and path.is_file():
                for included in config_lines(config_text(read_config_file(path))[0]):
                    read_visuals(tokenize(included))
        else:
            read_visuals(fields)
    return hidden, settings


def prepare_config(directory, old, include):
    content, encoding, bom = config_text(old)
    newline_search = LINE_ENDINGS.search(content)
    newline = newline_search.group() if newline_search else "\n"
    lines = [line for line in config_lines(content)
             if line.rstrip("\r\n") != MANAGED_COMMENT and not is_managed_include(tokenize(line))]
    preserved = "".join(lines)
    if preserved and not preserved.endswith(("\r", "\n")):
        preserved += newline
    updated = bom + (preserved + MANAGED_COMMENT + newline + f"include {include}" + newline).encode(encoding)
    if len(updated) > MAX_CONFIG_BYTES:
        raise ValueError("refind.conf would exceed rEFInd's 128 KiB configuration limit. Reduce it before installing.")
    return updated, existing_graphics(directory, lines)


def theme_text(directory, resolution, profile, mode):
    big, small = dimensions(profile, "-")
    icons = directory / "icons" / profile
    selections = directory / "selections" / profile
    config = [
        "# Fallout rEFInd theme, generated by install.sh",
        f"banner {(directory / background_path(resolution)).as_posix()}",
        "banner_scale noscale",
        f"icons_dir {icons.as_posix()}",
        f"big_icon_size {big}",
        f"small_icon_size {small}",
        f"selection_big {(selections / 'selection-big.png').as_posix()}",
        f"selection_small {(selections / 'selection-small.png').as_posix()}",
        f"font {(directory / font_path(resolution)).as_posix()}",
    ]
    if mode == "request":
        width, height = dimensions(resolution, "x")
        config.append(f"resolution {width} {height}")
    return ("\n".join(config) + "\n").encode("ascii")


def build_plan(directory, resolution, profile, mode):
    config = inventory()
    if resolution not in config["resolutions"] or profile not in config["reference_profiles"]:
        raise ValueError("Select a listed resolution and icon profile.")
    if not profile_fit(resolution, profile)[0]:
        raise ValueError(f"The {profile} profile does not fit {resolution}.")
    assets = {}
    add_asset(assets, background_path(resolution), dimensions(resolution, "x"))
    font = font_path(resolution)
    font_width, font_height = read_png_header(ROOT / font)
    if not font_width or font_width % 96 or not font_height:
        raise ValueError("Fixedsys must be a strip of 96 equal-width glyphs.")
    assets[font] = file_hash(ROOT / font)

    big, small = dimensions(profile, "-")
    names = set(config["reference_profiles"][profile] + config["additional_icons"])
    for name in sorted(names.difference(config["replaced_reference_banners"])):
        if Path(name).name != name or not name.endswith(".png"):
            raise ValueError(f"Invalid asset name {name!r} in inventory.json.")
        if name.startswith("selection"):
            size = big * 9 // 8 if name.endswith("-big.png") else small * 4 // 3
            path = Path("selections") / profile / name
        else:
            size = big if name.startswith("os_") else small
            if name.startswith("vol_"):
                size = big // 4
            path = Path("icons") / profile / name
        add_asset(assets, path, (size, size))

    digest = hashlib.sha256(theme_text(THEME_PATH, resolution, profile, mode))
    for path, checksum in assets.items():
        digest.update(path.as_posix().encode("ascii") + b"\0" + checksum)
    identifier = digest.hexdigest()[:24]
    generation = THEME_PATH / identifier
    include = f"{THEME}-{identifier}.conf"
    old = read_config_file(directory / "refind.conf")
    updated, (hidden, settings) = prepare_config(directory, old, include)
    warnings = []
    if "banner" in hidden or "all" in hidden:
        warnings.append("Existing hideui settings hide the wallpaper. Adjust hideui if you want the wallpaper visible.")
    if settings.get("textonly", ["off"]) in ([], ["true"], ["on"], ["1"]):
        warnings.append("Existing textonly settings can prevent graphics. Review them before rebooting.")
    if settings.get("screensaver") == ["-1"]:
        warnings.append("Existing screensaver -1 can hide the wallpaper until a key is pressed.")
    previous_mode = settings.get("resolution")
    if mode == "keep" and previous_mode and previous_mode != resolution.split("x"):
        warnings.append("The existing resolution directive will remain active: " + " ".join(previous_mode))
    return Plan(assets, generation, include, theme_text(generation, resolution, profile, mode), old, updated, warnings)


def check_existing(directory, plan):
    for relative in (Path("themes"), THEME_PATH, plan.generation):
        check_directory(directory / relative)
    for relative in ("refind.conf", "themes", THEME_PATH):
        path = directory / relative
        if path.exists():
            writable(path)
    writable(directory)
    installed = directory / plan.generation
    include = directory / plan.include
    if include.is_symlink() or (include.exists() and not include.is_file()):
        raise ValueError(f"Unsafe theme configuration destination {include}.")
    if include.exists() and include.read_bytes() != plan.theme_config:
        raise ValueError(f"The generated theme configuration {include} was changed. Move it aside to reinstall.")
    if installed.exists():
        verify_assets(installed, plan)


def verify_assets(root, plan):
    for relative, expected in plan.assets.items():
        path = root / relative
        if (not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root)
                or file_hash(path) != expected):
            raise ValueError(f"The theme asset {path} failed verification. Restore or move the affected theme directory.")


def write_file(path, contents, original=None):
    with path.open("xb") as stream:
        stream.write(contents)
        if original is not None:
            metadata = original.stat()
            new = os.fstat(stream.fileno())
            if (new.st_uid, new.st_gid) != (metadata.st_uid, metadata.st_gid):
                os.fchown(stream.fileno(), metadata.st_uid, metadata.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(metadata.st_mode))
        stream.flush()
        os.fsync(stream.fileno())


def sync_dir(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    except OSError as error:
        if error.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise
    finally:
        os.close(descriptor)


def publish(directory, plan):
    refind_conf = directory / "refind.conf"
    installed = directory / plan.generation
    include = directory / plan.include
    if plan.old_config == plan.new_config and installed.is_dir() and include.is_file():
        print("Already installed with these settings. No files were written.")
        return

    with tempfile.TemporaryDirectory(prefix=".fallout-refind-stage-", dir=directory) as temporary:
        stage = Path(temporary)
        if not installed.exists():
            asset_stage = stage / "assets"
            for relative in plan.assets:
                target = asset_stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with (ROOT / relative).open("rb") as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                    output.flush()
                    os.fsync(output.fileno())
            verify_assets(asset_stage, plan)
            for folder, _, _ in os.walk(asset_stage, topdown=False):
                sync_dir(folder)
            installed.parent.mkdir(parents=True, exist_ok=True)
            os.rename(asset_stage, installed)
            sync_dir(installed.parent)
            sync_dir(installed.parent.parent)

        if not include.exists():
            staged_include = stage / "theme.conf"
            write_file(staged_include, plan.theme_config)
            os.rename(staged_include, include)
        verify_assets(installed, plan)
        if include.read_bytes() != plan.theme_config:
            raise ValueError(f"Verification of {include} failed. refind.conf has not been changed.")

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = directory / f"refind.conf.fallout-{timestamp}.bak"
        staged_config = stage / "refind.conf"
        write_file(staged_config, plan.new_config, refind_conf)
        if read_config_file(refind_conf) != plan.old_config:
            raise ValueError("refind.conf changed during installation. Re-run to apply your settings to the new file.")
        write_file(backup, plan.old_config, refind_conf)
        sync_dir(directory)
        if read_config_file(refind_conf) != plan.old_config:
            raise ValueError("refind.conf changed during installation. Re-run to apply your settings to the new file.")
        os.replace(staged_config, refind_conf)
        sync_dir(directory)
        if read_config_file(refind_conf) != plan.new_config:
            raise ValueError(f"Could not verify the active refind.conf. A backup is available at {backup}.")

    print(f"Installed {include} and {len(plan.assets)} verified assets.")
    print(f"Backup: {backup}")
    print("To restore the previous configuration, copy this backup over refind.conf. See README.md.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("candidates")
    commands.add_parser("resolutions")
    commands.add_parser("profiles").add_argument("resolution")
    commands.add_parser("check-path").add_argument("path")
    for name in ("plan", "apply"):
        command = commands.add_parser(name)
        command.add_argument("path")
        command.add_argument("resolution")
        command.add_argument("profile")
        command.add_argument("mode", choices=("keep", "request"))
    args = parser.parse_args(argv)

    try:
        if args.command == "candidates":
            candidates = ("/boot/EFI/refind", "/efi/EFI/refind", "/boot/efi/EFI/refind")
            seen = set()
            for candidate in candidates:
                try:
                    directory = check_path(candidate)
                except (OSError, ValueError):
                    continue
                if directory not in seen:
                    print(directory)
                    seen.add(directory)
        elif args.command == "check-path":
            print(check_path(args.path))
        elif args.command == "resolutions":
            print("\n".join(resolutions()))
        elif args.command == "profiles":
            if args.resolution not in resolutions():
                raise ValueError("Select a listed resolution.")
            for profile in inventory()["reference_profiles"]:
                fit, reason = profile_fit(args.resolution, profile)
                if not (ROOT / "icons" / profile).is_dir():
                    fit, reason = False, "profile assets missing"
                print(f"{profile}\t{'available' if fit else 'unavailable'}\t{reason}")
        else:
            directory = check_path(args.path)
            lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                if args.command == "apply":
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        raise ValueError(f"Another installer is running in {directory}. Try again when it finishes.") from None
                plan = build_plan(directory, args.resolution, args.profile, args.mode)
                check_existing(directory, plan)
                if args.command == "plan":
                    print(f"\nInstallation: {directory}")
                    print(f"Wallpaper:    {args.resolution}, pixel-for-pixel")
                    print(f"Icon profile: {args.profile}")
                    print(f"Firmware mode: {'request ' + args.resolution if args.mode == 'request' else 'keep existing settings'}")
                    print(f"Theme assets: {directory / plan.generation}")
                    print(f"Theme include: {plan.include}")
                    print("An installation that changes settings backs up refind.conf before enabling the theme.")
                    for warning in plan.warnings:
                        print(f"Warning: {warning}")
                else:
                    publish(directory, plan)
            finally:
                os.close(lock)
    except PermissionError as error:
        print(f"Error: {error}. If the EFI partition is restricted to root, rerun the installer with sudo.",
              file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
