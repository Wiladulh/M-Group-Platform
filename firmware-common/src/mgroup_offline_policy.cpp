#include "mgroup_offline_policy.h"

#include <limits>

namespace mgroup {

OfflineDecision evaluateOfflinePay(const OfflineContext& ctx) {
  if (!ctx.offlineEnabled) return OfflineDecision::OfflineDisabled;
  if (!ctx.clockValid) return OfflineDecision::ClockInvalid;
  if (!ctx.cached) return OfflineDecision::NotCached;
  if (!ctx.cardActive) return OfflineDecision::CardInactive;
  if (ctx.pinLocked) return OfflineDecision::PinLocked;
  if (!ctx.pinOk) return OfflineDecision::PinWrong;
  if (ctx.price > ctx.offlineTxnMax) return OfflineDecision::OverTxnMax;
  if (ctx.spentLocal < 0 || ctx.price > ctx.allowance ||
      ctx.spentLocal > ctx.allowance - ctx.price) {
    return OfflineDecision::OverAllowance;
  }
  if (ctx.syncAgeSeconds > ctx.maxWindowSeconds) return OfflineDecision::WindowExpired;
  if (ctx.queueLength >= ctx.queueMax) return OfflineDecision::QueueFull;
  return OfflineDecision::Ok;
}

const char* offlineDecisionMessage(OfflineDecision decision) {
  switch (decision) {
    case OfflineDecision::Ok:
      return "OK";
    case OfflineDecision::OfflineDisabled:
      return "Mode offline dimatikan";
    case OfflineDecision::ClockInvalid:
      return "Jam perangkat belum valid";
    case OfflineDecision::NotCached:
      return "Kartu tidak ada di cache offline";
    case OfflineDecision::CardInactive:
      return "Kartu tidak aktif";
    case OfflineDecision::PinLocked:
      return "PIN terkunci, hubungi admin";
    case OfflineDecision::PinWrong:
      return "PIN salah";
    case OfflineDecision::OverTxnMax:
      return "Nominal > batas offline";
    case OfflineDecision::OverAllowance:
      return "Saldo/limit offline tidak cukup";
    case OfflineDecision::WindowExpired:
      return "Mode offline kedaluwarsa";
    case OfflineDecision::QueueFull:
      return "Antrean offline penuh";
  }
  return "Kesalahan tidak dikenal";
}

}  // namespace mgroup
