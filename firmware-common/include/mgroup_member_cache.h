#pragma once
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace mgroup {

// Spec 10.1: one cache entry per member card on this unit. No NIK and no phone are stored.
struct CacheEntry {
  std::string uid;
  std::string memberCode;
  std::string name;
  int64_t balanceSnapshot = 0;
  int64_t snapshotTs = 0;
  int64_t offlineAllowance = 0;
  std::string pinVerifier;
  std::string pinSalt;
  bool cardActive = false;
  uint32_t localFailCount = 0;
  uint32_t serverFailCount = 0;
  uint32_t pendingPinFailEvents = 0;
  uint64_t entryVersion = 0;
};

class MemberCache {
 public:
  // Spec 10.1: at most 100 members per unit.
  static constexpr size_t kCapacity = 100;
  // Spec 10.2 rule 3: 3 consecutive wrong PINs lock the entry locally.
  static constexpr uint32_t kLocalPinLimit = 3;

  // Adds or replaces an entry. Returns false when the cache is full and the UID is new.
  bool upsert(const CacheEntry& entry);
  bool remove(const std::string& uid);
  const CacheEntry* find(const std::string& uid) const;

  // Applies WS cache.invalidate: removes the listed UIDs, or everything when all is true.
  void invalidate(const std::vector<std::string>& uids, bool all);

  // PIN bookkeeping. recordPinFailure returns true when this failure locks the entry.
  bool recordPinFailure(const std::string& uid);
  void recordPinSuccess(const std::string& uid);
  bool isPinLocked(const std::string& uid) const;

  size_t size() const { return entries_.size(); }
  const std::vector<CacheEntry>& entries() const { return entries_; }
  uint64_t cacheVersion() const { return cacheVersion_; }
  void setCacheVersion(uint64_t version) { cacheVersion_ = version; }
  void clear();

 private:
  CacheEntry* findMutable(const std::string& uid);
  std::vector<CacheEntry> entries_;
  uint64_t cacheVersion_ = 0;
};

}  // namespace mgroup
