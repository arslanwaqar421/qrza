"""Re-encoding a checked image before it is served (SAD 7.3).

``clean_image`` decodes the stored bytes and writes them again from the pixels
alone, in the declared format: EXIF (GPS included), XMP, ICC profiles, text
chunks and any trailing data are left behind, and the EXIF orientation is
applied first so the picture still shows the right way up. Only the first frame
of an animated image is kept. It also makes a thumbnail that fits in
``THUMBNAIL_PIXELS`` square and returns the SHA-256 of the clean bytes, which
are what is served. Anything that does not decode as the declared format, or
is larger than ``MAX_PIXELS``, is refused (None) and the file is quarantined.
"""

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

THUMBNAIL_PIXELS = 512
# Decoding needs about 4 bytes a pixel; this bounds one check to ~160 MB.
MAX_PIXELS = 40_000_000
JPEG_QUALITY = 90
WEBP_QUALITY = 90

# Declared type -> Pillow's format name.
_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}


@dataclass(frozen=True, slots=True)
class CleanImage:
    data: bytes
    thumbnail: bytes
    sha256: bytes


def thumbnail_key(object_key: str) -> str:
    """Where a file's thumbnail is stored, beside nothing a client writes."""
    return f"thumbs/{object_key}"


def _encode(image: Image.Image, fmt: str) -> bytes:
    out = io.BytesIO()
    if fmt == "JPEG":
        image.save(out, format=fmt, quality=JPEG_QUALITY)
    elif fmt == "WEBP":
        image.save(out, format=fmt, quality=WEBP_QUALITY)
    else:
        image.save(out, format=fmt, optimize=True)
    return out.getvalue()


def _pixels_only(image: Image.Image, fmt: str) -> Image.Image:
    """The picture upright, in a mode the format writes, with no metadata."""
    upright = ImageOps.exif_transpose(image)
    if fmt == "JPEG" and upright.mode not in ("RGB", "L", "CMYK"):
        upright = upright.convert("RGB")
    elif upright.mode == "P" or "transparency" in upright.info:
        # Transparency of palette images lives in ``info``, which is dropped.
        upright = upright.convert("RGBA")
    clean = upright.copy()
    clean.info = {}
    return clean


def clean_image(data: bytes, content_type: str) -> CleanImage | None:
    fmt = _FORMATS.get(content_type)
    if fmt is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=[fmt]) as opened:
                width, height = opened.size
                if opened.format != fmt or width * height > MAX_PIXELS:
                    return None
                opened.seek(0)
                opened.load()
                clean = _pixels_only(opened, fmt)
        cleaned = _encode(clean, fmt)
        clean.thumbnail((THUMBNAIL_PIXELS, THUMBNAIL_PIXELS))
        thumbnail = _encode(clean, fmt)
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        return None
    return CleanImage(cleaned, thumbnail, hashlib.sha256(cleaned).digest())
