#include "mgroup_member_cache.h"

#include <algorithm>
#include <utility>

namespace mgroup {

CacheEntry* MemberCache::findMutable(const std::string& uid) {
  for (auto& entry : entries_) {
    if (entry.uid == uid) return &entry;
  }
  return nullptr;
}

bool MemberCache::upsert(const CacheEntry& entry) {
  if (CacheEntry* existing = findMutable(entry.uid)) {
    CacheEntry updated = entry;
    if (updated.pinVerifier == existing->pinVerifier && updated.pinSalt == existing->pinSalt) {
      updated.localFailCount = std::max(updated.localFailCount, existing->localFailCount);
    }
    *existing = std::move(updated);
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

}  // namespace mgroup
