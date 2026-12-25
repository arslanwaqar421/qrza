"""Re-encoding checked images: metadata goes, the picture stays."""

import hashlib
import io
import struct

import pytest
from PIL import Image, ImageOps

from qrza.modules.attachments.domain.files import MAX_FILE_BYTES as MAX
from qrza.modules.attachments.domain.images import (
    MAX_JPEG_SCANS,
    MAX_PIXELS,
    PICTURE_PIXELS,
    clean_image,
    clean_picture,
    thumbnail_key,
)

from ..images import FORMATS, SECRET, image_bytes, low_quality_jpeg, opened, palette_png


@pytest.mark.parametrize("content_type", sorted(FORMATS))
def test_exif_and_gps_are_stripped_and_a_thumbnail_is_made(content_type: str) -> None:
    original = image_bytes(content_type)
    assert SECRET.encode() in original
    clean = clean_image(original, content_type, MAX)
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
    clean = clean_image(image_bytes("image/jpeg", orientation=6), "image/jpeg", MAX)
    assert clean is not None
    assert opened(clean.data).size == (600, 800)


def test_palette_transparency_is_kept() -> None:
    picture = Image.new("P", (10, 10), 0)
    out = io.BytesIO()
    picture.save(out, format="PNG", transparency=0)
    clean = clean_image(out.getvalue(), "image/png", MAX)
    assert clean is not None
    assert opened(clean.data).convert("RGBA").getpixel((0, 0)) == (0, 0, 0, 0)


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
    assert clean_image(data, content_type, MAX) is None


def test_an_image_with_too_many_pixels_is_refused() -> None:
    side = int(MAX_PIXELS**0.5) + 10
    out = io.BytesIO()
    Image.new("L", (side, side)).save(out, format="PNG")
    assert clean_image(out.getvalue(), "image/png", MAX) is None


def test_thumbnails_live_under_their_own_prefix() -> None:
    assert thumbnail_key("ws/a/b") == "thumbs/ws/a/b"


@pytest.mark.parametrize("exif", [b"Exif\0\0II*\0", b"Exif\0\0MM\0*\0\0\0\x08\xff\xff"])
def test_malformed_exif_never_escapes_as_an_error(exif: bytes) -> None:
    """EXIF Pillow cannot make sense of either is dropped or refuses the file;
    it never raises out of the check (which would skip the quarantine)."""
    out = io.BytesIO()
    Image.new("RGB", (20, 20)).save(out, format="JPEG", exif=exif)
    clean = clean_image(out.getvalue(), "image/jpeg", MAX)
    assert clean is None or dict(opened(clean.data).getexif()) == {}
    assert clean_image(out.getvalue()[:-40], "image/jpeg", MAX) is None  # truncated


def test_any_error_inside_pillow_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> None:
        raise struct.error("unpack requires a buffer of 2 bytes")

    monkeypatch.setattr(ImageOps, "exif_transpose", broken)
    assert clean_image(image_bytes("image/jpeg"), "image/jpeg", MAX) is None


def test_a_clean_copy_that_will_not_fit_is_made_smaller_or_refused() -> None:
    original = image_bytes("image/jpeg")
    best = clean_image(original, "image/jpeg", MAX)
    assert best is not None
    smaller = clean_image(original, "image/jpeg", len(best.data) - 1)
    assert smaller is not None and len(smaller.data) < len(best.data)
    assert clean_image(original, "image/jpeg", 100) is None
    png = image_bytes("image/png")
    assert clean_image(png, "image/png", 100) is None  # lossless: no smaller try


def test_a_jpeg_with_too_many_scans_is_refused_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_: object, **__: object) -> None:
        raise AssertionError("decoded")

    monkeypatch.setattr(Image, "open", never)
    data = image_bytes("image/jpeg")
    assert clean_image(data + b"\xff\xda" * (MAX_JPEG_SCANS + 1), "image/jpeg", MAX) is None


def test_a_palette_png_stays_a_palette_and_keeps_its_transparency() -> None:
    original = palette_png()
    clean = clean_image(original, "image/png", MAX)
    assert clean is not None
    picture = opened(clean.data)
    assert (picture.mode, picture.info.get("transparency")) == ("P", 0)
    assert len(clean.data) <= len(original)
    assert opened(clean.thumbnail).info.get("transparency") == 0


def test_a_low_quality_jpeg_may_grow_up_to_the_limit_it_is_given() -> None:
    original = low_quality_jpeg()
    clean = clean_image(original, "image/jpeg", MAX)
    assert clean is not None and len(clean.data) > len(original)


def picture(size: tuple[int, int], mode: str = "RGB", **options: object) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size).save(out, format="PNG", **options)
    return out.getvalue()


@pytest.mark.parametrize("content_type", sorted(FORMATS))
def test_a_picture_becomes_one_small_square_without_metadata(content_type: str) -> None:
    cleaned = clean_picture(image_bytes(content_type), content_type, crop=True)
    assert cleaned is not None
    assert SECRET.encode() not in cleaned
    shown = opened(cleaned)
    assert shown.format == "WEBP"
    assert shown.size == (PICTURE_PIXELS, PICTURE_PIXELS)
    assert "exif" not in shown.info


def test_a_picture_is_cut_around_its_centre_the_right_way_up() -> None:
    wide = Image.new("RGB", (900, 300), "red")
    wide.paste("blue", (300, 0, 600, 300))
    out = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # turned a quarter: the picture is really 300 wide, 900 high
    wide.save(out, format="PNG", exif=exif)
    cut = clean_picture(out.getvalue(), "image/png", crop=True)
    whole = clean_picture(out.getvalue(), "image/png", crop=False)
    assert cut is not None and whole is not None
    assert opened(cut).size == (300, 300)
    red, _, blue = opened(cut).convert("RGB").getpixel((5, 150))
    assert blue > 200 and red < 50
    assert opened(whole).size == (128, 384)


def test_a_logo_stays_whole_and_nothing_is_enlarged() -> None:
    logo = clean_picture(picture((2000, 500)), "image/png", crop=False)
    small = clean_picture(picture((60, 40)), "image/png", crop=False)
    square = clean_picture(picture((60, 40)), "image/png", crop=True)
    assert logo is not None and small is not None and square is not None
    assert opened(logo).size == (384, 96)
    assert opened(small).size == (60, 40)
    assert opened(square).size == (40, 40)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(picture((20, 20), "RGBA"), id="alpha"),
        pytest.param(picture((20, 20), "P", transparency=0), id="palette"),
        pytest.param(picture((20, 20), "RGB", transparency=(0, 0, 0)), id="colour"),
    ],
)
def test_a_see_through_logo_stays_see_through(data: bytes) -> None:
    cleaned = clean_picture(data, "image/png", crop=False)
    assert cleaned is not None
    assert opened(cleaned).convert("RGBA").getpixel((0, 0))[3] == 0


def test_a_picture_that_is_not_its_declared_type_is_refused() -> None:
    assert clean_picture(image_bytes("image/png"), "image/jpeg", crop=True) is None
    assert clean_picture(b"not an image", "image/png", crop=True) is None
