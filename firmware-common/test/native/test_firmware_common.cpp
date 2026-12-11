// Host tests for firmware-common. Build and run with: make -C firmware-common/test/native
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <string>
#include <vector>

#include "mgroup_credentials.h"
#include "mgroup_setup_code.h"
#include "mgroup_member_cache.h"
#include "mgroup_pin_verifier.h"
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

  // Numeric parsing accepts the complete int64 range and rejects overflow.
  int64_t parsed = 0;
  CHECK(!parseInt64("9223372036854775808", parsed));
  CHECK(!parseInt64("-9223372036854775809", parsed));
  CHECK(parseInt64("9223372036854775807", parsed));
  CHECK(parsed == 9223372036854775807LL);
  CHECK(parseInt64("-9223372036854775808", parsed));
  CHECK(parsed == -9223372036854775807LL - 1);

  // Queue decoding additionally enforces financial transaction semantics.
  PendingTxn decoded;
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|9223372036854775808|1|0||ok"), decoded));
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|-9223372036854775809|1|0||ok"), decoded));
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|100|99999999999999999999|0||ok"), decoded));
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|100|1|99999999999|PRD|ok"), decoded));
  CHECK(decodePendingLine(lineWithPayload("tx|UID1|9223372036854775807|1|0||ok"), decoded));
  CHECK(decoded.price == 9223372036854775807LL);
  CHECK(!decodePendingLine(lineWithPayload("tx|UID1|-9223372036854775808|1|0||ok"), decoded));

  PendingQueue overflow(10);
  CHECK(overflow.load({lineWithPayload("tx|UID1|9223372036854775808|1|0||ok")}) == 1);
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

static std::string toHexString(const std::vector<uint8_t>& bytes) {
  static const char* digits = "0123456789abcdef";
  std::string out;
  for (uint8_t b : bytes) {
    out.push_back(digits[b >> 4]);
    out.push_back(digits[b & 0x0f]);
  }
  return out;
}

static std::vector<uint8_t> bytesOf(const std::string& text) {
  return std::vector<uint8_t>(text.begin(), text.end());
}

