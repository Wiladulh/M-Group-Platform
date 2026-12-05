// Host tests for firmware-common. Build and run with: make -C firmware-common/test/native
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

#include "mgroup_member_cache.h"
#include "mgroup_offline_policy.h"
#include "mgroup_pending_queue.h"
#include "mgroup_util.h"

using namespace mgroup;

static int failures = 0;
static int checks = 0;

#define CHECK(cond)                                                       \
  do {                                                                    \
    ++checks;                                                             \
    if (!(cond)) {                                                        \
      ++failures;                                                         \
      std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    }                                                                     \
  } while (0)

static void testMac() {
  CHECK(normalizeMac("aa:bb:cc:dd:ee:01") == "AA:BB:CC:DD:EE:01");
  CHECK(normalizeMac(" AA:BB:CC:DD:EE:01 ") == "AA:BB:CC:DD:EE:01");
  CHECK(normalizeMac("AA-BB-CC-DD-EE-01").empty());
  CHECK(normalizeMac("AA:BB:CC:DD:EE").empty());
  CHECK(normalizeMac("GG:BB:CC:DD:EE:01").empty());
}

static void testUtil() {
  CHECK(makeTxnUuid("CSH-001", 3, 17, "a1b2c3d4") == "CSH-001-3-17-a1b2c3d4");
  CHECK(toHex8(0xCBF43926u) == "cbf43926");
  CHECK(crc32("123456789") == 0xCBF43926u);  // standard CRC-32 check value
}

static OfflineContext goodContext() {
  OfflineContext c;
  c.offlineEnabled = true;
  c.clockValid = true;
  c.cached = true;
  c.cardActive = true;
  c.pinLocked = false;
  c.pinOk = true;
  c.price = 5000;
  c.offlineTxnMax = 30000;
  c.spentLocal = 0;
  c.allowance = 50000;
  c.syncAgeSeconds = 3600;
  c.maxWindowSeconds = 24 * 3600;
  c.queueLength = 10;
  c.queueMax = 500;
  return c;
}

static void testOfflinePolicy() {
  CHECK(evaluateOfflinePay(goodContext()) == OfflineDecision::Ok);

  OfflineContext c = goodContext();
  c.offlineEnabled = false;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::OfflineDisabled);

  c = goodContext();
  c.clockValid = false;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::ClockInvalid);

  c = goodContext();
  c.cached = false;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::NotCached);

  c = goodContext();
  c.cardActive = false;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::CardInactive);

  c = goodContext();
  c.pinLocked = true;
  c.pinOk = false;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::PinLocked);

  c = goodContext();
  c.pinOk = false;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::PinWrong);

  c = goodContext();
  c.price = 30001;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::OverTxnMax);

  c = goodContext();
  c.price = 30000;
  c.spentLocal = 20000;
  c.allowance = 50000;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::Ok);  // 20000 + 30000 equals the allowance
  c.spentLocal = 20001;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::OverAllowance);

  c = goodContext();
  c.syncAgeSeconds = 24 * 3600 + 1;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::WindowExpired);

  c = goodContext();
  c.queueLength = 500;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::QueueFull);

  // Rule order: a PIN failure is reported before the amount limit.
  c = goodContext();
  c.pinOk = false;
  c.price = 99999;
  CHECK(evaluateOfflinePay(c) == OfflineDecision::PinWrong);

  CHECK(std::string(offlineDecisionMessage(OfflineDecision::OverTxnMax)) == "Nominal > batas offline");
  CHECK(std::string(offlineDecisionMessage(OfflineDecision::OverAllowance)) ==
        "Saldo/limit offline tidak cukup");
  CHECK(std::string(offlineDecisionMessage(OfflineDecision::WindowExpired)) ==
        "Mode offline kedaluwarsa");
}

static CacheEntry entry(const std::string& uid) {
  CacheEntry e;
  e.uid = uid;
  e.memberCode = "MG-" + uid;
  e.name = "Member " + uid;
  e.balanceSnapshot = 10000;
  e.offlineAllowance = 5000;
  e.cardActive = true;
  return e;
}

