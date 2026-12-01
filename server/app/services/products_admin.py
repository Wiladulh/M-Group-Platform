"""Product management under Vending: create, edit, activate or deactivate, image replace and delete (spec §14.11)."""

import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.services.audit import log_admin_action
from app.services.catalog import bump_catalog_version
from app.services.image_convert import ImageError, convert_product_image

PRODUCT_CODE = re.compile(r"^PRD-(\d{4,})$")
PRICE_MIN, PRICE_MAX = 100, 1_000_000


class ProductAdminError(ValueError):
    """User-facing validation error (Indonesian message)."""


def next_product_code(session: Session) -> str:
    highest = 0
    for (sku,) in session.execute(select(Product.sku).where(Product.sku.like("PRD-%"))):
        match = PRODUCT_CODE.match(sku)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"PRD-{highest + 1:04d}"


def _name(value: str | None) -> str:
    cleaned = (value or "").strip()
    if not 2 <= len(cleaned) <= 40:
        raise ProductAdminError("Nama produk wajib 2-40 karakter")
    return cleaned


def _price(value: str | int | None) -> int:
    try:
        price = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ProductAdminError("Harga harus berupa angka bulat") from exc
    if not PRICE_MIN <= price <= PRICE_MAX:
        raise ProductAdminError("Harga harus Rp 100 sampai Rp 1.000.000")
    return price


def _description(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    if len(cleaned) > 200:
        raise ProductAdminError("Deskripsi maksimal 200 karakter")
    return cleaned or None


def _snapshot(product: Product) -> dict:
    return {
        "sku": product.sku,
        "name": product.name,
        "price": product.price,
        "is_active": product.is_active,
        "image_hash": product.image_hash,
    }


def create_product(
    session: Session,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    price: str | None,
    description: str | None,
) -> Product:
    product = Product(
        sku=next_product_code(session),
        name=_name(name),
        price=_price(price),
        description=_description(description),
        is_active=True,
    )
    session.add(product)
    session.flush()
    bump_catalog_version(session)
    log_admin_action(
        session, actor, "PRODUCT_CREATED", "product", product.sku, after=_snapshot(product), ip=ip
    )
    return product


def update_product(
    session: Session,
    product: Product,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    price: str | None,
    description: str | None,
) -> None:
    before = _snapshot(product)
    product.name = _name(name)
    product.price = _price(price)
    product.description = _description(description)
    session.flush()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "PRODUCT_UPDATED",
        "product",
        product.sku,
        before=before,
        after=_snapshot(product),
        ip=ip,
    )


def set_active(
    session: Session, product: Product, active: bool, *, actor: str, ip: str | None
) -> None:
    """Products are never deleted, only deactivated (spec §14.11)."""
    before = _snapshot(product)
    product.is_active = active
    session.flush()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "PRODUCT_STATUS_CHANGED",
        "product",
        product.sku,
        before=before,
        after=_snapshot(product),
        ip=ip,
    )


def replace_image(
    session: Session,
    product: Product,
    raw: bytes,
    *,
    media_dir: Path,
    actor: str,
    ip: str | None,
) -> None:
    """Store a converted image, then remove the old file so the device keeps a valid copy."""
    try:
        processed = convert_product_image(raw)
    except ImageError as exc:
        raise ProductAdminError(str(exc)) from exc
    folder = media_dir / "products"
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"{product.sku}_{processed.hash8}.jpg"
    (folder / filename).write_bytes(processed.data)

    old_path = (media_dir / product.image_path) if product.image_path else None
    before = _snapshot(product)
    product.image_path = f"products/{filename}"
    product.image_hash = processed.hash8
    product.image_sha256 = processed.sha256
    product.image_size = processed.size
    session.flush()
    if old_path is not None and old_path.name != filename and old_path.is_file():
        old_path.unlink()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "PRODUCT_IMAGE_REPLACED",
        "product",
        product.sku,
        before=before,
        after=_snapshot(product),
        ip=ip,
    )


def remove_image(
    session: Session, product: Product, *, media_dir: Path, actor: str, ip: str | None
) -> None:
    if not product.image_path:
        return
    before = _snapshot(product)
    old_path = media_dir / product.image_path
    product.image_path = None
    product.image_hash = None
    product.image_sha256 = None
    product.image_size = None
    session.flush()
    if old_path.is_file():
        old_path.unlink()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "PRODUCT_IMAGE_REMOVED",
        "product",
        product.sku,
        before=before,
        after=_snapshot(product),
        ip=ip,
    )
