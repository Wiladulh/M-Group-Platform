# Architecture

## Balance mutation pipeline

All balance mutations follow one atomic path:

1. A domain service starts one database transaction.
2. `LedgerService._debit_internal()`, `_credit_internal()`, or `_reverse_internal()` applies the integer-Rupiah balance mutation and writes its ledger row.
3. The ledger service calls `_refresh_allowances(member_id)` before the transaction commits.
4. `AllowanceService.apply_allowances()` recalculates cache membership and per-device offline allowances, flushes those rows, and appends a `CacheUpdateEvent` to `session.info["mgt_pending_events"]`.
5. SQLAlchemy's `Session.after_commit` listener publishes queued events through the in-process `EventBus` only after a successful commit.
6. P10 may subscribe a WebSocket bridge to the event bus. No WebSocket subscriber is part of P9.

A matching `Session.after_rollback` listener discards pending events. This prevents a session reused after rollback from publishing stale cache snapshots on a later commit.

## Offline member cache and allowance

Each active offline-capable device caches up to 100 members. The first positions are ordered by completed PAYMENT count on that device during the previous 60 days, then most recent payment timestamp. Remaining positions are filled by most recent completed PAYMENT on any device. Only ACTIVE members with an ACTIVE card are eligible.

For a member, N is the number of offline-capable device caches that include that member. Each included device receives `min(offline_card_cap, floor(member.balance / N))`. This keeps the sum of allowances at or below the member's balance.

In `offline_hold_mode=soft`, online payments may spend the full balance. In `hard`, the spendable online balance is `member.balance - sum(offline_allowances.amount)`; PaymentService checks this before every online debit, and admin top-up reversal checks it before its debit.


## WebSocket layer (P10)

The authenticated device transport is mounted at `/ws/device`, separately from REST routers. The device sends its token inside the first hello envelope. The connection manager enforces one socket per device and persists online/offline state and device events. Each database operation uses a short-lived SessionLocal session; no SQLAlchemy session is held for the socket lifetime. Committed domain events are bridged to an asyncio queue and broadcast to connected devices. Heartbeat defaults are 10-second ping target, 25-second pong timeout, and 30-second idle disconnect. Offline alerts are best-effort and controlled by ALERT_WEBHOOK_URL.


## Remote card binding (P11)

```mermaid
sequenceDiagram
  participant A as Admin UI (P14)
  participant S as BindingService
  participant D as Cashier Device
  participant DB as Database
  A->>S: create_session(member, device, mode)
  S->>DB: persist WAITING_DEVICE, expires_at + 90s
  A->>D: bind.start (ack required)
  D->>S: bind.card_scanned
  S->>DB: validate UID and move to WAITING_PIN
  D->>S: bind.pin_submitted(pin, confirm)
  S->>DB: atomic card/PIN/session mutation
  S->>D: bind.done (masked UID, ack required)
  S-->>D: cache/card events after commit
```

Binding supports NEW_CARD, REPLACE_CARD, and PIN_ONLY. The service owns the transactional state machine; P11 adds no admin router. P14 will expose the future `POST /admin/bind-sessions` endpoint.


## Background task topology (P13)

All four workers are created by the FastAPI lifespan and cancelled together during shutdown. The lifespan awaits all tasks with `asyncio.gather(..., return_exceptions=True)`.

| Loop | Interval | Purpose |
|---|---:|---|
| `bind_expiry_loop` | 5 s | Expire abandoned remote card-binding sessions and send `bind.cancel` |
| `offline_monitor_loop` | 10 s | Detect disconnected devices and process offline alerts |
| `pending_dispense_monitor_loop` | 30 s | Refund vending transactions still `PENDING_DISPENSE` more than 2 minutes after creation |
| `admin_session_monitor_loop` | 60 s | Revoke administrator sessions whose expiry time has passed |

The dispense worker rechecks the transaction status inside the ledger transaction before crediting a refund. It changes the original row to `DISPENSE_FAILED` and creates one linked `REFUND` / `CREDIT` row atomically; repeated scans return the existing linked refund and do not credit the balance twice. The admin-session worker updates only rows with `revoked_at IS NULL` and an expired `expires_at`, making repeated cycles safe.

## Pay flow online (P16-e)

```mermaid
sequenceDiagram
  participant C as Cashier/Vending
  participant S as Server
  participant L as Ledger
  C->>S: POST /api/v1/payments (txn_uuid, uid, amount, ts, pin)
  S->>S: cek PIN, clock skew, kartu, status member
  alt saldo cukup
    S->>L: debit (PENDING_DISPENSE untuk vending)
    S-->>C: 200 COMPLETED / PENDING_DISPENSE
  else saldo kurang
    S-->>C: 409 INSUFFICIENT_BALANCE
  end
  Note over C,S: txn_uuid unik. Pengulangan mengembalikan hasil asli (DUPLICATE_TXN).
```

## Offline sync

```mermaid
sequenceDiagram
  participant C as Perangkat offline
  participant S as Server
  C->>S: POST /api/v1/device/sync (maks 50 item)
  loop tiap item
    S->>S: cek txn_uuid, kartu, status member, saldo
    alt diterima
      S-->>C: ACCEPTED
    else sudah ada
      S-->>C: DUPLICATE
    else ditolak
      S-->>C: REJECTED (INSUFFICIENT_AT_SYNC, CARD_UNKNOWN, MEMBER_SUSPENDED, CLOCK_SKEW_OFFLINE)
    end
  end
```

## Member cache dan allowance

```mermaid
flowchart TD
  A[Pembayaran COMPLETED di perangkat] --> B[Kartu masuk cache perangkat]
  B --> C[GET /api/v1/device/member-cache?since=N]
  C --> D{Versi entri berubah?}
  D -- ya --> E[Perangkat memperbarui saldo snapshot dan allowance]
  D -- tidak --> F[Tidak ada perubahan]
  G[Suspend, deaktivasi kartu, atau penyesuaian saldo] --> H[Versi cache dinaikkan dan cache.invalidate dikirim]
  H --> C
```
