# Fallout GRUB to rEFInd

The read-only source checkouts were [Andrei Shevchuk’s Fallout GRUB theme](https://github.com/shvchk/fallout-grub-theme) and the [bobafetthotmail fork of Munlik’s rEFInd Regular](https://github.com/bobafetthotmail/refind-theme-regular). [inventory.json](inventory.json) records their revisions, every tracked GRUB project file, the 20 target screen modes, and the filename inventory of each reference icon profile.

## GRUB source

- The 1920×1080 RGB background already contains the rounded CRT bezel, horizontal phosphor scanlines, RobCo header, and Vault Boy. The README illustrates the theme with an external GIF. The local checkout contains the original background but has no screenshot, and the remote GIF was unavailable during the conversion.
- The GRUB menu begins at 15% from the left and 20% from the top, with a 70% × 60% menu rectangle. Its entries use Fixedsys Regular 32 and 32-pixel OS icons. Rows are 48 pixels tall, with 8 pixels between rows and 12 pixels between the icon and text.
- The native item color is `#67d97a`. The active GRUB row composites a one-pixel `#67d97a` swatch at alpha 63 and switches the label to white. The normal row swatch has zero alpha. The terminal background is black.
- The GRUB installer downloads the theme, offers 17 translations for the countdown and navigation hints, handles distro-specific GRUB paths and Fedora-style BLS icons, and regenerates GRUB configuration. The conversion has its own installer for an existing rEFInd installation.

## Regular reference

All four reference profiles have the same 124 PNG filenames. Per profile this comprises 95 OS and loader icons, nine tools, eight firmware and menu actions, two navigation arrows, four volume badges, four selection tiles, and two solid-color banner swatches. The light and dark screenshots show a horizontal OS row with smaller tools and a centered selection label. Regular builds profile sizes from SVGs and enables the chosen variant by including a theme configuration. Its installer also clones the repository, deletes legacy theme directories, and can comment out unrelated includes.

The conversion retains the four profile names and their native dimensions, provides all 118 reference icon filenames and four selection filenames per profile, and supplies full-screen native CRT backgrounds in place of the reference’s two swatches. The GRUB inventory contributes support for KaOS, Korora, Linux From Scratch, and siduction. DragonFly BSD rounds out the requested BSD coverage. The extra files bring the per-profile count to 123 plus selections.

## Visual translation

| GRUB source | rEFInd conversion |
| --- | --- |
| Resolution-dependent CRT canvas | Separate opaque RGB PNG for each mode, drawn pixel-for-pixel with `banner_scale noscale`. |
| Baked-in bezel, scanlines, heading, and mascot | The header and mascot are extracted from the original artwork, resampled proportionally, and laid over a new bezel, phosphor field, and scanlines. The central menu area stays dim and the lower-right mascot scales within the available screen proportions. |
| Vertical list, with exact position and per-row text | rEFInd’s centered horizontal OS row, second tool row, native scrolling, and current-selection label. rEFInd controls the row geometry and which entries and labels appear. |
| Translucent green rectangular selection | A tile behind the active icon uses the source-green wash with phosphor corners. Large tiles are 9/8 of the OS size and small tiles 4/3 of the utility size. The bundled dark variants offer a lower-intensity alternative for manual use. |
| Fixedsys Excelsior type | The original bitmap glyphs and baseline metrics are preserved for ASCII 32–126, plus the fallback character. The PNG is a single horizontal strip of 96 cells, each 16×34 pixels. Modes at 2160p and higher use a 2× atlas with 32×68 cells. Dark source glyphs allow rEFInd to invert them to white against the CRT. |
| Green and white state-dependent text, translated countdown and hints | rEFInd handles text contrast and draws its own labels, countdown, and navigation hints. rEFInd’s bitmap text renderer uses one fallback glyph for non-ASCII characters. |
| GRUB terminal and nine-slice pixmaps | rEFInd draws its own menu, submenu, and editor treatments. The installed configuration supplies rEFInd’s bitmap selection assets. |

For higher resolutions the frame and scanlines are freshly rendered at native size. The header and mascot preserve their source geometry and retain the detail of the 1920×1080 original. On ultrawide displays the phosphor field gains width while the artwork stays within its edge and height bounds.

The revised pack uses 97 adapted Regular SVG masters and 26 hand-drawn vector marks. The generator measures the artwork’s visible bounds and tonal range, then renders the SVG geometries directly at each profile size. A green phosphor palette preserves interior contrast, and the OS icons share subtle registration marks. The audit lists each platform’s identifying mark, including historical variants and generic loader symbols. [Per-icon logo audit](masters/icons/provenance.json) · [Icon sources and licensing](masters/icons/ATTRIBUTION.md)

## Native directives and firmware

- `banner`, `icons_dir`, `selection_big`, `selection_small`, and `font` use paths relative to the rEFInd binary directory. `big_icon_size` and `small_icon_size` specify square icon sizes in pixels. Drive badges are one-quarter of the big icon size.
- `banner_scale noscale` draws native pixels. A mismatch between the selected image and the active firmware mode produces cropping or an uncovered border.
- `hideui` can suppress items such as the banner, labels, badges, arrows, and hints. The theme leaves these visibility choices to the existing configuration.
- `resolution WIDTH HEIGHT` requests a firmware display mode. Available modes depend on the firmware’s GOP and often differ from those offered after the OS graphics driver loads. The installer makes the override opt-in.
- `include` is evaluated in place, with one supported inclusion level. The installer puts a dedicated theme configuration beside the existing `refind.conf` and appends its include there. This allows graphical settings in that include to take precedence while preserving the original directives.

[Official rEFInd theming guide](https://www.rodsbooks.com/refind/themes.html) · [Official configuration reference](https://www.rodsbooks.com/refind/configfile.html) · [rEFInd menu implementation mirror](https://github.com/RefindPlusRepo/rEFInd/blob/master/refind/menu.c) · [rEFInd text rendering implementation mirror](https://github.com/RefindPlusRepo/rEFInd/blob/master/libeg/text.c)

The mockups use the native icon and tile dimensions, centered OS row, utility row, and Fixedsys glyphs. Each includes a preview label. The actual rows, labels, badges, and available modes depend on the machine and its configuration.
