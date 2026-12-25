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

``clean_picture`` does the same for a profile picture, logo or group image, which is
only ever shown small: one WEBP that fits in ``PICTURE_PIXELS`` square, cut to its
centre square unless it is a logo (a wide wordmark must stay whole). It is never
enlarged, and the original is not kept.
"""

import hashlib
import io
import warnings
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image, ImageOps

THUMBNAIL_PIXELS = 512
PICTURE_PIXELS = 384  # 128 points on a 3x screen
PICTURE_QUALITY = 85
# Pillow holds 4 bytes a pixel, and at most two full bitmaps live at once (the
# decoded image and its transposed or converted copy): ~200 MB at this limit.
MAX_PIXELS = 25_000_000
# A progressive JPEG has about ten scans; each costs a pass over the whole image,
# so a file with many more (a known way to make decoding slow) is refused unread.
MAX_JPEG_SCANS = 100
_JPEG_SOS = b"\xff\xda"

# Lossy formats are tried at these qualities, best first, until the clean copy
# fits in ``max_bytes``.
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


def _encode(
    image: Image.Image, fmt: str, quality: int = QUALITIES[0], transparency: object = None
) -> bytes:
    out = io.BytesIO()
    if fmt == "PNG":
        # Transparency is pixel data (which colour, or which palette entries, are
        # see-through), not metadata, so it is written back.
        extra = {} if transparency is None else {"transparency": transparency}
        image.save(out, format=fmt, optimize=True, **extra)
    else:
        image.save(out, format=fmt, quality=quality)
    return out.getvalue()


def _fitting(image: Image.Image, fmt: str, max_bytes: int, transparency: object) -> bytes | None:
    for quality in QUALITIES if fmt != "PNG" else QUALITIES[:1]:
        data = _encode(image, fmt, quality, transparency)
        if len(data) <= max_bytes:
            return data
    return None


def _decode(data: bytes, fmt: str) -> tuple[Image.Image, object] | None:
    """The picture upright, in a mode the format writes, with no metadata, and
    its PNG transparency (None when it has none); None unless it is a ``fmt``
    image of at most ``MAX_PIXELS``. A PNG keeps its mode (a palette image stays
    one, so its clean copy is not several times larger)."""
    image: Image.Image = Image.open(io.BytesIO(data), formats=[fmt])
    width, height = image.size
    if image.format != fmt or width * height > MAX_PIXELS:
        image.close()
        return None
    image.seek(0)
    image.load()
    ImageOps.exif_transpose(image, in_place=True)
    transparency = image.info.get("transparency") if fmt == "PNG" else None
    if fmt == "JPEG" and image.mode not in ("RGB", "L", "CMYK"):
        mode: str | None = "RGB"
    elif fmt == "WEBP" and (image.mode == "P" or "transparency" in image.info):
        # Transparency of palette images lives in ``info``, which is dropped.
        mode = "RGBA"
    else:
        mode = None
    if mode is not None:
        converted = image.convert(mode)
        image.close()  # free the source bitmap before encoding
        image = converted
    image.info = {}
    return image, transparency


def _clean[T](
    data: bytes, content_type: str, encode: Callable[[Image.Image, str, object], T | None]
) -> T | None:
    """What ``encode`` makes of the decoded image, its format and its transparency;
    None when the bytes are not a safe image of their declared type."""
    fmt = _FORMATS.get(content_type)
    if fmt is None or (fmt == "JPEG" and data.count(_JPEG_SOS) > MAX_JPEG_SCANS):
        return None
    # Fails closed: a file Pillow cannot handle, for any reason (a truncated
    # stream, malformed EXIF, a decompression bomb), is refused, never served.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            decoded = _decode(data, fmt)
            if decoded is None:
                return None
            image, transparency = decoded
            with image:
                return encode(image, fmt, transparency)
    except Exception:
        return None


def clean_image(data: bytes, content_type: str, max_bytes: int) -> CleanImage | None:
    def encode(image: Image.Image, fmt: str, transparency: object) -> CleanImage | None:
        cleaned = _fitting(image, fmt, max_bytes, transparency)
        if cleaned is None:
            return None
        image.thumbnail((THUMBNAIL_PIXELS, THUMBNAIL_PIXELS))
        thumbnail = _encode(image, fmt, transparency=transparency)
        return CleanImage(cleaned, thumbnail, hashlib.sha256(cleaned).digest())

    return _clean(data, content_type, encode)


def clean_picture(data: bytes, content_type: str, *, crop: bool) -> bytes | None:
    def encode(image: Image.Image, _fmt: str, transparency: object) -> bytes:
        if transparency is not None:
            image.info["transparency"] = transparency
        see_through = "A" in image.getbands() or transparency is not None
        with image.convert("RGBA" if see_through else "RGB") as picture:
            picture.info = {}
            if crop:
                side = min(PICTURE_PIXELS, *picture.size)
                shown = ImageOps.fit(picture, (side, side), Image.Resampling.LANCZOS)
            else:
                shown = picture.copy()
                shown.thumbnail((PICTURE_PIXELS, PICTURE_PIXELS), Image.Resampling.LANCZOS)
            with shown:
                return _encode(shown, "WEBP", PICTURE_QUALITY)

    return _clean(data, content_type, encode)
