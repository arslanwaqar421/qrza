"""Re-encoding a checked image before it is served (SAD 7.3).

``clean_image`` decodes the stored bytes and writes them again from the pixels
alone, in the declared format: EXIF (GPS included), XMP, ICC profiles, text
chunks and any trailing data are left behind, and the EXIF orientation is
applied first so the picture still shows the right way up. Only the first frame
of an animated image is kept. It also makes a thumbnail that fits in
``THUMBNAIL_PIXELS`` square and returns the SHA-256 of the clean bytes, which
are what is served. Anything that does not decode as the declared format, or
is larger than ``MAX_PIXELS``, is refused (None) and the file is quarantined,
as is one whose clean copy will not fit in ``max_bytes`` (lossy formats are
tried at lower qualities first). The thumbnail is not counted: it is at most
``THUMBNAIL_PIXELS`` square.
"""

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

THUMBNAIL_PIXELS = 512
# Pillow holds 4 bytes a pixel, and at most two full bitmaps live at once (the
# decoded image and its transposed or converted copy): ~200 MB at this limit.
MAX_PIXELS = 25_000_000
# A progressive JPEG has about ten scans; each costs a pass over the whole image,
# so a file with many more (a known way to make decoding slow) is refused unread.
MAX_JPEG_SCANS = 100
_JPEG_SOS = b"\xff\xda"

# Lossy formats are tried at these qualities, best first, until the clean copy
# fits in what the upload declared (what the quota counted for it).
QUALITIES = (90, 80, 70)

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


def _encode(image: Image.Image, fmt: str, quality: int = QUALITIES[0]) -> bytes:
    out = io.BytesIO()
    if fmt == "PNG":
        image.save(out, format=fmt, optimize=True)
    else:
        image.save(out, format=fmt, quality=quality)
    return out.getvalue()


def _fitting(image: Image.Image, fmt: str, max_bytes: int) -> bytes | None:
    for quality in QUALITIES if fmt != "PNG" else QUALITIES[:1]:
        data = _encode(image, fmt, quality)
        if len(data) <= max_bytes:
            return data
    return None


def _decode(data: bytes, fmt: str) -> Image.Image | None:
    """The picture upright, in a mode the format writes, with no metadata; None
    unless it is a ``fmt`` image of at most ``MAX_PIXELS``."""
    image: Image.Image = Image.open(io.BytesIO(data), formats=[fmt])
    width, height = image.size
    if image.format != fmt or width * height > MAX_PIXELS:
        image.close()
        return None
    image.seek(0)
    image.load()
    ImageOps.exif_transpose(image, in_place=True)
    if fmt == "JPEG" and image.mode not in ("RGB", "L", "CMYK"):
        mode: str | None = "RGB"
    elif image.mode == "P" or "transparency" in image.info:
        # Transparency of palette images lives in ``info``, which is dropped.
        mode = "RGBA"
    else:
        mode = None
    if mode is not None:
        converted = image.convert(mode)
        image.close()  # free the source bitmap before encoding
        image = converted
    image.info = {}
    return image


def clean_image(data: bytes, content_type: str, max_bytes: int) -> CleanImage | None:
    fmt = _FORMATS.get(content_type)
    if fmt is None or (fmt == "JPEG" and data.count(_JPEG_SOS) > MAX_JPEG_SCANS):
        return None
    # Fails closed: a file Pillow cannot handle, for any reason (a truncated
    # stream, malformed EXIF, a decompression bomb), is refused, never served.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = _decode(data, fmt)
            if image is None:
                return None
            with image:
                cleaned = _fitting(image, fmt, max_bytes)
                if cleaned is None:
                    return None
                image.thumbnail((THUMBNAIL_PIXELS, THUMBNAIL_PIXELS))
                thumbnail = _encode(image, fmt)
    except Exception:
        return None
    return CleanImage(cleaned, thumbnail, hashlib.sha256(cleaned).digest())
