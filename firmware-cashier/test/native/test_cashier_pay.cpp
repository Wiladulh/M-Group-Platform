// Host tests for the Cashier pay flow. Build: make -C firmware-cashier/test/native test
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <string>
#include <vector>

#include "cashier_pay.h"
#include "mgroup_pin_verifier.h"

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

// Scripted server: replies are consumed in order. An empty script means NoResponse.
struct FakeLink : ServerLink {
  std::deque<ServerReply> postReplies;
  std::deque<ServerReply> statusReplies;
  std::vector<std::string> postedTxn;
  std::vector<std::string> statusQueries;
  ServerReply postPayment(const PayInput& input) override {
    postedTxn.push_back(input.txnUuid);
    if (postReplies.empty()) return ServerReply{};
    ServerReply r = postReplies.front();
    postReplies.pop_front();
    return r;
  }
  ServerReply getTransaction(const std::string& txnUuid) override {
    statusQueries.push_back(txnUuid);
    if (statusReplies.empty()) return ServerReply{};
    ServerReply r = statusReplies.front();
    statusReplies.pop_front();
    return r;
  }
};

// Each postPayment call advances the clock by stepMs.
struct FakeClock : Clock {
  uint64_t ms = 0;
  uint64_t stepMs = 0;
  int64_t epoch = 1700000000;
  uint64_t nowMs() override {
    uint64_t current = ms;
    ms += stepMs;
    return current;
  }
  int64_t epochSeconds() override { return epoch; }
};

static ServerReply ok(int64_t balance) {
  ServerReply r;
  r.kind = ServerReply::Kind::Ok;
  r.balanceAfter = balance;
  return r;
}

static ServerReply err(const std::string& code, int attempts = -1) {
  ServerReply r;
  r.kind = ServerReply::Kind::Error;
  r.errorCode = code;
  r.attemptsLeft = attempts;
  return r;
}

static ServerReply statusOk(const std::string& status, int64_t balance) {
  ServerReply r;
  r.kind = ServerReply::Kind::Ok;
  r.status = status;
  r.balanceAfter = balance;
  return r;
}

static ServerReply notFound() {
  ServerReply r;
  r.kind = ServerReply::Kind::NotFound;
  return r;
}

static CacheEntry member(const std::string& uid, int64_t balance, int64_t allowance) {
  CacheEntry e;
  e.uid = uid;
  e.memberCode = "MG-" + uid;
  e.name = uid;
  e.balanceSnapshot = balance;
  e.offlineAllowance = allowance;
  e.cardActive = true;
  // Dummy verifier data: the fake PIN check decides correctness, the cache only has to hold data.
  e.pinVerifier = "fake-verifier";
  e.pinSalt = "fake-salt";
  return e;
}

struct Fixture {
  FakeLink link;
  FakeClock clock;
  MemberCache cache;
  PendingQueue queue{500};
  OfflineSettings settings;
  Fixture() { settings.lastSuccessfulSync = clock.epoch - 60; }  // synced one minute ago
  bool pinIsRight = true;
  bool persistOk = true;
  int persistCalls = 0;
  CashierPay::PinVerifier verifier() {
    return [this](const std::string&, const std::string& pin) {
      return pinIsRight && pin == "4821";
    };
  }
  CashierPay make() {
    return CashierPay(link, clock, cache, queue, settings, verifier(), "CSH-001", 7,
                      [this](const PendingQueue&) { ++persistCalls; return persistOk; });
  }
};

static PayInput request(const std::string& uid, int64_t amount, const std::string& pin = "4821") {
  PayInput in;
  in.txnUuid = "CSH-001-7-1-a1b2c3d4";
  in.uid = uid;
  in.pin = pin;
  in.amount = amount;
  in.ts = 1700000000;
  return in;
}

static void testOnlineSuccessUpdatesCache() {
  Fixture f;
  CacheEntry cached = member("UID1", 10000, 5000);
  cached.localFailCount = 2;
  f.cache.upsert(cached);
  f.link.postReplies = {ok(7000)};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000));
  CHECK(r.outcome == PayResult::Outcome::Completed);
  CHECK(r.balanceAfter == 7000);
  CHECK(f.cache.find("UID1")->balanceSnapshot == 7000);
  CHECK(f.cache.find("UID1")->localFailCount == 0);
  CHECK(f.queue.size() == 0);
}

