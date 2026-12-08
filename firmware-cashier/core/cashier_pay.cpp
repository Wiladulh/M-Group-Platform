#include "cashier_pay.h"

#include "mgroup_offline_policy.h"

namespace mgroup {

CashierPay::CashierPay(ServerLink& link, Clock& clock, MemberCache& cache, PendingQueue& queue,
                       const OfflineSettings& settings, PinVerifier verifyPin,
                       std::string deviceId, uint32_t bootCounter, QueuePersist persistQueue)
    : link_(link),
      clock_(clock),
      cache_(cache),
      queue_(queue),
      settings_(settings),
      verifyPin_(std::move(verifyPin)),
      deviceId_(std::move(deviceId)),
      bootCounter_(bootCounter),
      persistQueue_(std::move(persistQueue)) {}

PayResult CashierPay::pay(const PayInput& input) {
  PayResult result;
  result.txnUuid = input.txnUuid;

  // Step 4-5: send, and resend with the same txn_uuid only inside the 15 second window.
  const uint64_t start = clock_.nowMs();
  ServerReply reply;
  bool gotReply = false;
  for (int attempt = 1; attempt <= kMaxSendAttempts; ++attempt) {
    if (attempt > 1 && clock_.nowMs() - start > kSendWindowMs) break;
    reply = link_.postPayment(input);
    if (reply.kind != ServerReply::Kind::NoResponse) {
      gotReply = true;
      break;
    }
  }

  if (gotReply) {
    if (reply.kind == ServerReply::Kind::Ok) {
      result.outcome = PayResult::Outcome::Completed;
      result.balanceAfter = reply.balanceAfter;
      result.message = "Pembayaran berhasil";
      refreshCacheBalance(input.uid, reply.balanceAfter);
      return result;
    }
    // Definitive server error: the transaction did not happen.
    result.outcome = PayResult::Outcome::Declined;
    result.code = reply.errorCode.empty() ? "UNKNOWN" : reply.errorCode;
    result.message = "Pembayaran ditolak: " + result.code;
    result.attemptsLeft = reply.attemptsLeft;
    return result;
  }

  // Step 5 end: no reply after the retries. Ask the server what happened to this txn_uuid.
  ServerReply status = link_.getTransaction(input.txnUuid);
  if (status.kind == ServerReply::Kind::Ok) {
    if (status.status == "COMPLETED") {
      result.outcome = PayResult::Outcome::Completed;
      result.balanceAfter = status.balanceAfter;
      result.message = "Pembayaran berhasil";
      refreshCacheBalance(input.uid, status.balanceAfter);
      return result;
    }
    result.outcome = PayResult::Outcome::Declined;
    result.code = status.status;
    result.message = "Pembayaran tidak berhasil: " + status.status;
    return result;
  }
  if (status.kind == ServerReply::Kind::NotFound) {
    // The server never recorded this txn_uuid, so an offline attempt is the only way forward.
    return offlinePath(input, true);
  }
  // Status cannot be determined: offline path, otherwise tell the operator to call admin.
  return offlinePath(input, false);
}

void CashierPay::refreshCacheBalance(const std::string& uid, int64_t balanceAfter) {
  // Spec 10.1: every successful online payment updates that member's cache entry.
  const CacheEntry* existing = cache_.find(uid);
  if (existing == nullptr) return;
  CacheEntry updated = *existing;
  updated.balanceSnapshot = balanceAfter;
  const int64_t nowS = clock_.epochSeconds();
  if (nowS != 0) updated.snapshotTs = nowS;
  cache_.upsert(updated);
  cache_.recordPinSuccess(uid);
}

PayResult CashierPay::offlinePath(const PayInput& input, bool serverSaysNotProcessed) {
  PayResult result;
  result.txnUuid = input.txnUuid;

  if (!settings_.enabled) {
    result.code = "OFFLINE_DISABLED";
    if (serverSaysNotProcessed) {
      result.outcome = PayResult::Outcome::OfflineRejected;
      result.message = "Mode offline dinonaktifkan";
    } else {
      result.outcome = PayResult::Outcome::StatusUnknown;
      result.message = "STATUS TIDAK PASTI, hubungi admin";
    }
    return result;
  }

  if (!settings_.enabled) {
    result.code = "OFFLINE_DISABLED";
    if (serverSaysNotProcessed) {
      result.outcome = PayResult::Outcome::OfflineRejected;
      result.message = "Mode offline dinonaktifkan";
    } else {
      result.outcome = PayResult::Outcome::StatusUnknown;
      result.message = "STATUS TIDAK PASTI, hubungi admin";
    }
    return result;
  }

  const CacheEntry* entry = cache_.find(input.uid);
  OfflineContext ctx;
  ctx.offlineEnabled = settings_.enabled;
  ctx.clockValid = clock_.epochSeconds() != 0;
  ctx.cached = entry != nullptr;
  ctx.cardActive = entry != nullptr && entry->cardActive;
  ctx.pinLocked = cache_.isPinLocked(input.uid);
  // Rule 3 is checked only when the entry is not locked, so a locked card never reads the PIN.
  ctx.pinOk = !ctx.pinLocked && verifyPin_ && verifyPin_(input.uid, input.pin);
  if (!ctx.pinLocked && !ctx.pinOk) cache_.recordPinFailure(input.uid);
  if (ctx.pinOk) cache_.recordPinSuccess(input.uid);
  ctx.price = input.amount;
  ctx.offlineTxnMax = settings_.txnMax;
  ctx.spentLocal = queue_.spentLocal(input.uid);
  ctx.allowance = entry != nullptr ? entry->offlineAllowance : 0;
  const int64_t nowS = clock_.epochSeconds();
  ctx.syncAgeSeconds = nowS > settings_.lastSuccessfulSync ? nowS - settings_.lastSuccessfulSync : 0;
  ctx.maxWindowSeconds = settings_.maxWindowSeconds;
  ctx.queueLength = queue_.size();
  ctx.queueMax = queue_.maxLength();

  const OfflineDecision decision = evaluateOfflinePay(ctx);
  if (decision == OfflineDecision::Ok) {
    PendingTxn txn;
    txn.txnUuid = input.txnUuid;
    txn.uid = input.uid;
    txn.price = input.amount;
    txn.offlineTs = input.ts;
    txn.slotNo = 0;
    txn.dispenseResult.clear();
    if (!queue_.enqueue(txn)) {
      result.outcome = PayResult::Outcome::StatusUnknown;
      result.message = "STATUS TIDAK PASTI, hubungi admin";
      return result;
    }
    // The cashier may report offline success only after the complete queue
    // snapshot has been committed and verified by its storage adapter.
    if (!persistQueue_ || !persistQueue_(queue_)) {
      result.outcome = PayResult::Outcome::StatusUnknown;
      result.message = "PENYIMPANAN GAGAL, transaksi belum dikonfirmasi";
      return result;
    }
    result.outcome = PayResult::Outcome::OfflineCompleted;
    result.balanceAfter = entry->balanceSnapshot - queue_.spentLocal(input.uid);
    result.message = "MODE OFFLINE: pembayaran dicatat";
    result.code = "OFFLINE";
    return result;
  }

  result.code = offlineDecisionMessage(decision);
  if (serverSaysNotProcessed) {
    result.outcome = PayResult::Outcome::OfflineRejected;
    result.message = std::string("Tidak diproses: ") + result.code;
    return result;
  }
  result.outcome = PayResult::Outcome::StatusUnknown;
  result.message = "STATUS TIDAK PASTI, hubungi admin";
  return result;
}

}  // namespace mgroup