static void testMemberCache() {
  MemberCache cache;
  for (size_t i = 0; i < MemberCache::kCapacity; ++i) {
    CHECK(cache.upsert(entry("UID" + std::to_string(i))));
  }
  CHECK(cache.size() == 100);
  CHECK(!cache.upsert(entry("EXTRA")));  // 101st new member is refused
  CHECK(cache.upsert(entry("UID0")));    // updating an existing member still works
  CHECK(cache.size() == 100);

  cache.invalidate({"UID1", "UID2"}, false);
  CHECK(cache.size() == 98);
  CHECK(cache.find("UID1") == nullptr);
  cache.invalidate({}, true);
  CHECK(cache.size() == 0);

  cache.upsert(entry("CARD"));
  CHECK(!cache.isPinLocked("CARD"));
  CHECK(!cache.recordPinFailure("CARD"));
  CHECK(!cache.recordPinFailure("CARD"));
  CHECK(cache.recordPinFailure("CARD"));  // third consecutive failure locks
  CHECK(cache.isPinLocked("CARD"));
  cache.recordPinSuccess("CARD");  // a success resets the counter
  CHECK(!cache.isPinLocked("CARD"));
  CHECK(!cache.recordPinFailure("UNKNOWN"));
}

static PendingTxn txn(const std::string& id, const std::string& uid, int64_t price) {
  PendingTxn t;
  t.txnUuid = id;
  t.uid = uid;
  t.price = price;
  t.offlineTs = 1700000000;
  t.slotNo = 2;
  t.productId = "PRD-0001";
  t.dispenseResult = "ok";
  return t;
}

static void testPendingQueue() {
  PendingQueue q(3);
  CHECK(q.enqueue(txn("CSH-001-1-1-aaaaaaaa", "UID1", 5000)));
  CHECK(!q.enqueue(txn("CSH-001-1-1-aaaaaaaa", "UID1", 5000)));  // duplicate txn_uuid
  CHECK(q.enqueue(txn("CSH-001-1-2-bbbbbbbb", "UID1", 7000)));
  CHECK(q.enqueue(txn("CSH-001-1-3-cccccccc", "UID2", 1000)));
  CHECK(!q.enqueue(txn("CSH-001-1-4-dddddddd", "UID2", 1000)));  // full
  CHECK(q.spentLocal("UID1") == 12000);
  CHECK(q.spentLocal("UID2") == 1000);

  PendingTxn bad = txn("x|y", "UID1", 1);
  PendingQueue q2(10);
  CHECK(!q2.enqueue(bad));  // '|' would corrupt the line format

  // Round trip through the log format.
  std::vector<std::string> lines = q.serialize();
  CHECK(lines.size() == 3);
  PendingQueue restored(3);
  CHECK(restored.load(lines) == 0);
  CHECK(restored.size() == 3);
  CHECK(restored.items()[0].productId == "PRD-0001");
  CHECK(restored.items()[1].price == 7000);

  // Corrupt line (CRC mismatch) is skipped and counted.
  std::vector<std::string> damaged = lines;
  damaged[1][0] = 'Z';
  PendingQueue after(10);
  CHECK(after.load(damaged) == 1);
  CHECK(after.size() == 2);
  CHECK(after.spentLocal("UID1") == 5000);

  // Garbage line is also counted as corrupt.
  CHECK(after.load({"not-a-line", lines[0]}) == 1);

  CHECK(after.ack("CSH-001-1-1-aaaaaaaa"));
  CHECK(!after.ack("CSH-001-1-1-aaaaaaaa"));
  CHECK(after.size() == 0);
}

// Builds a line whose CRC is valid, so only the semantic/range checks can reject it.
static std::string lineWithPayload(const std::string& payload) {
  return payload + "|" + toHex8(crc32(payload));
}

