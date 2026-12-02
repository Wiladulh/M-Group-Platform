#pragma once
#include <cstddef>
#include <cstdint>

namespace mgroup {

// Spec 10.2: an offline payment is allowed only if every rule holds. Rules are checked in order,
// and the first failing rule decides the result.
enum class OfflineDecision : uint8_t {
  Ok,
  OfflineDisabled,   // rule 1: offline_enabled is false
  ClockInvalid,      // rule 1: clock not valid since boot
  NotCached,         // rule 2: UID not in the local cache
  CardInactive,      // rule 2: card_status is not ACTIVE
  PinLocked,         // rule 3: entry locked locally after 3 consecutive failures
  PinWrong,          // rule 3: PIN does not match the verifier
  OverTxnMax,        // rule 4: price above offline_txn_max
  OverAllowance,     // rule 5: spent_local + price above allowance
  WindowExpired,     // rule 6: last successful sync older than offline_max_window
  QueueFull          // rule 7: pending queue at offline_queue_max
};

struct OfflineContext {
  bool offlineEnabled = false;
  bool clockValid = false;
  bool cached = false;
  bool cardActive = false;
  bool pinLocked = false;
  bool pinOk = false;
  int64_t price = 0;
  int64_t offlineTxnMax = 30000;
  int64_t spentLocal = 0;
  int64_t allowance = 0;
  int64_t syncAgeSeconds = 0;
  int64_t maxWindowSeconds = 24 * 3600;
  size_t queueLength = 0;
  size_t queueMax = 500;
};

OfflineDecision evaluateOfflinePay(const OfflineContext& ctx);

// Short Indonesian message for the screen. Wording follows spec 6.6 and 10.2.
const char* offlineDecisionMessage(OfflineDecision decision);

}  // namespace mgroup
