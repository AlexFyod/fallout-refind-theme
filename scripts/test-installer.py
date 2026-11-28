#!/usr/bin/env python3
"""Exercise install.sh against mock EFI installations inside this repository."""

import fcntl
import hashlib
import os
import re
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = (b'# A mock configuration\n'
            b'timeout = 23\n'
            b'scanfor internal,manual\n'
            b'resolution 1600 900\n'
            b'include "existing settings.conf"\n'
            b'menuentry "My Linux" {\n'
            b'    loader /EFI/linux/my-loader.efi\n'
            b'    options "root=UUID=abcd quiet"\n'
            b'}\n')
OTHER_INCLUDE = b'hideui label\n'
INCLUDE_RE = rb'^include (fallout-refind-theme-[0-9a-f]{24}\.conf)$'


def mock_efi():
    header = bytearray(256)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 64)
    header[64:68] = b"PE\0\0"
    struct.pack_into("<H", header, 68, 0x8664)
    struct.pack_into("<H", header, 84, 0xF0)
    struct.pack_into("<H", header, 88, 0x20B)
    struct.pack_into("<H", header, 156, 10)
    return bytes(header)


def snapshot(directory):
    state = {}
    for path in sorted(directory.rglob("*")):
        digest = hashlib.sha256(path.read_bytes()).digest() if path.is_file() else None
        state[path.relative_to(directory)] = (path.stat().st_mode, digest)
    return state


class InstallerTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix=".installer-test-", dir=ROOT)
        self.addCleanup(sandbox.cleanup)
        self.esp = Path(sandbox.name) / "EFI mock with spaces" / "refind"
        self.esp.mkdir(parents=True)
        self.config = self.esp / "refind.conf"
        self.config.write_bytes(ORIGINAL)
        self.binary = self.esp / "refind_x64.efi"
        self.binary.write_bytes(mock_efi())
        (self.esp / "existing settings.conf").write_bytes(OTHER_INCLUDE)
        self.other_theme = self.esp / "themes" / "another-theme" / "theme.conf"
        self.other_theme.parent.mkdir(parents=True)
        self.other_theme.write_bytes(b"# Existing theme contents\n")

    def run_installer(self, answers="1920x1080\n128-48\nn\ny\n", *options, path=None):
        return subprocess.run(["bash", str(ROOT / "install.sh"), "--path", str(path or self.esp), *options],
                              cwd=ROOT, input=answers, text=True, capture_output=True, timeout=45, check=False)

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_error(self, result, message):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)

    def active_config(self, *, encoding="utf-8"):
        raw = self.config.read_bytes().decode(encoding).replace("\r\n", "\n").encode("utf-8")
        includes = re.findall(INCLUDE_RE, raw, re.M)
        self.assertEqual(len(includes), 1, raw)
        self.assertTrue(raw.rstrip().endswith(b"include " + includes[0]), raw)
        return (self.esp / includes[0].decode()).read_text()

    def assert_theme(self, config, resolution="1920x1080", profile="128-48", mode="keep"):
        lines = dict(line.split(maxsplit=1) for line in config.splitlines() if not line.startswith("#"))
        big, small = profile.split("-")
        self.assertEqual(lines["big_icon_size"], big)
        self.assertEqual(lines["small_icon_size"], small)
        self.assertEqual(lines["banner_scale"], "noscale")
        self.assertTrue(lines["banner"].endswith(f"/background-{resolution}.png"))
        self.assertTrue(lines["icons_dir"].endswith(f"/icons/{profile}"))
        self.assertTrue((self.esp / lines["icons_dir"] / "os_arch.png").is_file())
        for directive in ("banner", "selection_big", "selection_small", "font"):
            image = self.esp / lines[directive]
            self.assertEqual(image.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        if mode == "request":
            self.assertEqual(lines["resolution"], resolution.replace("x", " "))
        else:
            self.assertNotIn("resolution", lines)

    def backups(self):
        return list(self.esp.glob("refind.conf.fallout-*.bak"))

    def test_fresh_install(self):
        result = self.run_installer("9\n1\nn\ny\n")
        self.assert_success(result)
        self.assertIn("Proceed with installation?", result.stderr)
        self.assertIn("Backup:", result.stdout)
        self.assert_theme(self.active_config())
        self.assertTrue(self.config.read_bytes().startswith(ORIGINAL))
        self.assertEqual([path.read_bytes() for path in self.backups()], [ORIGINAL])
        self.assertEqual(self.binary.read_bytes(), mock_efi())
        self.assertEqual(self.other_theme.read_bytes(), b"# Existing theme contents\n")
        self.assertEqual((self.esp / "existing settings.conf").read_bytes(), OTHER_INCLUDE)

    def test_same_settings_are_idempotent(self):
        self.assert_success(self.run_installer())
        before = snapshot(self.esp)
        result = self.run_installer()
        self.assert_success(result)
        self.assertIn("Already installed", result.stdout)
        self.assertEqual(snapshot(self.esp), before)

    def test_switch_wallpaper_and_request_firmware_mode(self):
        self.assert_success(self.run_installer())
        previous = self.config.read_bytes()
        result = self.run_installer("2560x1440\n128-48\ny\ny\n")
        self.assert_success(result)
        self.assert_theme(self.active_config(), resolution="2560x1440", mode="request")
        self.assertIn(previous, [path.read_bytes() for path in self.backups()])
        previous_include, = re.findall(INCLUDE_RE, previous, re.M)
        self.assert_theme((self.esp / previous_include.decode()).read_text())

    def test_switch_profile(self):
        self.assert_success(self.run_installer())
        self.assert_success(self.run_installer("1920x1080\n256-96\nn\ny\n"))
        self.assert_theme(self.active_config(), profile="256-96")

    def test_high_resolution_installs_hidpi_font(self):
        self.assert_success(self.run_installer("5120x2880\n512-192\ny\ny\n"))
        config = self.active_config()
        self.assert_theme(config, resolution="5120x2880", profile="512-192", mode="request")
        font, = re.findall(r"^font (.+)$", config, re.M)
        self.assertTrue(font.endswith("/fonts/fixedsys-hidpi.png"))
        self.assertEqual((self.esp / font).read_bytes(), (ROOT / "fonts/fixedsys-hidpi.png").read_bytes())

    def test_interactive_path_choices(self):
        package = self.esp.parent / "mock theme package"
        (package / "scripts").mkdir(parents=True)
        installer = package / "install.sh"
        installer.write_bytes((ROOT / "install.sh").read_bytes())
        # Record what the prompt passes to validation without accessing the host ESP.
        (package / "scripts/install-support.py").write_text(
            'import sys\n'
            'if sys.argv[1] == "candidates":\n'
            '    print("/efi/EFI/refind")\n'
            'elif sys.argv[1] == "check-path":\n'
            '    sys.exit("Validating " + sys.argv[-1])\n',
            encoding="utf-8",
        )
        for answer, expected in (("", "/boot/efi/EFI/refind"), ("1", "/efi/EFI/refind"),
                                 (str(self.esp), str(self.esp))):
            with self.subTest(answer=answer):
                result = subprocess.run(
                    ["bash", str(installer)], input=answer + "\n", text=True,
                    capture_output=True, timeout=10, check=False,
                )
                self.assert_error(result, f"Validating {expected}\n")
                self.assertIn("[/boot/efi/EFI/refind]", result.stderr)

    def test_invalid_path(self):
        result = self.run_installer("", path=self.esp / "missing")
        self.assert_error(result, "directory does not exist")

    def test_permission_denied_traversing_installation_path(self):
        parent = self.esp.parent
        original_mode = parent.stat().st_mode & 0o777
        try:
            parent.chmod(0o600)
            if os.access(self.esp, os.F_OK):
                self.skipTest("execution user can bypass directory traversal permissions")
            result = self.run_installer("")
            self.assert_error(result, "Permission denied")
            self.assertIn("rerun the installer with sudo", result.stderr)
        finally:
            parent.chmod(original_mode)

    def test_missing_configuration(self):
        self.config.unlink()
        self.assert_error(self.run_installer(""), "refind.conf file is required")
        self.assertEqual(self.backups(), [])

    def test_invalid_efi_binary(self):
        self.binary.write_text("This is not an EFI application.\n")
        self.assert_error(self.run_installer(""), "No rEFInd EFI application")

    def test_read_only_destination(self):
        try:
            self.esp.chmod(0o555)
            self.assert_error(self.run_installer(), "read-only or not writable")
            self.assertEqual(self.config.read_bytes(), ORIGINAL)
        finally:
            self.esp.chmod(0o755)

    def test_dry_run(self):
        state = snapshot(self.esp)
        result = self.run_installer("1920x1080\n128-48\ny\n", "--dry-run")
        self.assert_success(result)
        self.assertIn("Dry run complete", result.stdout)
        self.assertNotIn("Proceed with installation?", result.stderr)
        self.assertEqual(snapshot(self.esp), state)

    def test_confirmation_required(self):
        state = snapshot(self.esp)
        result = self.run_installer("1920x1080\n128-48\nn\nn\n")
        self.assert_success(result)
        self.assertIn("Installation canceled", result.stdout)
        self.assertEqual(snapshot(self.esp), state)

    def test_unsupported_resolution_and_unusable_profile(self):
        result = self.run_installer("2000x1000\n1024x768\n512-192\n128-48\nn\ny\n")
        self.assert_success(result)
        self.assertIn("No matching background", result.stderr)
        self.assertIn("fits this resolution", result.stderr)
        self.assert_theme(self.active_config(), resolution="1024x768")

    def test_replace_duplicate_fallout_includes_preserve_unrelated_text(self):
        old = ORIGINAL + (b'# include fallout-refind-theme.conf\n'
                          b'INCLUDE = fallout-refind-theme.conf # previous theme\n'
                          b'include "themes\\fallout-refind-theme\\theme.conf"\n'
                          b'include themes/another-theme/theme.conf\n')
        self.config.write_bytes(old)
        self.assert_success(self.run_installer())
        self.assert_theme(self.active_config())
        new = self.config.read_bytes()
        self.assertNotIn(b"INCLUDE =", new)
        self.assertNotIn(b'themes\\fallout-refind-theme', new)
        self.assertIn(b"# include fallout-refind-theme.conf\n", new)
        self.assertIn(b"include themes/another-theme/theme.conf\n", new)
        self.assertEqual([file.read_bytes() for file in self.backups()], [old])

    def test_utf16_and_crlf(self):
        original = (ORIGINAL.decode().replace("\n", "\r\n") + "# testo di prova È\r\n").encode("utf-16")
        self.config.write_bytes(original)
        self.assert_success(self.run_installer())
        current = self.config.read_bytes()
        self.assertTrue(current.startswith(original))
        self.assertNotIn("\n", current.decode("utf-16").replace("\r\n", ""))
        self.assert_theme(self.active_config(encoding="utf-16"))

    def test_utf8_bom_and_first_line_theme_include(self):
        previous = '\ufeffinclude fallout-refind-theme.conf\n# boot →\n'.encode("utf-8")
        self.config.write_bytes(previous)
        self.assert_success(self.run_installer())
        self.assertTrue(self.config.read_bytes().startswith('\ufeff# boot →\n'.encode("utf-8")))
        self.assertNotIn(b"include fallout-refind-theme.conf", self.config.read_bytes())
        self.assert_theme(self.active_config(encoding="utf-8-sig"))

    def test_warnings_for_existing_display_settings_in_an_include(self):
        (self.esp / "existing settings.conf").write_bytes(b"hideui = banner, hints\ntextonly ON\n")
        result = self.run_installer("1920x1080\n128-48\nn\n", "--dry-run")
        self.assert_success(result)
        self.assertIn("hide the wallpaper", result.stdout)
        self.assertIn("can prevent graphics", result.stdout)
        self.assertIn("will remain active: 1600 900", result.stdout)

    def test_partial_install_keeps_previous_configuration(self):
        self.assert_success(self.run_installer())
        previous = self.config.read_bytes()
        kill_before_switch = """\
import os, runpy, signal, sys
from pathlib import Path
namespace = runpy.run_path(sys.argv[1])
original_replace = os.replace
def replace(source, target):
    if Path(target).name == 'refind.conf':
        os.kill(os.getpid(), signal.SIGKILL)
    original_replace(source, target)
os.replace = replace
sys.exit(namespace['main'](sys.argv[2:]))
"""
        result = subprocess.run([sys.executable, "-B", "-c", kill_before_switch,
                                 str(ROOT / "scripts/install-support.py"), "apply", str(self.esp),
                                 "2560x1440", "256-96", "request"], cwd=ROOT, timeout=45, check=False)
        self.assertEqual(result.returncode, -signal.SIGKILL)
        self.assertEqual(self.config.read_bytes(), previous)
        self.assertIn(previous, [path.read_bytes() for path in self.backups()])
        self.assert_theme(self.active_config())
        self.assert_success(self.run_installer("2560x1440\n256-96\ny\ny\n"))
        self.assert_theme(self.active_config(), resolution="2560x1440", profile="256-96", mode="request")

    def test_concurrent_install_refused(self):
        lock = os.open(self.esp, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assert_error(self.run_installer(), "Another installer is running")
            self.assertEqual(self.config.read_bytes(), ORIGINAL)
            self.assertEqual(self.backups(), [])
        finally:
            os.close(lock)


if __name__ == "__main__":
    unittest.main(verbosity=2)
