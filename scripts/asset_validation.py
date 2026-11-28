"""PNG metadata and decoding helpers for development checks and previews."""

from pathlib import Path
import struct
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_dimensions(path):
    with path.open("rb") as file:
        header = file.read(33)
    if (
        len(header) != 33
        or header[:8] != PNG_SIGNATURE
        or header[8:16] != b"\x00\x00\x00\rIHDR"
    ):
        raise ValueError("invalid PNG header")
    width, height, depth, color_type, _, _, interlace = struct.unpack(
        ">IIBBBBB", header[16:29]
    )
    if not width or not height or depth != 8 or color_type not in (2, 3, 6) or interlace:
        raise ValueError("expected a non-interlaced 8-bit RGB, indexed, or RGBA PNG")
    return width, height


def decode_png(path, size, pixel_format="rgba"):
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-threads", "1",
            "-i", str(path), "-frames:v", "1", "-threads", "1", "-f",
            "rawvideo", "-pix_fmt", pixel_format, "pipe:1",
        ],
        check=False,
        capture_output=True,
    )
    channel_count = 4 if pixel_format == "rgba" else 3
    if result.returncode or len(result.stdout) != size[0] * size[1] * channel_count:
        reason = result.stderr.decode(errors="replace").strip()
        raise ValueError(f"PNG decode failed{': ' + reason if reason else ''}")
    return result.stdout
