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

bool validPendingTxn(const PendingTxn& txn) {
  if (txn.txnUuid.empty() || txn.txnUuid.size() > 36 || txn.uid.empty() ||
      txn.uid.size() > 32 || txn.price <= 0 || txn.offlineTs < 0 ||
      txn.slotNo < 0 || txn.slotNo > 16 || txn.pinFailEvents > 3 || hasForbidden(txn)) return false;
  if (!txn.dispenseResult.empty() && txn.dispenseResult != "ok" &&
      txn.dispenseResult != "failed" && txn.dispenseResult != "unknown") return false;
  if (txn.slotNo == 0 && !txn.productId.empty()) return false;
  if (txn.slotNo > 0 && txn.productId.empty()) return false;
  return true;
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
  uint64_t value = 0;
  const uint64_t limit = negative
      ? static_cast<uint64_t>(std::numeric_limits<int64_t>::max()) + 1ULL
      : static_cast<uint64_t>(std::numeric_limits<int64_t>::max());
  for (; i < s.size(); ++i) {
    if (s[i] < '0' || s[i] > '9') return false;
    const uint64_t digit = static_cast<uint64_t>(s[i] - '0');
    if (value > (limit - digit) / 10ULL) return false;
    value = value * 10ULL + digit;
  }
  if (negative && value == limit) out = std::numeric_limits<int64_t>::min();
  else out = negative ? -static_cast<int64_t>(value) : static_cast<int64_t>(value);
  return true;
}

}  // namespace

std::string encodePendingLine(const PendingTxn& txn) {
  std::string payload = txn.txnUuid + "|" + txn.uid + "|" + std::to_string(txn.price) + "|" +
                        std::to_string(txn.offlineTs) + "|" + std::to_string(txn.slotNo) + "|" +
                        txn.productId + "|" + txn.dispenseResult + "|" +
                        std::to_string(txn.pinFailEvents);
  return payload + "|" + toHex8(crc32(payload));
}

bool decodePendingLine(const std::string& line, PendingTxn& out) {
  size_t cut = line.rfind('|');
  if (cut == std::string::npos) return false;
  std::string payload = line.substr(0, cut);
  std::string crcText = line.substr(cut + 1);
  if (crcText != toHex8(crc32(payload))) return false;

  std::vector<std::string> f = split(payload, '|');
  if (f.size() != 7 && f.size() != 8) return false;
  int64_t price = 0;
  int64_t offlineTs = 0;
  int64_t slot = 0;
  if (!parseInt(f[2], price) || !parseInt(f[3], offlineTs) || !parseInt(f[4], slot) ||
      slot < std::numeric_limits<int32_t>::min() ||
      slot > std::numeric_limits<int32_t>::max()) return false;
  PendingTxn decoded;
  decoded.txnUuid = f[0];
  decoded.uid = f[1];
  decoded.price = price;
  decoded.offlineTs = offlineTs;
  decoded.slotNo = static_cast<int32_t>(slot);
  decoded.productId = f[5];
  decoded.dispenseResult = f[6];
  if (f.size() == 8) {
    int64_t pinFailEvents = 0;
    if (!parseInt(f[7], pinFailEvents) || pinFailEvents < 0 ||
        pinFailEvents > 3) return false;
    decoded.pinFailEvents = static_cast<uint32_t>(pinFailEvents);
  }
  if (!validPendingTxn(decoded)) return false;
  out = decoded;
  return true;
}

bool PendingQueue::enqueue(const PendingTxn& txn) {
  if (items_.size() >= maxLength_ || !validPendingTxn(txn)) return false;
  for (const auto& item : items_) {
    if (item.txnUuid == txn.txnUuid) return false;
  }
  items_.push_back(txn);
  return true;
}

bool PendingQueue::hasPinFailureEvents(const std::string& uid) const {
  return std::any_of(items_.begin(), items_.end(), [&](const PendingTxn& item) {
    return item.uid == uid && item.pinFailEvents > 0;
  });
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
  size_t corrupt = 0;
  std::vector<PendingTxn> recovered;
  recovered.reserve(std::min(lines.size(), maxLength_));
  for (const auto& line : lines) {
    PendingTxn txn;
    if (!decodePendingLine(line, txn)) {
      ++corrupt;
      continue;
    }
    if (recovered.size() >= maxLength_ ||
        std::any_of(recovered.begin(), recovered.end(),
                    [&](const PendingTxn& item) { return item.txnUuid == txn.txnUuid; })) {
      ++corrupt;
      continue;
    }
    recovered.push_back(std::move(txn));
  }
  items_ = std::move(recovered);
  return corrupt;
}

}  // namespace mgroup
