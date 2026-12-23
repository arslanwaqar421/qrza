"""Real test images that carry metadata the file check must strip."""

import io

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
