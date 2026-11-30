"""Product image download for vending units (spec §9.4)."""

import re
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app.config import get_settings
from app.errors import DomainError
from app.security.device_auth import DeviceAuthInfo, require_device

router = APIRouter(prefix="/api/v1/media", tags=["media"])
FILE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,160}$")


@router.get("/products/{file_name}")
def get_product_image(
    file_name: str,
    device_auth: DeviceAuthInfo = Depends(require_device),  # noqa: B008
) -> FileResponse:
    """Serve a product JPEG. File names carry a content hash, so they are immutable."""
    if not FILE_PATTERN.fullmatch(file_name) or file_name.startswith("."):
        raise DomainError(code="VALIDATION_ERROR", status_code=404)
    root = (Path(get_settings().media_dir) / "products").resolve()
    path = (root / file_name).resolve()
    if path.parent != root or not path.is_file():
        raise DomainError(code="VALIDATION_ERROR", status_code=404)
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )
