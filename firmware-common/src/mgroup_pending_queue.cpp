#include "mgroup_pending_queue.h"

#include <algorithm>
#include <limits>

#include "mgroup_util.h"

namespace mgroup {

namespace {

bool hasForbidden(const PendingTxn& txn) {
  const std::string* fields[] = {&txn.txnUuid, &txn.uid, &txn.productId, &txn.dispenseResult};
  for (const std::string* f : fields) {
    if (f->find('|') != std::string::npos || f->find('\n') != std::string::npos ||
        f->find('\r') != std::string::npos) return true;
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


// Largest slot number in spec 9 (Vending); 0 is used by manual Cashier payments.
constexpr int64_t kMaxSlotNo = 16;

// Semantic checks shared by enqueue() and load() (audit finding 5).
bool validPendingTxn(const PendingTxn& txn) {
  if (txn.txnUuid.empty() || txn.txnUuid.size() > 36 || txn.uid.empty() ||
      txn.uid.size() > 32 || txn.price <= 0 || txn.offlineTs < 0 ||
      txn.slotNo < 0 || txn.slotNo > kMaxSlotNo || hasForbidden(txn)) return false;
  if (!txn.dispenseResult.empty() && txn.dispenseResult != "ok" &&
      txn.dispenseResult != "failed" && txn.dispenseResult != "unknown") return false;
  if (txn.slotNo == 0 && !txn.productId.empty()) return false;
  if (txn.slotNo > 0 && txn.productId.empty()) return false;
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
  if (!parseInt64(f[2], price) || !parseInt64(f[3], offlineTs) || !parseInt64(f[4], slot)) return false;
  if (slot < std::numeric_limits<int32_t>::min() || slot > std::numeric_limits<int32_t>::max()) {
    return false;
  }
  PendingTxn decoded;
  decoded.txnUuid = f[0];
  decoded.uid = f[1];
  decoded.price = price;
  decoded.offlineTs = offlineTs;
  decoded.slotNo = static_cast<int32_t>(slot);
  decoded.productId = f[5];
  decoded.dispenseResult = f[6];
  if (!validPendingTxn(decoded)) return false;
  out = decoded;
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
    if (item.uid == uid && item.price > 0 &&
        total <= std::numeric_limits<int64_t>::max() - item.price) total += item.price;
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
