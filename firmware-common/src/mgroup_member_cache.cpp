#include "mgroup_member_cache.h"

#include <algorithm>
#include <limits>

#include "mgroup_util.h"

namespace mgroup {

CacheEntry* MemberCache::findMutable(const std::string& uid) {
  for (auto& entry : entries_) {
    if (entry.uid == uid) return &entry;
  }
  return nullptr;
}

bool MemberCache::upsert(const CacheEntry& entry) {
  if (CacheEntry* existing = findMutable(entry.uid)) {
    const bool sameCredential =
        existing->pinVerifier == entry.pinVerifier && existing->pinSalt == entry.pinSalt;
    const uint32_t keptFails = sameCredential ? existing->localFailCount : entry.localFailCount;
    *existing = entry;
    existing->localFailCount = keptFails;
    return true;
  }
  if (entries_.size() >= kCapacity) return false;
  entries_.push_back(entry);
  return true;
}

bool MemberCache::remove(const std::string& uid) {
  auto it = std::find_if(entries_.begin(), entries_.end(),
                         [&](const CacheEntry& e) { return e.uid == uid; });
  if (it == entries_.end()) return false;
  entries_.erase(it);
  return true;
}

const CacheEntry* MemberCache::find(const std::string& uid) const {
  for (const auto& entry : entries_) {
    if (entry.uid == uid) return &entry;
  }
  return nullptr;
}

void MemberCache::invalidate(const std::vector<std::string>& uids, bool all) {
  if (all) {
    entries_.clear();
    return;
  }
  for (const auto& uid : uids) remove(uid);
}

bool MemberCache::recordPinFailure(const std::string& uid) {
  CacheEntry* entry = findMutable(uid);
  if (entry == nullptr) return false;
  entry->localFailCount += 1;
  return entry->localFailCount >= kLocalPinLimit;
}

void MemberCache::recordPinSuccess(const std::string& uid) {
  if (CacheEntry* entry = findMutable(uid)) entry->localFailCount = 0;
}

bool MemberCache::isPinLocked(const std::string& uid) const {
  const CacheEntry* entry = find(uid);
  return entry != nullptr && entry->localFailCount >= kLocalPinLimit;
}

void MemberCache::clear() {
  entries_.clear();
}

namespace {

// Escapes '\\', '|' and newline so a field can sit between '|' separators.
std::string escapeField(const std::string& in) {
  std::string out;
  for (char c : in) {
    if (c == '\\') {
      out += "\\\\";
    } else if (c == '|') {
      out += "\\p";
    } else if (c == '\n') {
      out += "\\n";
    } else {
      out.push_back(c);
    }
  }
  return out;
}

bool unescapeField(const std::string& in, std::string& out) {
  out.clear();
  for (size_t i = 0; i < in.size(); ++i) {
    if (in[i] != '\\') {
      out.push_back(in[i]);
      continue;
    }
    if (++i >= in.size()) return false;
    switch (in[i]) {
      case '\\': out.push_back('\\'); break;
      case 'p': out.push_back('|'); break;
      case 'n': out.push_back('\n'); break;
      default: return false;
    }
  }
  return true;
}

std::vector<std::string> splitOn(const std::string& s, char sep) {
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

bool parseUint64(const std::string& s, uint64_t& out) {
  if (s.empty()) return false;
  uint64_t value = 0;
  for (char c : s) {
    if (c < '0' || c > '9') return false;
    const uint64_t digit = static_cast<uint64_t>(c - '0');
    if (value > (std::numeric_limits<uint64_t>::max() - digit) / 10) return false;
    value = value * 10 + digit;
  }
  out = value;
  return true;
}

// Payload of a state line: "E|uid|memberCode|name|balance|snapshotTs|allowance|active|fails|version|verifier|salt"
// or "V|version". The line is payload + "|" + crc32 hex.
std::string withCrc(const std::string& payload) {
  return payload + "|" + toHex8(crc32(payload));
}

bool checkCrc(const std::string& line, std::string& payload) {
  const size_t bar = line.rfind('|');
  if (bar == std::string::npos) return false;
  payload = line.substr(0, bar);
  return line.substr(bar + 1) == toHex8(crc32(payload));
}

}  // namespace

size_t MemberCache::applyRemovals(const std::vector<CacheRemoval>& removals) {
  size_t removed = 0;
  for (const auto& removal : removals) {
    CacheEntry* entry = findMutable(removal.uid);
    if (entry == nullptr || entry->entryVersion > removal.entryVersion) continue;
    remove(removal.uid);
    ++removed;
  }
  return removed;
}

std::vector<std::string> MemberCache::serializeState() const {
  std::vector<std::string> lines;
  lines.push_back(withCrc("V|" + std::to_string(cacheVersion_)));
  for (const auto& e : entries_) {
    std::string payload = "E";
    const std::string fields[] = {
        escapeField(e.uid),
        escapeField(e.memberCode),
        escapeField(e.name),
        std::to_string(e.balanceSnapshot),
        std::to_string(e.snapshotTs),
        std::to_string(e.offlineAllowance),
        e.cardActive ? "1" : "0",
        std::to_string(e.localFailCount),
        std::to_string(e.entryVersion),
        escapeField(e.pinVerifier),
        escapeField(e.pinSalt),
    };
    for (const auto& f : fields) payload += "|" + f;
    lines.push_back(withCrc(payload));
  }
  return lines;
}

bool MemberCache::restoreState(const std::vector<std::string>& lines) {
  clear();
  setCacheVersion(0);
  if (lines.empty()) return false;

  std::vector<CacheEntry> restored;
  uint64_t version = 0;
  bool haveVersion = false;
  for (const auto& line : lines) {
    std::string payload;
    if (!checkCrc(line, payload)) return false;
    const auto f = splitOn(payload, '|');
    if (f[0] == "V" && f.size() == 2 && !haveVersion) {
      if (!parseUint64(f[1], version)) return false;
      haveVersion = true;
      continue;
    }
    if (f[0] != "E" || f.size() != 12 || !haveVersion) return false;
    CacheEntry e;
    int64_t balance = 0;
    int64_t snapshotTs = 0;
    int64_t allowance = 0;
    uint64_t fails = 0;
    if (!unescapeField(f[1], e.uid) || !unescapeField(f[2], e.memberCode) ||
        !unescapeField(f[3], e.name) || !parseInt64(f[4], balance) ||
        !parseInt64(f[5], snapshotTs) || !parseInt64(f[6], allowance) ||
        (f[7] != "0" && f[7] != "1") || !parseUint64(f[8], fails) ||
        !parseUint64(f[9], e.entryVersion) || !unescapeField(f[10], e.pinVerifier) ||
        !unescapeField(f[11], e.pinSalt) || fails > UINT32_MAX) {
      return false;
    }
    e.balanceSnapshot = balance;
    e.snapshotTs = snapshotTs;
    e.offlineAllowance = allowance;
    e.cardActive = f[7] == "1";
    e.localFailCount = static_cast<uint32_t>(fails);
    if (restored.size() >= kCapacity) return false;
    for (const auto& existing : restored) {
      if (existing.uid == e.uid) return false;
    }
    restored.push_back(e);
  }
  if (!haveVersion) return false;
  entries_ = restored;
  cacheVersion_ = version;
  return true;
}

}  // namespace mgroup
