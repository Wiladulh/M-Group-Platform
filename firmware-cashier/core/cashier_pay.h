#pragma once
// Cashier pay flow, manual mode (spec 6.5 and 6.6). Transport-free: HTTP and time come from
// interfaces so the same logic runs on ESP32 and in host tests.
#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>

#include "mgroup_member_cache.h"
#include "mgroup_pending_queue.h"

namespace mgroup {

struct PayInput {
  std::string txnUuid;  // generated once per payment; reused on every retry (spec 6.5 step 5)
  std::string uid;
  std::string pin;      // 4 digits, sent only in this request
  int64_t amount = 0;
  int64_t ts = 0;       // device epoch seconds
};

// What the server returned, already parsed by the adapter.
struct ServerReply {
  enum class Kind : uint8_t { NoResponse, Ok, Error, NotFound };
  Kind kind = Kind::NoResponse;
  std::string errorCode;     // for Error, e.g. INSUFFICIENT_BALANCE, INVALID_PIN
  std::string status;        // for transaction status: COMPLETED, REVERSED, REJECTED, ...
  int64_t balanceAfter = 0;
  int attemptsLeft = -1;     // from INVALID_PIN details, -1 when absent
};

class ServerLink {
 public:
  virtual ~ServerLink() = default;
  virtual ServerReply postPayment(const PayInput& input) = 0;
  virtual ServerReply getTransaction(const std::string& txnUuid) = 0;
};

class Clock {
 public:
  virtual ~Clock() = default;
  virtual uint64_t nowMs() = 0;
  virtual int64_t epochSeconds() = 0;  // returns 0 when the clock is not valid
};

// Offline settings from the device config (spec 10.7 defaults).
struct OfflineSettings {
  bool enabled = true;
  int64_t txnMax = 30000;
  int64_t maxWindowSeconds = 24 * 3600;
  int64_t lastSuccessfulSync = 0;  // epoch seconds
};

struct PayResult {
  enum class Outcome : uint8_t {
    Completed,        // server confirmed
    Declined,         // server rejected with a definitive error
    OfflineCompleted, // accepted offline and queued for sync
    OfflineRejected,  // server did not process it and offline rules fail
    StatusUnknown     // server unreachable and status cannot be determined (spec 6.5 step 6)
  };
  Outcome outcome = Outcome::StatusUnknown;
  std::string code;        // server error code or offline decision message key
  std::string message;     // screen text
  std::string txnUuid;     // always shown for StatusUnknown
  int64_t balanceAfter = 0;
  int attemptsLeft = -1;
};

class CashierPay {
 public:
  // Spec 6.5 step 5: up to 3 sends with the same txn_uuid within 15 seconds.
  static constexpr int kMaxSendAttempts = 3;
  static constexpr uint64_t kSendWindowMs = 15000;

  // verifyPin checks the 4-digit PIN against the local PBKDF2 verifier. It is used only offline.
  using PinVerifier = std::function<bool(const std::string& uid, const std::string& pin)>;
  using QueuePersist = std::function<bool(const PendingQueue& queue)>;

  CashierPay(ServerLink& link, Clock& clock, MemberCache& cache, PendingQueue& queue,
             const OfflineSettings& settings, PinVerifier verifyPin, std::string deviceId,
             uint32_t bootCounter, QueuePersist persistQueue);

  PayResult pay(const PayInput& input);

 private:
  PayResult offlinePath(const PayInput& input, bool serverSaysNotProcessed);
  void refreshCacheBalance(const std::string& uid, int64_t balanceAfter);
  ServerLink& link_;
  Clock& clock_;
  MemberCache& cache_;
  PendingQueue& queue_;
  const OfflineSettings& settings_;
  PinVerifier verifyPin_;
  std::string deviceId_;
  uint32_t bootCounter_;
  QueuePersist persistQueue_;
};

}  // namespace mgroup