static void testDefinitiveDeclineQueuesNothing() {
  Fixture f;
  f.cache.upsert(member("UID1", 10000, 5000));
  f.link.postReplies = {err("INSUFFICIENT_BALANCE")};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000));
  CHECK(r.outcome == PayResult::Outcome::Declined);
  CHECK(r.code == "INSUFFICIENT_BALANCE");
  CHECK(f.link.postedTxn.size() == 1);
  CHECK(f.link.statusQueries.empty());
  CHECK(f.queue.size() == 0);
}

static void testInvalidPinReportsAttemptsLeft() {
  Fixture f;
  f.link.postReplies = {err("INVALID_PIN", 2)};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000, "0000"));
  CHECK(r.outcome == PayResult::Outcome::Declined);
  CHECK(r.code == "INVALID_PIN");
  CHECK(r.attemptsLeft == 2);
}

static void testRetriesReuseTxnUuidThenStatusConfirms() {
  Fixture f;
  f.cache.upsert(member("UID1", 10000, 5000));
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};  // three timeouts
  f.link.statusReplies = {statusOk("COMPLETED", 7000)};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000));
  CHECK(r.outcome == PayResult::Outcome::Completed);
  CHECK(f.link.postedTxn.size() == 3);
  for (const auto& id : f.link.postedTxn) CHECK(id == "CSH-001-7-1-a1b2c3d4");
  CHECK(f.link.statusQueries.size() == 1);
  CHECK(f.queue.size() == 0);  // confirmed by server, so nothing goes to the offline queue
}

static void testRetryWindowStopsAfterFifteenSeconds() {
  Fixture f;
  f.clock.stepMs = 8000;  // attempt 1 at 0 s, attempt 2 at 8 s, attempt 3 would start at 16 s
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {statusOk("REVERSED", 0)};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000));
  CHECK(f.link.postedTxn.size() == 2);
  CHECK(r.outcome == PayResult::Outcome::Declined);
}

static void testUnknownStatusOfflineAllowedQueuesPayment() {
  Fixture f;
  f.cache.upsert(member("UID1", 10000, 5000));
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {ServerReply{}};  // status also unreachable
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000));
  CHECK(r.outcome == PayResult::Outcome::OfflineCompleted);
  CHECK(f.queue.size() == 1);
  CHECK(f.persistCalls == 1);
  // Guard the index: reading items()[0] on an empty queue is undefined behaviour.
  CHECK(f.queue.size() >= 1 && f.queue.items()[0].txnUuid == "CSH-001-7-1-a1b2c3d4");
  CHECK(r.balanceAfter == 7000);
}

static void testOfflinePaymentRequiresDurablePersistence() {
  Fixture f;
  f.cache.upsert(member("UID1", 10000, 5000));
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {notFound()};
  f.persistOk = false;
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000));
  CHECK(r.outcome == PayResult::Outcome::StatusUnknown);
  CHECK(r.message == "PENYIMPANAN GAGAL, transaksi belum dikonfirmasi");
  CHECK(f.queue.size() == 1);
  CHECK(f.persistCalls == 1);
}

static void testNotFoundOfflineRejectedWhenOverMax() {
  Fixture f;
  f.cache.upsert(member("UID1", 100000, 80000));
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {notFound()};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 45000));  // above offline_txn_max 30000
  CHECK(r.outcome == PayResult::Outcome::OfflineRejected);
  CHECK(r.code == "Nominal > batas offline");
  CHECK(f.queue.size() == 0);
}

static void testStatusUnknownShowsTxnForAdmin() {
  Fixture f;
  f.cache.upsert(member("UID1", 100000, 80000));
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {ServerReply{}};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 45000));  // offline not allowed, status unknown
  CHECK(r.outcome == PayResult::Outcome::StatusUnknown);
  CHECK(r.message == "STATUS TIDAK PASTI, hubungi admin");
  CHECK(r.txnUuid == "CSH-001-7-1-a1b2c3d4");
}

