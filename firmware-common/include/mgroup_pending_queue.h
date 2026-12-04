#pragma once
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace mgroup {

// Spec 10.3 pending transaction. Field order matches the on-disk line format.
struct PendingTxn {
  std::string txnUuid;
  std::string uid;
  int64_t price = 0;
  int64_t offlineTs = 0;      // untrusted device time, sent to the server for ordering
  int32_t slotNo = 0;         // 0 for manual Cashier payments
  std::string productId;      // empty for manual Cashier payments
  std::string dispenseResult; // "ok", "failed", or "unknown" (Vending only)
};

// One line: payload|crc32hex. Payload fields are joined by '|' and must not contain '|' or newlines.
std::string encodePendingLine(const PendingTxn& txn);

// Returns false for lines with a bad CRC or an unexpected field count.
bool decodePendingLine(const std::string& line, PendingTxn& out);

class PendingQueue {
 public:
  explicit PendingQueue(size_t maxLength) : maxLength_(maxLength) {}

  // Rejects a full queue, a duplicate txn_uuid, and fields that would break the line format.
  bool enqueue(const PendingTxn& txn);
  bool ack(const std::string& txnUuid);

  size_t size() const { return items_.size(); }
  size_t maxLength() const { return maxLength_; }
  const std::vector<PendingTxn>& items() const { return items_; }

  // Sum of queued prices for one UID: offline_spent_local in spec 10.2 rule 5.
  int64_t spentLocal(const std::string& uid) const;

  // Serialized lines for the append-only log.
  std::vector<std::string> serialize() const;

  // Loads lines from the log. Lines with a bad CRC, invalid fields, a duplicate txn_uuid,
  // or anything beyond maxLength_ are skipped and counted in the return value (audit finding 5).
  size_t load(const std::vector<std::string>& lines);

 private:
  size_t maxLength_;
  std::vector<PendingTxn> items_;
};

}  // namespace mgroup
