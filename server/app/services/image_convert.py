"""Product image conversion: 160x160 JPEG, center crop, at most 20 KB, SHA-256 identity (spec §9.4, §14.11)."""

import hashlib
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
OUTPUT_SIDE = 160
MAX_OUTPUT_BYTES = 20 * 1024
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
QUALITY_STEPS = (80, 70, 60, 50, 40)


class ImageError(ValueError):
    """User-facing image problem (Indonesian message)."""


@dataclass(frozen=True)
class ProcessedImage:
    data: bytes
    sha256: str
    hash8: str
    size: int


def convert_product_image(raw: bytes) -> ProcessedImage:
    if not raw:
        raise ImageError("File gambar kosong")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ImageError("Ukuran gambar maksimal 5 MB")
    try:
        probe = Image.open(BytesIO(raw))
        fmt = probe.format
        probe.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ImageError("Format gambar harus JPG, PNG, atau WebP") from exc
    if fmt not in ALLOWED_FORMATS:
        raise ImageError("Format gambar harus JPG, PNG, atau WebP")

    image = ImageOps.exif_transpose(probe).convert("RGB")
    width, height = image.size
    side = min(width, height)
    left, top = (width - side) // 2, (height - side) // 2
    square = image.crop((left, top, left + side, top + side)).resize(
        (OUTPUT_SIDE, OUTPUT_SIDE), Image.Resampling.LANCZOS
    )

    for quality in QUALITY_STEPS:
        buffer = BytesIO()
        square.save(buffer, format="JPEG", quality=quality, optimize=True)
        output = buffer.getvalue()
        if len(output) <= MAX_OUTPUT_BYTES:
            break
    else:
        raise ImageError("Gambar terlalu rumit: hasil melebihi 20 KB")

    digest = hashlib.sha256(output).hexdigest()
    return ProcessedImage(data=output, sha256=digest, hash8=digest[:8], size=len(output))
