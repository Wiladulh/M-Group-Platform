#include "mgroup_member_cache.h"

#include <algorithm>
#include <limits>

namespace mgroup {

CacheEntry* MemberCache::findMutable(const std::string& uid) {
  for (auto& entry : entries_) {
    if (entry.uid == uid) return &entry;
  }
  return nullptr;
}

bool MemberCache::upsert(const CacheEntry& entry) {
  if (CacheEntry* existing = findMutable(entry.uid)) {
    *existing = entry;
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
  if (entry->localFailCount < std::numeric_limits<uint32_t>::max()) ++entry->localFailCount;
  if (entry->pendingPinFailEvents < UINT32_MAX) ++entry->pendingPinFailEvents;
  return entry->localFailCount >= kLocalPinLimit;
}

void MemberCache::recordPinSuccess(const std::string& uid) {
  if (CacheEntry* entry = findMutable(uid)) entry->localFailCount = entry->serverFailCount;
}

bool MemberCache::isPinLocked(const std::string& uid) const {
  const CacheEntry* entry = find(uid);
  return entry != nullptr && entry->localFailCount >= kLocalPinLimit;
}

void MemberCache::clear() {
  entries_.clear();
}

}  // namespace mgroup