static void testOfflineWrongPinLocksAfterThree() {
  Fixture f;
  f.cache.upsert(member("UID1", 10000, 5000));
  f.pinIsRight = false;
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}, ServerReply{}, ServerReply{},
                        ServerReply{}, ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  CashierPay pay = f.make();
  for (int i = 0; i < 3; ++i) {
    PayResult r = pay.pay(request("UID1", 1000, "0000"));
    CHECK(r.outcome == PayResult::Outcome::StatusUnknown);
  }
  CHECK(f.cache.isPinLocked("UID1"));
  f.pinIsRight = true;
  PayResult locked = pay.pay(request("UID1", 1000, "4821"));
  CHECK(locked.code == "PIN terkunci, hubungi admin");
  CHECK(f.queue.size() == 0);
}

static void testOfflineRejectsInactiveCard() {
  Fixture f;
  CacheEntry e = member("UID1", 10000, 5000);
  e.cardActive = false;
  f.cache.upsert(e);
  f.link.postReplies = {ServerReply{}, ServerReply{}, ServerReply{}};
  f.link.statusReplies = {notFound()};
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 1000));
  CHECK(r.outcome == PayResult::Outcome::OfflineRejected);
  CHECK(r.code == "Kartu tidak aktif");
}

static void testOfflineRefusedWithoutVerifier() {
  // Spec 10.1: a cached card with no verifier must not pass an offline PIN check, even when the
  // injected verifier would say yes. Such an attempt is not counted as a wrong PIN either.
  Fixture f;
  CacheEntry e = member("UID1", 10000, 5000);
  e.pinVerifier.clear();
  f.cache.upsert(e);
  f.pinIsRight = true;
  CashierPay pay = f.make();
  PayResult r = pay.pay(request("UID1", 3000, "4821"));
  CHECK(r.outcome != PayResult::Outcome::OfflineCompleted);
  CHECK(f.queue.size() == 0);
  CHECK(f.cache.find("UID1")->localFailCount == 0);
}

static void testOfflineWithRealVerifier() {
  // The verifier is the one the device will ship: PIN 4610 against the server's stored
  // verifier (salt 00..0f, expected verifier from server/app/security/offline_pin.py).
  Fixture f;
  CacheEntry e = member("UID1", 10000, 5000);
  e.pinSalt = "000102030405060708090a0b0c0d0e0f";
  e.pinVerifier = "533314102562c3cbd28614139587086794b7a9e4871ecdd4309ff6c212794583";
  f.cache.upsert(e);
  f.link.postReplies = {};  // server unreachable: the offline path decides
  CashierPay::PinVerifier real = [&f](const std::string& uid, const std::string& pin) {
    return verifyCachedPin(f.cache, uid, pin);
  };
  CashierPay pay(f.link, f.clock, f.cache, f.queue, f.settings, real, "CSH-001", 7,
                 [&f](const PendingQueue&) { ++f.persistCalls; return f.persistOk; });
  PayResult right = pay.pay(request("UID1", 3000, "4610"));
  CHECK(right.outcome == PayResult::Outcome::OfflineCompleted);
  CHECK(f.queue.size() == 1);

  CashierPay::PinVerifier wrongCheck = real;
  CashierPay wrongPay(f.link, f.clock, f.cache, f.queue, f.settings, wrongCheck, "CSH-001", 7,
                      [&f](const PendingQueue&) { ++f.persistCalls; return f.persistOk; });
  PayResult wrong = wrongPay.pay(request("UID1", 3000, "0000"));
  CHECK(wrong.outcome != PayResult::Outcome::OfflineCompleted);
  CHECK(f.cache.find("UID1")->localFailCount == 1);
}

int main() {
  testOfflineRefusedWithoutVerifier();
  testOfflineWithRealVerifier();
  testOnlineSuccessUpdatesCache();
  testDefinitiveDeclineQueuesNothing();
  testInvalidPinReportsAttemptsLeft();
  testRetriesReuseTxnUuidThenStatusConfirms();
  testRetryWindowStopsAfterFifteenSeconds();
  testUnknownStatusOfflineAllowedQueuesPayment();
  testOfflinePaymentRequiresDurablePersistence();
  testNotFoundOfflineRejectedWhenOverMax();
  testStatusUnknownShowsTxnForAdmin();
  testOfflineWrongPinLocksAfterThree();
  testOfflineRejectsInactiveCard();
  std::printf("%d checks, %d failures\n", checks, failures);
  return failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
