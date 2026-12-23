"""Re-encoding checked images: metadata goes, the picture stays."""

import hashlib
import io

import pytest
from PIL import Image

from qrza.modules.attachments.domain.images import MAX_PIXELS, clean_image, thumbnail_key

from ..images import FORMATS, SECRET, image_bytes, opened


@pytest.mark.parametrize("content_type", sorted(FORMATS))
def test_exif_and_gps_are_stripped_and_a_thumbnail_is_made(content_type: str) -> None:
    original = image_bytes(content_type)
    assert SECRET.encode() in original
    clean = clean_image(original, content_type)
    assert clean is not None
    assert SECRET.encode() not in clean.data and SECRET.encode() not in clean.thumbnail
    picture = opened(clean.data)
    assert picture.format == FORMATS[content_type]
    assert picture.size == (800, 600)
    assert dict(picture.getexif()) == {}
    assert "exif" not in picture.info and "xmp" not in picture.info
    thumb = opened(clean.thumbnail)
    assert thumb.format == FORMATS[content_type]
    assert thumb.size == (512, 384)
    assert dict(thumb.getexif()) == {}
    assert clean.sha256 == hashlib.sha256(clean.data).digest()


def test_the_orientation_is_applied_before_it_is_dropped() -> None:
    clean = clean_image(image_bytes("image/jpeg", orientation=6), "image/jpeg")
    assert clean is not None
    assert opened(clean.data).size == (600, 800)


def test_palette_transparency_is_kept() -> None:
    picture = Image.new("P", (10, 10), 0)
    out = io.BytesIO()
    picture.save(out, format="PNG", transparency=0)
    clean = clean_image(out.getvalue(), "image/png")
    assert clean is not None
    assert opened(clean.data).getpixel((0, 0))[3] == 0  # type: ignore[index]


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        pytest.param(image_bytes("image/png"), "image/jpeg", id="another-format"),
        pytest.param(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100, "image/png", id="corrupt"),
        pytest.param(b"", "image/png", id="empty"),
        pytest.param(image_bytes("image/png"), "image/gif", id="type-not-allowed"),
    ],
)
def test_what_does_not_decode_as_declared_is_refused(data: bytes, content_type: str) -> None:
    assert clean_image(data, content_type) is None


def test_an_image_with_too_many_pixels_is_refused() -> None:
    side = int(MAX_PIXELS**0.5) + 10
    out = io.BytesIO()
    Image.new("L", (side, side)).save(out, format="PNG")
    assert clean_image(out.getvalue(), "image/png") is None


def test_thumbnails_live_under_their_own_prefix() -> None:
    assert thumbnail_key("ws/a/b") == "thumbs/ws/a/b"
