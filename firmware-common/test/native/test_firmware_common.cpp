// Host tests for firmware-common. Build and run with: make -C firmware-common/test/native
#include <cstdio>
#include <limits>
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
  c.spentLocal = std::numeric_limits<int64_t>::max();
  c.price = 1;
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

  CacheEntry card = entry("CARD");
  card.pinVerifier = "same-verifier";
  card.pinSalt = "same-salt";
  cache.upsert(card);
  CHECK(!cache.isPinLocked("CARD"));
  CHECK(!cache.recordPinFailure("CARD"));
  CHECK(!cache.recordPinFailure("CARD"));
  CacheEntry delta = card;
  delta.balanceSnapshot += 1000;
  delta.localFailCount = 0;  // Server cache deltas always carry zero here.
  CHECK(cache.upsert(delta));
  CHECK(cache.find("CARD")->localFailCount == 2);  // Same credentials preserve local lock state.
  CHECK(cache.recordPinFailure("CARD"));  // Third consecutive failure locks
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

  PendingQueue duplicateRecovery(3);
  CHECK(duplicateRecovery.load({lines[0], lines[0], lines[1]}) == 1);
  CHECK(duplicateRecovery.size() == 2);

  PendingQueue boundedRecovery(1);
  CHECK(boundedRecovery.load(lines) == 2);
  CHECK(boundedRecovery.size() == 1);

  PendingTxn invalid = txn("CSH-001-1-9-eeeeeeee", "UID9", 0);
  CHECK(duplicateRecovery.load({encodePendingLine(invalid)}) == 1);
  CHECK(duplicateRecovery.size() == 0);

  CHECK(after.ack("CSH-001-1-1-aaaaaaaa"));
  CHECK(!after.ack("CSH-001-1-1-aaaaaaaa"));
  CHECK(after.size() == 0);
}

int main() {
  testMac();
  testUtil();
  testOfflinePolicy();
  testMemberCache();
  testPendingQueue();
  std::printf("%d checks, %d failures\n", checks, failures);
  return failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