static void testPendingQueueValidation() {
  // load() honours maxLength_ and rejects duplicate txn_uuid.
  std::vector<std::string> three = {encodePendingLine(txn("v-1", "UID1", 100)),
                                    encodePendingLine(txn("v-2", "UID1", 100)),
                                    encodePendingLine(txn("v-3", "UID1", 100))};
  PendingQueue capped(2);
  CHECK(capped.load(three) == 1);
  CHECK(capped.size() == 2);

  PendingQueue dup(10);
  CHECK(dup.load({three[0], three[0]}) == 1);
  CHECK(dup.size() == 1);

  // Each invalid record has a valid CRC but breaks a semantic rule.
  PendingTxn badPrice = txn("v-4", "UID1", 0);
  PendingTxn negativePrice = txn("v-5", "UID1", -5);
  PendingTxn negativeTs = txn("v-6", "UID1", 100);
  negativeTs.offlineTs = -1;
  PendingTxn slotTooHigh = txn("v-7", "UID1", 100);
  slotTooHigh.slotNo = 17;
  PendingTxn slotNegative = txn("v-8", "UID1", 100);
  slotNegative.slotNo = -1;
  PendingTxn emptyUid = txn("v-9", "", 100);
  PendingTxn emptyUuid = txn("", "UID1", 100);
  std::vector<std::string> invalid = {
      encodePendingLine(badPrice),     encodePendingLine(negativePrice),
      encodePendingLine(negativeTs),   encodePendingLine(slotTooHigh),
      encodePendingLine(slotNegative), encodePendingLine(emptyUid),
      encodePendingLine(emptyUuid)};
  PendingQueue strict(10);
  CHECK(strict.load(invalid) == invalid.size());
  CHECK(strict.size() == 0);

  // enqueue() applies the same semantic rules.
  PendingQueue q(10);
  CHECK(!q.enqueue(badPrice));
  CHECK(!q.enqueue(slotTooHigh));
  CHECK(!q.enqueue(emptyUid));
  CHECK(q.size() == 0);

  // Numeric overflow is rejected without undefined behaviour.
  PendingTxn decoded;
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|9223372036854775808|1|0|PRD|ok"), decoded));
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|-9223372036854775809|1|0|PRD|ok"), decoded));
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|100|99999999999999999999|0|PRD|ok"), decoded));
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|100|1|99999999999|PRD|ok"), decoded));
  CHECK(decodePendingLine(lineWithPayload("tx|UID1|9223372036854775807|1|0|PRD|ok"), decoded));
  CHECK(decoded.price == 9223372036854775807LL);
  CHECK(decodePendingLine(lineWithPayload("tx|UID1|-9223372036854775808|1|0|PRD|ok"), decoded));
  CHECK(decoded.price == -9223372036854775807LL - 1);

  PendingQueue overflow(10);
  CHECK(overflow.load({lineWithPayload("tx|UID1|9223372036854775808|1|0|PRD|ok")}) == 1);
  CHECK(overflow.size() == 0);

  // Valid queues still round-trip unchanged.
  PendingQueue good(10);
  CHECK(good.enqueue(txn("g-1", "UID1", 5000)));
  CHECK(good.enqueue(txn("g-2", "UID2", 7000)));
  PendingQueue reloaded(10);
  CHECK(reloaded.load(good.serialize()) == 0);
  CHECK(reloaded.size() == 2);
  CHECK(reloaded.spentLocal("UID1") == 5000);
}

static void testCacheTombstones() {
  MemberCache cache;
  CacheEntry a = entry("A");
  a.entryVersion = 5;
  CacheEntry b = entry("B");
  b.entryVersion = 7;
  CacheEntry c = entry("C");
  c.entryVersion = 9;
  CHECK(cache.upsert(a));
  CHECK(cache.upsert(b));
  CHECK(cache.upsert(c));

  // A: tombstone version equals the entry version, so it is removed.
  // B: the entry is newer than its tombstone (7 > 6), so it is kept.
  // X: not cached, so it is a no-op.
  const std::vector<CacheRemoval> tombstones = {{"A", 5}, {"B", 6}, {"X", 9}};
  CHECK(cache.applyRemovals(tombstones) == 1);
  CHECK(cache.find("A") == nullptr);
  CHECK(cache.find("B") != nullptr);
  CHECK(cache.size() == 2);

  // Idempotent: a repeated delta changes nothing.
  CHECK(cache.applyRemovals(tombstones) == 0);
  CHECK(cache.size() == 2);

  CHECK(cache.applyRemovals({{"C", 100}}) == 1);
  CHECK(cache.find("C") == nullptr);
  CHECK(cache.size() == 1);
}

