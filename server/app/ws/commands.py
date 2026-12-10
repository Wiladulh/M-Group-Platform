"""Acknowledged server-to-device binding command builders."""

from app.services.topup_reset import TOPUP_RESET_ID_PREFIX
from app.ws.connection_manager import manager
from app.ws.protocol import EnvelopeEnvelope


async def send_bind_start(
    device_id_pk: int,
    session_uuid: str,
    member_name: str,
    mode: str,
    timeout_s: int,
) -> bool:
    envelope = EnvelopeEnvelope.build(
        "bind.start",
        {
            "session_uuid": session_uuid,
            "member_name": member_name,
            "mode": mode,
            "timeout_s": timeout_s,
        },
    )
    return await manager.send_with_ack(device_id_pk, envelope)


async def send_bind_pin_required(device_id_pk: int, session_uuid: str) -> bool:
    envelope = EnvelopeEnvelope.build(
        "bind.pin_required",
        {"session_uuid": session_uuid},
    )
    return await manager.send_with_ack(device_id_pk, envelope)


async def send_bind_error(device_id_pk: int, session_uuid: str, code: str, message: str) -> bool:
    envelope = EnvelopeEnvelope.build(
        "bind.error",
        {"session_uuid": session_uuid, "code": code, "message": message},
    )
    return await manager.send_with_ack(device_id_pk, envelope)


async def send_bind_done(device_id_pk: int, session_uuid: str, uid: str, status: str) -> bool:
    uid_masked = "••••" + uid[-4:]
    envelope = EnvelopeEnvelope.build(
        "bind.done",
        {"session_uuid": session_uuid, "uid_masked": uid_masked, "status": status},
    )
    return await manager.send_with_ack(device_id_pk, envelope)


async def send_bind_cancel(device_id_pk: int, session_uuid: str, reason: str) -> bool:
    envelope = EnvelopeEnvelope.build(
        "bind.cancel",
        {"session_uuid": session_uuid, "reason": reason},
    )
    return await manager.send_with_ack(device_id_pk, envelope)


async def send_topup_reset(device_id_pk: int, txn_uuid: str) -> bool:
    """Push a voided top-up UUID. Returns True only if the socket accepted it.

    The tombstone stays PENDING_DELIVERY until the device acks the message id.
    """
    envelope = EnvelopeEnvelope.build(
        "topup.reset",
        {"txn_uuid": txn_uuid},
        message_id=f"{TOPUP_RESET_ID_PREFIX}{txn_uuid}",
    )
    return await manager.send_with_ack(device_id_pk, envelope)
