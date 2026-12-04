#include "mgroup_pending_queue.h"

#include <algorithm>
#include <limits>

#include "mgroup_util.h"

namespace mgroup {

namespace {

bool hasForbidden(const PendingTxn& txn) {
  const std::string* fields[] = {&txn.txnUuid, &txn.uid, &txn.productId, &txn.dispenseResult};
  for (const std::string* f : fields) {
    if (f->find('|') != std::string::npos || f->find('\n') != std::string::npos) return true;
  }
  return false;
}

std::vector<std::string> split(const std::string& s, char sep) {
  std::vector<std::string> out;
  std::string current;
  for (char c : s) {
    if (c == sep) {
      out.push_back(current);
      current.clear();
    } else {
      current.push_back(c);
    }
  }
  out.push_back(current);
  return out;
}

bool parseInt(const std::string& s, int64_t& out) {
  if (s.empty()) return false;
  size_t i = 0;
  bool negative = false;
  if (s[0] == '-') {
    negative = true;
    i = 1;
    if (s.size() == 1) return false;
  }
  // Accumulate the magnitude in unsigned space and stop before it exceeds the range.
  const uint64_t limit = negative ? static_cast<uint64_t>(std::numeric_limits<int64_t>::max()) + 1
                                  : static_cast<uint64_t>(std::numeric_limits<int64_t>::max());
  uint64_t magnitude = 0;
  for (; i < s.size(); ++i) {
    if (s[i] < '0' || s[i] > '9') return false;
    const uint64_t digit = static_cast<uint64_t>(s[i] - '0');
    if (magnitude > (limit - digit) / 10) return false;  // magnitude * 10 + digit would exceed limit
    magnitude = magnitude * 10 + digit;
  }
  if (!negative) {
    out = static_cast<int64_t>(magnitude);
  } else if (magnitude == limit) {
    out = std::numeric_limits<int64_t>::min();
  } else {
    out = -static_cast<int64_t>(magnitude);
  }
  return true;
}

// Largest slot number in spec 9 (Vending); 0 is used by manual Cashier payments.
constexpr int64_t kMaxSlotNo = 16;

// Semantic checks shared by enqueue() and load() (audit finding 5).
bool validPendingTxn(const PendingTxn& txn) {
  if (txn.txnUuid.empty() || txn.uid.empty()) return false;
  if (txn.price <= 0 || txn.offlineTs < 0) return false;
  if (txn.slotNo < 0 || txn.slotNo > kMaxSlotNo) return false;
  if (hasForbidden(txn)) return false;
  return true;
}

bool hasUuid(const std::vector<PendingTxn>& items, const std::string& txnUuid) {
  for (const auto& item : items) {
    if (item.txnUuid == txnUuid) return true;
  }
  return false;
}

}  // namespace

std::string encodePendingLine(const PendingTxn& txn) {
  std::string payload = txn.txnUuid + "|" + txn.uid + "|" + std::to_string(txn.price) + "|" +
                        std::to_string(txn.offlineTs) + "|" + std::to_string(txn.slotNo) + "|" +
                        txn.productId + "|" + txn.dispenseResult;
  return payload + "|" + toHex8(crc32(payload));
}

bool decodePendingLine(const std::string& line, PendingTxn& out) {
  size_t cut = line.rfind('|');
  if (cut == std::string::npos) return false;
  std::string payload = line.substr(0, cut);
  std::string crcText = line.substr(cut + 1);
  if (crcText != toHex8(crc32(payload))) return false;

  std::vector<std::string> f = split(payload, '|');
  if (f.size() != 7) return false;
  int64_t price = 0;
  int64_t offlineTs = 0;
  int64_t slot = 0;
  if (!parseInt(f[2], price) || !parseInt(f[3], offlineTs) || !parseInt(f[4], slot)) return false;
  if (slot < std::numeric_limits<int32_t>::min() || slot > std::numeric_limits<int32_t>::max()) {
    return false;
  }
  out.txnUuid = f[0];
  out.uid = f[1];
  out.price = price;
  out.offlineTs = offlineTs;
  out.slotNo = static_cast<int32_t>(slot);
  out.productId = f[5];
  out.dispenseResult = f[6];
  return true;
}

bool PendingQueue::enqueue(const PendingTxn& txn) {
  if (items_.size() >= maxLength_) return false;
  if (!validPendingTxn(txn)) return false;
  if (hasUuid(items_, txn.txnUuid)) return false;
  items_.push_back(txn);
  return true;
}

bool PendingQueue::ack(const std::string& txnUuid) {
  auto it = std::find_if(items_.begin(), items_.end(),
                         [&](const PendingTxn& t) { return t.txnUuid == txnUuid; });
  if (it == items_.end()) return false;
  items_.erase(it);
  return true;
}

int64_t PendingQueue::spentLocal(const std::string& uid) const {
  int64_t total = 0;
  for (const auto& item : items_) {
    if (item.uid == uid) total += item.price;
  }
  return total;
}

std::vector<std::string> PendingQueue::serialize() const {
  std::vector<std::string> lines;
  lines.reserve(items_.size());
  for (const auto& item : items_) lines.push_back(encodePendingLine(item));
  return lines;
}

size_t PendingQueue::load(const std::vector<std::string>& lines) {
  size_t rejected = 0;
  items_.clear();
  for (const auto& line : lines) {
    PendingTxn txn;
    const bool ok = decodePendingLine(line, txn) && validPendingTxn(txn) &&
                    !hasUuid(items_, txn.txnUuid) && items_.size() < maxLength_;
    if (!ok) {
      ++rejected;
      continue;
    }
    items_.push_back(txn);
  }
  return rejected;
}

}  // namespace mgroup