static void testCacheStateRoundTrip() {
  MemberCache source;
  CacheEntry e = entry("UID-R");
  e.name = "Ani|Budi\\x\nC";  // separator, backslash and newline inside a field
  e.balanceSnapshot = -5;
  e.snapshotTs = 1700000000;
  e.offlineAllowance = 5000;
  e.cardActive = false;
  e.localFailCount = 2;
  e.entryVersion = 42;
  e.pinVerifier = "ab12cd34";
  e.pinSalt = "0123456789abcdef";
  CHECK(source.upsert(e));
  CHECK(source.upsert(entry("UID-2")));
  source.setCacheVersion(42);

  const auto lines = source.serializeState();
  CHECK(lines.size() == 3);  // version line plus one line per entry

  MemberCache restored;
  CHECK(restored.restoreState(lines));
  CHECK(restored.cacheVersion() == 42);
  CHECK(restored.size() == 2);
  const CacheEntry* r = restored.find("UID-R");
  CHECK(r != nullptr);
  if (r != nullptr) {
    CHECK(r->name == e.name);
    CHECK(r->memberCode == e.memberCode);
    CHECK(r->balanceSnapshot == -5);
    CHECK(r->snapshotTs == 1700000000);
    CHECK(r->offlineAllowance == 5000);
    CHECK(!r->cardActive);
    CHECK(r->localFailCount == 2);
    CHECK(r->entryVersion == 42);
    CHECK(r->pinVerifier == "ab12cd34");
    CHECK(r->pinSalt == "0123456789abcdef");
  }

  // A flipped byte fails the CRC: the state is rejected and the cache starts empty at version 0,
  // so the next GET asks for a full snapshot.
  auto corrupt = lines;
  corrupt[1][2] = 'V';
  MemberCache broken;
  broken.upsert(entry("STALE"));
  broken.setCacheVersion(99);
  CHECK(!broken.restoreState(corrupt));
  CHECK(broken.size() == 0);
  CHECK(broken.cacheVersion() == 0);

  // Entries without the version line are rejected.
  const std::vector<std::string> noVersion(lines.begin() + 1, lines.end());
  CHECK(!broken.restoreState(noVersion));
  CHECK(broken.size() == 0);
  CHECK(broken.cacheVersion() == 0);

  CHECK(!broken.restoreState({}));
  CHECK(broken.cacheVersion() == 0);
}

static void testCacheUpsertKeepsLocalPinLock() {
  MemberCache cache;
  CacheEntry e = entry("LOCK");
  e.pinVerifier = "verifier-1";
  e.pinSalt = "salt-1";
  CHECK(cache.upsert(e));
  CHECK(!cache.recordPinFailure("LOCK"));
  CHECK(!cache.recordPinFailure("LOCK"));
  CHECK(cache.recordPinFailure("LOCK"));
  CHECK(cache.isPinLocked("LOCK"));

  // A delta for the same card carries localFailCount 0 and must not clear the lock.
  CHECK(cache.upsert(e));
  CHECK(cache.isPinLocked("LOCK"));

  // A new PIN verifier means the lock applied to the old PIN, so the count restarts.
  CacheEntry rotated = e;
  rotated.pinVerifier = "verifier-2";
  CHECK(cache.upsert(rotated));
  CHECK(!cache.isPinLocked("LOCK"));
  CHECK(cache.find("LOCK")->pinVerifier == "verifier-2");
}

int main() {
  testMac();
  testUtil();
  testOfflinePolicy();
  testMemberCache();
  testPendingQueue();
  testPendingQueueValidation();
  testCacheTombstones();
  testCacheStateRoundTrip();
  testCacheUpsertKeepsLocalPinLock();
  std::printf("%d checks, %d failures\n", checks, failures);
  return failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
