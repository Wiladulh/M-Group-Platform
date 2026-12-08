"""Vending catalog, one-product payment, and dispense-result application services."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import DomainError
from app.models import Card, CatalogMeta, Member, Product, Transaction, VendingSlot
from app.schemas.vending import (
    DispenseResultResponse,
    VendingPaymentRequest,
    VendingPaymentResponse,
)
from app.security.device_auth import DeviceAuthInfo
from app.services.allowance import assert_can_spend_online
from app.services.ledger import IdempotencyConflict, InsufficientBalance, LedgerService
from app.services.payment import (
    _check_clock,
    _check_pin,
    _iso_utc,
    _load_card_member,
    _require_active,
)
from app.services.vending_stock import consume_unit, reserve_unit

logger = logging.getLogger(__name__)
MEDIA_URL_PREFIX = "/api/v1/media/products"


def _require_vending(device: DeviceAuthInfo) -> None:
    if device.type != "vending":
        raise DomainError(
            code="VALIDATION_ERROR",
            status_code=403,
            details={"detail": "Endpoint ini hanya untuk perangkat vending"},
        )


def _catalog_version(session: Session) -> int:
    meta = session.get(CatalogMeta, 1)
    return meta.version if meta is not None else 0


def build_catalog(session: Session, device: DeviceAuthInfo) -> tuple[int, dict[str, Any]]:
    """Return (version, body). Every slot 1..slot_count appears, empty ones with product null."""
    _require_vending(device)
    version = _catalog_version(session)
    slot_count = device.slot_count or 0
    rows = {
        row.slot_no: (row, product)
        for row, product in session.execute(
            select(VendingSlot, Product)
            .outerjoin(Product, VendingSlot.product_id == Product.id)
            .where(VendingSlot.device_id == device.id)
        ).all()
    }
    slots = []
    for slot_no in range(1, slot_count + 1):
        slot, product = rows.get(slot_no, (None, None))
        image_url = None
        if product is not None and product.image_path:
            image_url = f"{MEDIA_URL_PREFIX}/{product.image_path.rsplit('/', 1)[-1]}"
        slots.append(
            {
                "slot_no": slot_no,
                "product_id": product.id if product else None,
                "name": product.name if product else None,
                "price": product.price if product else None,
                "stock": slot.stock if slot else 0,
                "is_active": bool(
                    product and product.is_active and slot and slot.stock - slot.reserved_stock > 0
                ),
                "product_active": bool(product and product.is_active),
                "stock_available": max(0, slot.stock - slot.reserved_stock) if slot else 0,
                "image_hash": product.image_hash if product else None,
                "image_sha256": product.image_sha256 if product else None,
                "image_size": product.image_size if product else None,
                "image_url": image_url,
                "servo_type": slot.servo_type if slot else "positional",
                "home_deg": slot.home_deg if slot else 0,
                "dispense_deg": slot.dispense_deg if slot else 90,
                "hold_ms": slot.hold_ms if slot else 700,
                "run_ms": slot.run_ms if slot else 0,
            }
        )
    return version, {"version": version, "slot_count": slot_count, "slots": slots}


def _slot_and_product(
    session: Session, device_pk: int, slot_no: int
) -> tuple[VendingSlot, Product]:
    row = session.execute(
        select(VendingSlot, Product)
        .outerjoin(Product, VendingSlot.product_id == Product.id)
        .where(VendingSlot.device_id == device_pk, VendingSlot.slot_no == slot_no)
    ).first()
    if row is None or row[1] is None:
        raise DomainError(
            code="VALIDATION_ERROR",
            status_code=422,
            details={"detail": "Slot kosong atau tidak ditemukan"},
        )
    slot, product = row
    if not product.is_active:
        raise DomainError(code="PRODUCT_INACTIVE", status_code=422)
    if slot.stock - slot.reserved_stock <= 0:
        raise DomainError(code="OUT_OF_STOCK", status_code=422)
    return slot, product


def _items(txn: Transaction) -> dict[str, Any]:
    return json.loads(txn.items_json) if txn.items_json else {}


def _payment_response(txn: Transaction, member_code: str) -> VendingPaymentResponse:
    items = _items(txn)
    return VendingPaymentResponse(
        txn_uuid=txn.txn_uuid,
        status=txn.status,
        slot_no=items.get("slot_no", 0),
        product_id=items.get("product_id", 0),
        product_name=items.get("product_name", ""),
        amount=txn.amount,
        member_code=member_code,
        balance_after=txn.balance_after,
        occurred_at_utc=_iso_utc(txn.occurred_at),
    )


class VendingService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.ledger = LedgerService(session)

    def process_payment(
        self,
        session: Session,
        device: DeviceAuthInfo,
        payload: VendingPaymentRequest,
    ) -> VendingPaymentResponse:
        _require_vending(device)
        now = datetime.now(UTC)
        _check_clock(payload.ts, now)
        card, member = _load_card_member(session, payload.uid)
        _check_pin(session, card.id, payload.pin, card.pin_hash)
        card_id, member_id, member_code = card.id, member.id, member.member_code
        session.rollback()

        existing = session.scalar(
            select(Transaction).where(Transaction.txn_uuid == payload.txn_uuid)
        )
        if existing is not None:
            same = (
                existing.member_id == member_id
                and existing.card_id == card_id
                and existing.device_id == device.id
                and existing.type == "PAYMENT"
                and existing.source == "ONLINE"
                and _items(existing).get("slot_no") == payload.slot_no
            )
            if not same:
                raise DomainError(code="DUPLICATE_TXN", status_code=409)
            response = _payment_response(existing, member_code)
            session.rollback()
            return response
        # Close the read autobegin before the write transaction opens.
        session.rollback()

        try:
            with session.begin():
                slot, product = _slot_and_product(session, device.id, payload.slot_no)
                current_card = session.get(Card, card_id)
                current_member = session.get(Member, member_id)
                if current_card is None or current_member is None:
                    raise DomainError(code="CARD_UNKNOWN", status_code=422)
                # Re-check status inside the debit transaction (audit finding 4).
                _require_active(current_card, current_member)
                # Hold one unit atomically so two payments cannot take the last one (audit finding 6).
                if not reserve_unit(session, slot.id):
                    raise DomainError(code="OUT_OF_STOCK", status_code=422)
                current_card.pin_fail_count = 0
                assert_can_spend_online(session, member_id, product.price)
                txn = self.ledger._debit_internal(
                    member_id=member_id,
                    amount=product.price,
                    txn_uuid=payload.txn_uuid,
                    card_id=card_id,
                    device_id=device.id,
                    type="PAYMENT",
                    source="ONLINE",
                    items_json=json.dumps(
                        {
                            "slot_no": slot.slot_no,
                            "product_id": product.id,
                            "product_name": product.name,
                            "sku": product.sku,
                        },
                        ensure_ascii=False,
                    ),
                    occurred_at=now,
                    performed_by_type="DEVICE",
                    performed_by_id=device.device_id,
                )
                # Stock is reduced only when the dispense succeeds (spec §9.4).
                txn.status = "PENDING_DISPENSE"
                txn.vending_reserved = True
                response = _payment_response(txn, member_code)
            logger.info(
                "vending_payment_pending txn_uuid=%s device_id=%s slot=%s",
                payload.txn_uuid,
                device.device_id,
                payload.slot_no,
            )
            return response
        except InsufficientBalance as exc:
            raise DomainError(code="INSUFFICIENT_BALANCE", status_code=422) from exc
        except IdempotencyConflict as exc:
            raise DomainError(code="DUPLICATE_TXN", status_code=409) from exc

    def dispense_result(
        self,
        session: Session,
        device: DeviceAuthInfo,
        txn_uuid: str,
        result: str,
    ) -> DispenseResultResponse:
        _require_vending(device)
        txn = session.scalar(select(Transaction).where(Transaction.txn_uuid == txn_uuid))
        if txn is None or txn.device_id != device.id or txn.type != "PAYMENT":
            raise DomainError(
                code="VALIDATION_ERROR",
                status_code=404,
                details={"detail": "Transaksi tidak ditemukan"},
            )
        slot_no = _items(txn).get("slot_no", 0)
        txn_id, status = txn.id, txn.status
        session.rollback()

        if result == "ok":
            if status == "COMPLETED":
                return DispenseResultResponse(txn_uuid=txn_uuid, status=status, slot_no=slot_no)
            if status != "PENDING_DISPENSE":
                raise DomainError(code="VALIDATION_ERROR", status_code=409)
            with session.begin():
                current = session.get(Transaction, txn_id)
                if current is None or current.status != "PENDING_DISPENSE":
                    raise DomainError(code="VALIDATION_ERROR", status_code=409)
                slot = session.scalar(
                    select(VendingSlot).where(
                        VendingSlot.device_id == device.id, VendingSlot.slot_no == slot_no
                    )
                )
                stock_after = None
                if slot is not None:
                    if slot.stock <= 0:
                        # The product left the machine, so the record must still complete.
                        logger.warning(
                            "vending_stock_underflow_clamped device_id=%s slot=%s",
                            device.device_id,
                            slot_no,
                        )
                    consume_unit(session, current, slot.id)
                    session.refresh(slot)
                    stock_after = slot.stock
                current.status = "COMPLETED"
            return DispenseResultResponse(
                txn_uuid=txn_uuid,
                status="COMPLETED",
                slot_no=slot_no,
                stock_after=stock_after,
            )

        # result == "failed": the ledger service records DISPENSE_FAILED and a linked full refund.
        if status == "DISPENSE_FAILED":
            return DispenseResultResponse(txn_uuid=txn_uuid, status=status, slot_no=slot_no)
        if status != "PENDING_DISPENSE":
            raise DomainError(code="VALIDATION_ERROR", status_code=409)
        self.ledger.fail_pending_dispense(txn_id, auto_refund=True)
        return DispenseResultResponse(txn_uuid=txn_uuid, status="DISPENSE_FAILED", slot_no=slot_no)
