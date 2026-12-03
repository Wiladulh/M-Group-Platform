"""Product image upload validation: size, format and decoding limits (spec §9.4)."""

import hashlib
from io import BytesIO

import pytest
from app.services.image_convert import (
    MAX_OUTPUT_BYTES,
    MAX_UPLOAD_BYTES,
    OUTPUT_SIDE,
    ImageError,
    convert_product_image,
)
from PIL import Image


def _encode(fmt: str, width: int = 640, height: int = 480) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), (200, 40, 40)).save(buffer, format=fmt)
    return buffer.getvalue()


def test_empty_upload_is_rejected() -> None:
    with pytest.raises(ImageError, match="kosong"):
        convert_product_image(b"")


def test_upload_over_five_megabytes_is_rejected_before_decoding() -> None:
    with pytest.raises(ImageError, match="5 MB"):
        convert_product_image(b"\x00" * (MAX_UPLOAD_BYTES + 1))


def test_non_image_bytes_are_rejected() -> None:
    with pytest.raises(ImageError, match="JPG, PNG, atau WebP"):
        convert_product_image(b"<html>bukan gambar</html>")


def test_disallowed_image_format_is_rejected() -> None:
    with pytest.raises(ImageError, match="JPG, PNG, atau WebP"):
        convert_product_image(_encode("GIF", 32, 32))


def test_valid_png_becomes_small_square_jpeg() -> None:
    result = convert_product_image(_encode("PNG"))
    assert result.data[:2] == b"\xff\xd8"  # marker SOI JPEG
    assert result.size <= MAX_OUTPUT_BYTES
    assert result.sha256 == hashlib.sha256(result.data).hexdigest()
    assert result.hash8 == result.sha256[:8]
    assert Image.open(BytesIO(result.data)).size == (OUTPUT_SIDE, OUTPUT_SIDE)
