"""Real test images that carry metadata the file check must strip."""

import io
import random

from PIL import Image

# EXIF tags: camera make, orientation, and the GPS block.
MAKE, ORIENTATION, GPS_INFO = 0x010F, 0x0112, 0x8825
SECRET = "SecretCam-42"  # noqa: S105 - a camera name, not a password
FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}


def image_bytes(
    content_type: str, size: tuple[int, int] = (800, 600), orientation: int = 1
) -> bytes:
    """An image of ``content_type`` whose EXIF names a camera, an orientation and
    a GPS position."""
    picture = Image.new("RGB", size, (200, 30, 30))
    exif = Image.Exif()
    exif[MAKE] = SECRET
    exif[ORIENTATION] = orientation
    exif.get_ifd(GPS_INFO).update({1: "N", 2: (31.0, 30.0, 0.0), 3: "E", 4: (74.0, 20.0, 0.0)})
    out = io.BytesIO()
    picture.save(out, format=FORMATS[content_type], exif=exif.tobytes())
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    picture = Image.open(io.BytesIO(data))
    picture.load()
    return picture


def _noise(size: tuple[int, int]) -> Image.Image:
    """A picture of fixed pseudo-random pixels (they compress poorly, as photos do)."""
    width, height = size
    return Image.frombytes("RGB", size, random.Random(7).randbytes(width * height * 3))  # noqa: S311 - test pixels


def palette_png(size: tuple[int, int] = (300, 200)) -> bytes:
    """A 256-colour palette PNG with one see-through palette entry."""
    picture = _noise(size).quantize(256)
    out = io.BytesIO()
    picture.save(out, format="PNG", transparency=0)
    return out.getvalue()


def low_quality_jpeg(size: tuple[int, int] = (300, 200), quality: int = 50) -> bytes:
    """A JPEG saved at a low quality, which re-encoding at a higher one makes larger."""
    out = io.BytesIO()
    _noise(size).save(out, format="JPEG", quality=quality)
    return out.getvalue()
