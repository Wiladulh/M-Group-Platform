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
  bool cardActive = false;
  uint32_t localFailCount = 0;
  uint64_t entryVersion = 0;
  // Spec 10.1: PBKDF2 verifier and salt as hex. Empty when the card has none, and then offline
  // PIN checks for this UID are refused.
  std::string pinVerifier;
  std::string pinSalt;
};

// Tombstone from a server delta (spec 10.1, audit finding 3): delete this UID unless the cached
// entry is newer than the tombstone.
struct CacheRemoval {
  std::string uid;
  uint64_t entryVersion = 0;
};

class MemberCache {
 public:
  // Spec 10.1: at most 100 members per unit.
  static constexpr size_t kCapacity = 100;
  // Spec 10.2 rule 3: 3 consecutive wrong PINs lock the entry locally.
  static constexpr uint32_t kLocalPinLimit = 3;

  // Adds or replaces an entry. Returns false when the cache is full and the UID is new.
  // An existing entry keeps its localFailCount, so a delta cannot reset a local PIN lock. The
  // count restarts only when the PIN verifier or salt changes, because the lock was for the old PIN.
  bool upsert(const CacheEntry& entry);
  bool remove(const std::string& uid);
  const CacheEntry* find(const std::string& uid) const;

  // Applies WS cache.invalidate: removes the listed UIDs, or everything when all is true.
  void invalidate(const std::vector<std::string>& uids, bool all);

  // Applies delta tombstones. Idempotent: an absent UID is a no-op, and a cached entry whose
  // entryVersion is newer than the tombstone is kept. Returns how many entries were removed.
  size_t applyRemovals(const std::vector<CacheRemoval>& removals);

  // Persistence for the log. The version and all entries go into one set of lines, so a reboot
  // never restores a version without its entries. Each line carries a CRC-32.
  std::vector<std::string> serializeState() const;
  // Replaces the whole cache. Any bad line rejects the state: the cache is cleared and the
  // version is 0, so the next GET asks for a full snapshot (since=0). Returns false on rejection.
  bool restoreState(const std::vector<std::string>& lines);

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
