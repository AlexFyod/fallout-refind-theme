# Fallout rEFInd Theme

A Fallout-inspired theme for the rEFInd boot manager. Green CRT scanlines, Fixedsys lettering, and phosphor-green icons give the boot menu the look of a RobCo terminal.

The background and font are adapted from shvchk’s Fallout GRUB theme. [Original theme](https://github.com/shvchk/fallout-grub-theme)

![Preview of the Fallout rEFInd theme at 1920×1080](previews/preview-1920x1080.png)

## Install

You’ll need an existing rEFInd installation, Bash 4 or later, and Python 3.9 or later. Clone this repository or use **Code → Download ZIP** on GitHub, then open a terminal in the theme directory. The installer uses the bundled assets.

```sh
bash install.sh --dry-run
bash install.sh
```

1. **Find rEFInd.** Press Enter for `/boot/efi/EFI/refind`, choose a detected directory by number, or enter the directory containing `refind.conf` and the rEFInd EFI executable.
2. **Pick a display mode.** Choose the resolution rEFInd can use at boot. Your firmware may offer a different set of modes from your desktop. Choose whether the theme should explicitly request this mode.
3. **Pick an icon size.** A profile such as `256-96` uses 256-pixel OS icons and 96-pixel utility icons. The installer shows how many OS icons fit across the screen.
4. **Review and confirm.** The installer saves a backup of `refind.conf` and adds a theme include.

If your EFI System Partition is accessible only to root, use `sudo` for the dry run and the installation. For example, with rEFInd mounted under `/efi`:

```sh
sudo bash install.sh --dry-run --path /efi/EFI/refind
sudo bash install.sh --path /efi/EFI/refind
```

### Update or remove the theme

Rerun the installer to update the theme or change its resolution and icon profile. To disable the theme, remove its `include` line from `refind.conf`. To restore the full previous configuration, use the `refind.conf.fallout-<timestamp>.bak` path printed by the installer. Keep older theme files if a backup still refers to them.

### Manual installation

Back up `refind.conf`. For the default 1920×1080 layout, create `themes/fallout-refind-theme/` inside your rEFInd directory and copy these assets into it, keeping their relative paths:

- `backgrounds/background-1920x1080.png`
- `icons/128-48/`
- `selections/128-48/`
- `fonts/fixedsys.png`

Copy the bundled `theme.conf` next to `refind.conf` as `fallout-refind-theme.conf`. Add the following line at the end of `refind.conf`, replacing any earlier Fallout include.

```conf
include fallout-refind-theme.conf
```

For other sizes, copy the matching assets and update the paths and icon sizes in the theme configuration. You can use `fonts/fixedsys-hidpi.png` at 2160p or higher. [Example theme configuration](theme.conf)

## Display modes and icons

| Aspect ratio | Wallpaper sizes |
| --- | --- |
| 4:3 and 5:4 | 1024×768, 1280×1024 |
| 16:9 and near 16:9 | 1280×720, 1366×768, 1600×900, 1920×1080, 2560×1440, 3840×2160, 5120×2880 |
| 16:10 | 1280×800, 1440×900, 1680×1050, 1920×1200, 2560×1600, 2880×1800 |
| Ultrawide | 2560×1080, 3440×1440, 3840×1600, 5120×1440, 5120×2160 |

The four icon profiles are `128-48`, `256-96`, `384-144`, and `512-192`. Each has 123 icons rendered from vectors at the profile’s native sizes. The wallpapers use exact pixel dimensions, so a boot mode that differs from the selected size can leave borders or crop the background. [Boot previews](previews/) · [128 px icon sheet](previews/icon-contact-sheet.png) · [512 px icon sheet](previews/icon-contact-sheet-512-192.png)

### Fix a generic or stale OS icon

rEFInd looks beside an auto-detected loader for an icon with the same basename. For example, copying the theme’s `os_arch.png` as `EFI/Linux/arch-linux-zen.png` gives `EFI/Linux/arch-linux-zen.efi` its own Arch icon. That copy takes priority over icon lookup in the theme. After updating the theme, refresh any loader-side copies from the active `icons_dir`.

For a manual boot entry, point its `icon` directive at the desired image using a path relative to the root of the EFI partition. The active theme include in `refind.conf` identifies the current `icons_dir`. [rEFInd icon lookup](https://www.rodsbooks.com/refind/configfile.html#icons)

## Build and verify

To regenerate the assets, install Python 3.9+, FFmpeg, `rsvg-convert` from librsvg, and libpng 1.6. Run the following from the repository root.

```sh
python3 scripts/generate-backgrounds.py
python3 scripts/generate-fonts.py
python3 scripts/generate-icons.py
python3 scripts/generate-previews.py
python3 scripts/validate-assets.py --with-previews
python3 scripts/test-installer.py
```

The installer tests use mock EFI directories. [Conversion notes](CONVERSION_NOTES.md)

## Credits and AI disclosure

- The icon inventory and some vector artwork come from rEFInd Regular by Munlik and contributors. [rEFInd Regular](https://github.com/bobafetthotmail/refind-theme-regular)
- The font is Fixedsys Excelsior by Darien Valentine. [Fixedsys Excelsior author’s note](https://github.com/kika/fixedsys/issues/21)
- I used OpenAI Codex with **GPT-6.2 Sol** to help write the installer, asset-generation scripts, and documentation.

## License and artwork

This is an independent fan project. MIT covers the project’s original code and documentation, and the license file also preserves the upstream GRUB theme’s MIT notice. The Fallout artwork and branding, fonts, and third-party logos have separate rights and terms. The attribution files document the sources and terms known for individual assets. [MIT license](LICENSE) · [Artwork attribution](ATTRIBUTION.md) · [Per-icon provenance](masters/icons/provenance.json)