static void testSha256Vectors() {
  // FIPS 180-4 vectors, including the two-block case that exercises padding.
  CHECK(toHexString(sha256(bytesOf("abc"))) ==
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  CHECK(toHexString(sha256({})) ==
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  CHECK(toHexString(sha256(bytesOf(
            "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"))) ==
        "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
}

static void testHmacAndPbkdf2Vectors() {
  // RFC 4231-style HMAC check and the RFC 7914 PBKDF2-HMAC-SHA256 vector.
  CHECK(toHexString(hmacSha256(bytesOf("key"),
                               bytesOf("The quick brown fox jumps over the lazy dog"))) ==
        "f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8");
  CHECK(toHexString(pbkdf2HmacSha256("passwd", bytesOf("salt"), 1, 64)) ==
        "55ac046e56e3089fec1691c22544b605f94185216dde0465e68b9d57c20dacbc"
        "49ca9cccf179b645991664b39d77ef317c71b845b1e30bd509112041d3a19783");
  CHECK(pbkdf2HmacSha256("pin", bytesOf("salt"), 0, 32).empty());
}

static void testOfflinePinMatchesServer() {
  // Expected verifier is the output of server/app/security/offline_pin.py for PIN 4610 and the
  // salt 00..0f (hashlib.pbkdf2_hmac, 20000 iterations, 32 bytes).
  const std::string salt = "000102030405060708090a0b0c0d0e0f";
  const std::string verifier = "533314102562c3cbd28614139587086794b7a9e4871ecdd4309ff6c212794583";

  CacheEntry e = entry("OFFLINE-1");
  e.pinSalt = salt;
  e.pinVerifier = verifier;
  CHECK(verifyOfflinePin(e, "4610"));
  CHECK(!verifyOfflinePin(e, "4611"));
  CHECK(!verifyOfflinePin(e, ""));

  // A card with no verifier must never pass, whatever the PIN. This is the offline refusal rule.
  CacheEntry noVerifier = e;
  noVerifier.pinVerifier.clear();
  CHECK(!verifyOfflinePin(noVerifier, "4610"));

  CacheEntry noSalt = e;
  noSalt.pinSalt.clear();
  CHECK(!verifyOfflinePin(noSalt, "4610"));

  // Malformed stored values are rejected without a PIN check.
  CacheEntry badHex = e;
  badHex.pinVerifier = verifier.substr(0, 63) + "z";
  CHECK(!verifyOfflinePin(badHex, "4610"));
  CacheEntry shortVerifier = e;
  shortVerifier.pinVerifier = verifier.substr(0, 62);
  CHECK(!verifyOfflinePin(shortVerifier, "4610"));
}


static const char* kGoodFile =
    "{\n  \"schema_version\": 1,\n  \"device_type\": \"cashier\",\n"
    "  \"device_id\": \"CSH-001\",\n"
    "  \"device_key\": \"0123456789abcdefABCDEF0123456789_-abcdefghx\",\n"
    "  \"server_url\": \"https://api.contoh.com\",\n"
    "  \"server_url_fallback\": \"http://192.168.1.10:8000\",\n"
    "  \"created_at\": \"2026-12-10T12:00:00Z\"\n}\n";

static void testCredentialParse() {
  CredentialFields f;
  CHECK(parseCredentialJson(kGoodFile, f).empty());
  CHECK(f.schemaVersion == 1);
  CHECK(f.deviceType == "cashier");
  CHECK(f.deviceId == "CSH-001");
  CHECK(f.deviceKey.size() == 43);
  CHECK(f.serverUrl == "https://api.contoh.com");
  CHECK(f.serverUrlFallback == "http://192.168.1.10:8000");

  CredentialFields noFallback;
  CHECK(parseCredentialJson("{\"schema_version\":1,\"server_url\":\"http://10.0.0.5:8000\",\"x\":null,\"y\":true}", noFallback).empty());
  CHECK(noFallback.serverUrl == "http://10.0.0.5:8000");
  CHECK(noFallback.serverUrlFallback.empty());

  CredentialFields escaped;
  CHECK(parseCredentialJson("{\"device_id\":\"A\\u0042\\/\\\"\"}", escaped).empty());
  CHECK(escaped.deviceId == "AB/\"");

  CredentialFields out;
  CHECK(!parseCredentialJson("", out).empty());
  CHECK(!parseCredentialJson("[]", out).empty());
  CHECK(!parseCredentialJson("{\"device_id\":\"CSH-001\"", out).empty());
  CHECK(!parseCredentialJson("{\"device_id\":\"CSH-001\"} trailing", out).empty());
  CHECK(!parseCredentialJson("{\"device_id\":\"CSH-001\",}", out).empty());
  CHECK(!parseCredentialJson("{\"a\":{\"b\":1}}", out).empty());
  CHECK(!parseCredentialJson("{\"schema_version\":1x}", out).empty());
  CHECK(!parseCredentialJson("{\"device_id\":\"bad\\q\"}", out).empty());
  CHECK(!parseCredentialJson("{}", out).empty());
  std::string big = "{\"x\":\"" + std::string(kCredentialMaxBytes, 'a') + "\"}";
  CHECK(parseCredentialJson(big, out) == "Berkas terlalu besar");
}

static void testCredentialValidate() {
  CredentialFields f;
  parseCredentialJson(kGoodFile, f);
  CHECK(validateCredentialFields(f, "cashier").empty());

  CredentialFields wrongType = f;
  wrongType.deviceType = "vending";
  CHECK(validateCredentialFields(wrongType, "cashier") == "Berkas untuk vending, bukan cashier");

  CredentialFields wrongVersion = f;
  wrongVersion.schemaVersion = 2;
  CHECK(!validateCredentialFields(wrongVersion, "cashier").empty());

  CredentialFields badId = f;
  badId.deviceId = "CSH-1";
  CHECK(validateCredentialFields(badId, "cashier") == "Device ID tidak valid");

  CredentialFields badKey = f;
  badKey.deviceKey = "too-short";
  CHECK(validateCredentialFields(badKey, "cashier") == "Device Key tidak valid");

  CredentialFields noScheme = f;
  noScheme.serverUrl = "api.contoh.com";
  CHECK(!validateCredentialFields(noScheme, "cashier").empty());

  CredentialFields badFallback = f;
  badFallback.serverUrlFallback = "ftp://10.0.0.1";
  CHECK(!validateCredentialFields(badFallback, "cashier").empty());
}

static void testIdKeyUrlFormats() {
  CHECK(isValidDeviceId("CSH-001"));
  CHECK(isValidDeviceId("VND-1234"));
  CHECK(isValidDeviceId("VND-12345678"));            // 12 characters
  CHECK(!isValidDeviceId("VND-123456789"));          // 13 characters
  CHECK(!isValidDeviceId("CSH-01"));                 // fewer than 3 digits
  CHECK(!isValidDeviceId("XYZ-001"));
  CHECK(!isValidDeviceId("CSH-00A"));
  CHECK(!isValidDeviceId(""));

  CHECK(isValidServerUrl("http://192.168.1.10:8000"));
  CHECK(isValidServerUrl("https://api.contoh.com"));
  CHECK(!isValidServerUrl("https://"));
  CHECK(!isValidServerUrl("https:///path"));
  CHECK(!isValidServerUrl("https://api contoh.com"));
  CHECK(!isValidServerUrl("HTTPS://api.contoh.com"));
}


static void testSetupCode() {
  CHECK(isValidSetupCodeFormat("12345678"));
  CHECK(!isValidSetupCodeFormat("1234567"));
  CHECK(!isValidSetupCodeFormat("123456789"));
  CHECK(!isValidSetupCodeFormat("1234567a"));
  CHECK(!isValidSetupCodeFormat(""));

  std::vector<uint8_t> salt(kSetupSaltBytes, 0x5A);
  std::string saltHex = bytesToHex(salt);
  std::string verifier = setupCodeVerifierHex("48213907", salt);
  CHECK(verifier.size() == 64);
  CHECK(verifier == setupCodeVerifierHex("48213907", salt));       // deterministic
  CHECK(verifier != setupCodeVerifierHex("48213908", salt));       // code matters
  std::vector<uint8_t> otherSalt(kSetupSaltBytes, 0x11);
  CHECK(verifier != setupCodeVerifierHex("48213907", otherSalt));  // salt matters

  CHECK(verifySetupCode("48213907", saltHex, verifier));
  CHECK(!verifySetupCode("48213908", saltHex, verifier));
  CHECK(!verifySetupCode("4821390", saltHex, verifier));           // wrong format
  CHECK(!verifySetupCode("48213907", saltHex, verifier.substr(0, 63)));
  CHECK(!verifySetupCode("48213907", "zz" + saltHex.substr(2), verifier));
  CHECK(!verifySetupCode("48213907", saltHex.substr(0, 30), verifier));  // salt too short
  CHECK(!verifySetupCode("48213907", saltHex, std::string(64, 'g')));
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
  testSha256Vectors();
  testHmacAndPbkdf2Vectors();
  testOfflinePinMatchesServer();
  testCredentialParse();
  testSetupCode();
  testCredentialValidate();
  testIdKeyUrlFormats();
  std::printf("%d checks, %d failures\n", checks, failures);
  return failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
