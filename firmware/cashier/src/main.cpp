#include <Arduino.h>
#include <algorithm>
#include <vector>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <Keypad.h>
#include <MFRC522.h>
#include <Preferences.h>
#include <SPI.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiManager.h>
#include <time.h>
#include <esp_system.h>

#include "pins_cashier.h"
#include "cashier_api.h"
#include "cashier_portal.h"
#include "cashier_pay.h"
#include "mgroup_member_cache.h"
#include "mgroup_pending_queue.h"
#include "mgroup_setup_code.h"
#include "mgroup_util.h"
#include "pending_queue_storage.h"
#include "member_cache_storage.h"
#include "offline_pin_verifier.h"
#include "cashier_websocket.h"

namespace {
constexpr uint32_t kQueueCapacity = 500;

Adafruit_SSD1306 display(128, 64, &Wire, -1);
MFRC522 rfid(PIN_RC522_SS, PIN_RC522_RST);
Preferences preferences;
CashierApi api;
CashierWebSocket webSocket;
mgroup::MemberCache memberCache;
mgroup::PendingQueue pendingQueue(kQueueCapacity);
PendingQueueStorage pendingQueueStorage;
MemberCacheStorage memberCacheStorage;
bool pendingQueueStorageReady = false;
bool memberCacheStorageReady = false;
mgroup::OfflineSettings offlineSettings;
uint32_t bootCounter = 0;
uint32_t transactionSequence = 0;

const byte kRows = 4;
const byte kCols = 4;
char keyMap[kRows][kCols] = {
  {'1', '2', '3', 'A'},
  {'4', '5', '6', 'B'},
  {'7', '8', '9', 'C'},
  {'*', '0', '#', 'D'}
};
byte rowPins[kRows] = {PIN_KEYPAD_ROW1, PIN_KEYPAD_ROW2, PIN_KEYPAD_ROW3, PIN_KEYPAD_ROW4};
byte colPins[kCols] = {PIN_KEYPAD_COL1, PIN_KEYPAD_COL2, PIN_KEYPAD_COL3, PIN_KEYPAD_COL4};
Keypad keypad = Keypad(makeKeymap(keyMap), rowPins, colPins, kRows, kCols);

class DeviceClock final : public mgroup::Clock {
 public:
  uint64_t nowMs() override { return millis(); }
  int64_t epochSeconds() override {
    const time_t now = time(nullptr);
    return now >= 1700000000 ? static_cast<int64_t>(now) : 0;
  }
} deviceClock;

String baseUrl;
String deviceId;
String deviceToken;
String caCertificate;
String amountBuffer;
String pinBuffer;
String currentUid;
enum class Screen : uint8_t { Home, Amount, WaitingCard, Pin, Result, BalanceCard, BalancePin, BindCard, BindWaiting, BindPin, BindConfirm, TopupOperatorNo, TopupOperatorPin, TopupAmount, TopupCard, TopupMemberPin, SetupCode };
Screen screen = Screen::Home;
uint32_t screenStarted = 0;
uint32_t lastRfidPollMs = 0;
uint32_t lastQueueSyncMs = 0;
uint32_t lastCacheRefreshMs = 0;
bool cacheRefreshRequested = false;
bool bindingActive = false;
String bindSessionUuid;
String bindMemberName;
String operatorNoBuffer;
String operatorPinBuffer;
String topupTxnUuid;
bool pendingTopupUnresolved = false;
bool pendingTopupWarningShown = false;
uint32_t lastTopupResolveMs = 0;
String bindPinBuffer;
String setupCodeBuffer;
uint32_t setupHoldStartMs = 0;
uint32_t setupLockedUntilMs = 0;
uint32_t bindTimeoutMs = 90000;
uint32_t bindingStartedMs = 0;

void show(const String& first, const String& second = "") {
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(0, 8);
  display.println(first);
  display.setCursor(0, 30);
  display.println(second);
  display.display();
}

// Layar kunci top-up: menampilkan txn_uuid yang terkunci supaya admin
// bisa mengecek ledger. Tidak membuka kunci.
void showTopupLock(const String& uuid) {
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.println("TOP-UP BELUM PASTI");
  display.println("Jangan ulangi!");
  display.println(uuid.substring(0, 21));
  if (uuid.length() > 21) display.println(uuid.substring(21));
  display.display();
}

void showHome() {
  screen = Screen::Home;
  amountBuffer = "";
  pinBuffer = "";
  currentUid = "";
  show("M-GROUP CASHIER", "A:Bayar B:Saldo C:Top-up");
}

String uidHex(const MFRC522::Uid& uid) {
  String value;
  for (byte i = 0; i < uid.size; ++i) {
    if (uid.uidByte[i] < 0x10) value += '0';
    value += String(uid.uidByte[i], HEX);
  }
  value.toUpperCase();
  return value;
}

bool readCard(String& uid) {
  if (!rfid.PICC_IsNewCardPresent() || !rfid.PICC_ReadCardSerial()) return false;
  uid = uidHex(rfid.uid);
  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();
  return true;
}

String newTransactionUuid() {
  ++transactionSequence;
  char randomPart[9];
  snprintf(randomPart, sizeof(randomPart), "%08lx", static_cast<unsigned long>(esp_random()));
  return String(mgroup::makeTxnUuid(deviceId.c_str(), bootCounter, transactionSequence, randomPart).c_str());
}

bool validAmount(const String& amount) {
  if (amount.length() == 0 || amount.length() > 8) return false;
  for (size_t i = 0; i < amount.length(); ++i) {
    if (amount[i] < '0' || amount[i] > '9') return false;
  }
  const int64_t value = amount.toInt();
  return value > 0 && value <= 99999999;
}

bool validPin(const String& pin) {
  if (pin.length() != 4) return false;
  for (size_t i = 0; i < pin.length(); ++i) {
    if (pin[i] < '0' || pin[i] > '9') return false;
  }
  return true;
}

void beginTopup() {
  if (pendingTopupUnresolved || preferences.getString("pending_topup_uuid", "").length() > 0) {
    showTopupLock(preferences.getString("pending_topup_uuid", ""));
    delay(6000);
    showHome();
    return;
  }
  if (!api.secureTransport()) {
    show("TOP-UP BUTUH HTTPS", "Atur server TLS");
    delay(1500);
    showHome();
    return;
  }
  operatorNoBuffer = "";
  operatorPinBuffer = "";
  amountBuffer = "";
  pinBuffer = "";
  currentUid = "";
  screen = Screen::TopupOperatorNo;
  screenStarted = millis();
  show("Nomor operator", "Angka lalu #");
}

void submitTopup() {
  if (!validPin(pinBuffer) || operatorPinBuffer.length() != 6 ||
      operatorNoBuffer.length() == 0 || !validAmount(amountBuffer) ||
      amountBuffer.toInt() % 1000 != 0) {
    show("Data top-up tidak valid", "Ulangi proses");
    delay(1200);
    showHome();
    return;
  }
  const int64_t timestamp = deviceClock.epochSeconds();
  if (timestamp == 0) {
    show("Jam belum sinkron", "Top-up dibatalkan");
    delay(1200);
    showHome();
    return;
  }

  String memberName;
  String errorCode;
  int64_t balanceBefore = 0;
  int64_t balanceAfter = 0;
  topupTxnUuid = preferences.getString("pending_topup_uuid", "");
  if (topupTxnUuid.length() == 0) {
    topupTxnUuid = newTransactionUuid();
    if (topupTxnUuid.length() == 0 || topupTxnUuid.length() > 36) {
      show("ID TRANSAKSI INVALID", "Periksa ID perangkat");
      screen = Screen::Result;
      screenStarted = millis();
      return;
    }
    if (preferences.putString("pending_topup_uuid", topupTxnUuid) == 0 ||
        preferences.putUInt("pending_topup_started",
                            static_cast<uint32_t>(deviceClock.epochSeconds())) == 0) {
      preferences.remove("pending_topup_uuid");
      preferences.remove("pending_topup_started");
      show("MEMORI GAGAL", "Top-up dibatalkan");
      screen = Screen::Result;
      screenStarted = millis();
      return;
    }
  } else if (topupTxnUuid.length() > 36) {
    show("TOP-UP TERTUNDA", "Hubungi admin");
    screen = Screen::Result;
    screenStarted = millis();
    return;
  }
  show("Memproses top-up", "Jangan matikan alat");
  const bool ok = api.topup(currentUid, pinBuffer, amountBuffer.toInt(),
                            static_cast<uint32_t>(operatorNoBuffer.toInt()),
                            operatorPinBuffer, topupTxnUuid, timestamp,
                            memberName, balanceBefore, balanceAfter, errorCode);
  pinBuffer = "";
  operatorPinBuffer = "";
  if (ok) {
    memberCache.recordPinSuccess(currentUid.c_str());
    if (memberCacheStorageReady) memberCacheStorage.save(memberCache);
    preferences.remove("pending_topup_uuid");
    preferences.remove("pending_topup_started");
    pendingTopupUnresolved = false;
    pendingTopupWarningShown = false;
    show("TOP-UP BERHASIL", "Saldo Rp " + String(balanceAfter));
  } else {
    const bool definitive =
        errorCode == "VALIDATION_ERROR" || errorCode == "CLOCK_SKEW" ||
        errorCode == "CARD_UNKNOWN" || errorCode == "CARD_LOCKED" ||
        errorCode == "CARD_INACTIVE" || errorCode == "MEMBER_SUSPENDED" ||
        errorCode == "INVALID_PIN" || errorCode == "OPERATOR_INVALID" ||
        errorCode == "OPERATOR_LOCKED" || errorCode == "HTTPS_REQUIRED_FOR_OPERATOR_PIN" ||
        errorCode == "TOPUP_UUID_VOIDED";
    if (definitive) {
      preferences.remove("pending_topup_uuid");
      preferences.remove("pending_topup_started");
      pendingTopupUnresolved = false;
      pendingTopupWarningShown = false;
    } else {
      pendingTopupUnresolved = true;
    }
    show("TOP-UP GAGAL", errorCode);
  }
  screen = Screen::Result;
  screenStarted = millis();
}

void startPayment() {
  if (!validAmount(amountBuffer)) {
    show("Nominal tidak valid", "Masukkan angka > 0");
    delay(1200);
    showHome();
    return;
  }
  screen = Screen::WaitingCard;
  screenStarted = millis();
  show("Total Rp " + amountBuffer, "Tempelkan kartu");
}

void submitPayment() {
  if (!validPin(pinBuffer)) {
    show("PIN harus 4 digit", "Coba lagi");
    delay(900);
    pinBuffer = "";
    show("Masukkan PIN", "----");
    return;
  }
  const int64_t timestamp = deviceClock.epochSeconds();
  if (timestamp == 0) {
    show("Jam belum sinkron", "Coba lagi");
    delay(1400);
    showHome();
    return;
  }

  const String txnUuid = newTransactionUuid();
  if (txnUuid.length() == 0 || txnUuid.length() > 36) {
    show("ID TRANSAKSI INVALID", "Periksa ID perangkat");
    screen = Screen::Result;
    screenStarted = millis();
    return;
  }

  mgroup::PayInput input;
  input.txnUuid = txnUuid.c_str();
  input.uid = currentUid.c_str();
  input.pin = pinBuffer.c_str();
  input.amount = amountBuffer.toInt();
  input.ts = timestamp;

  offlineSettings.enabled = false;
  mgroup::CashierPay payment(api, deviceClock, memberCache, pendingQueue,
                             offlineSettings,
                             [](const std::string& uid, const std::string& pin) {
                               const mgroup::CacheEntry* entry = memberCache.find(uid);
                               return entry != nullptr && verifyOfflinePin(pin, *entry);
                             },
                             deviceId.c_str(), bootCounter,
                             [](const mgroup::PendingQueue&) {
                               return pendingQueueStorageReady &&
                                      pendingQueueStorage.save(pendingQueue);
                             });
  show("Memproses bayar", "Mohon tunggu");
  const mgroup::PayResult result = payment.pay(input);
  pinBuffer = "";
  if (memberCacheStorageReady) memberCacheStorage.save(memberCache);

  if (result.outcome == mgroup::PayResult::Outcome::Completed) {
    show("PEMBAYARAN BERHASIL", "Sisa Rp " + String(result.balanceAfter));
  } else if (result.outcome == mgroup::PayResult::Outcome::Declined) {
    show("DITOLAK: " + String(result.code.c_str()), "Periksa kartu/PIN");
  } else if (result.outcome == mgroup::PayResult::Outcome::OfflineRejected) {
    show("OFFLINE DITOLAK", String(result.code.c_str()));
  } else {
    show("STATUS TIDAK PASTI", String(result.txnUuid.c_str()));
  }
  screen = Screen::Result;
  screenStarted = millis();
}

String newSyncBatchUuid() {
  char value[33];
  snprintf(value, sizeof(value), "%08lx%08lx%08lx%08lx",
           static_cast<unsigned long>(esp_random()),
           static_cast<unsigned long>(esp_random()),
           static_cast<unsigned long>(esp_random()),
           static_cast<unsigned long>(esp_random()));
  return String(value);
}

void refreshServerState(bool force) {
  if (WiFi.status() != WL_CONNECTED || !memberCacheStorageReady) return;
  if (!force && millis() - lastCacheRefreshMs < 300000) return;
  lastCacheRefreshMs = millis();

  mgroup::OfflineSettings remoteSettings;
  if (api.getOfflineSettings(remoteSettings)) {
    offlineSettings.enabled = false;  // Offline debit remains gated pending PIN-failure reconciliation.
    offlineSettings.txnMax = remoteSettings.txnMax;
    offlineSettings.maxWindowSeconds = remoteSettings.maxWindowSeconds;
    preferences.putBool("offline_enabled", offlineSettings.enabled);
    preferences.putUInt("offline_txn_max", static_cast<uint32_t>(offlineSettings.txnMax));
    preferences.putUInt("offline_window_s", static_cast<uint32_t>(offlineSettings.maxWindowSeconds));
  }

  if (api.refreshMemberCache(memberCache) && memberCacheStorage.save(memberCache)) {
    const int64_t syncedAt = deviceClock.epochSeconds();
    if (syncedAt > 0) {
      offlineSettings.lastSuccessfulSync = syncedAt;
      preferences.putUInt("last_sync", static_cast<uint32_t>(syncedAt));
    }
  }
}

void syncPendingQueue() {
  if (!pendingQueueStorageReady || WiFi.status() != WL_CONNECTED ||
      pendingQueue.size() == 0 || millis() - lastQueueSyncMs < 10000) return;
  lastQueueSyncMs = millis();

  const auto& queued = pendingQueue.items();
  const size_t count = std::min<size_t>(queued.size(), 50);
  std::vector<mgroup::PendingTxn> batch(queued.begin(), queued.begin() + count);
  std::vector<std::string> acknowledged;
  if (!api.syncPending(batch, newSyncBatchUuid(), acknowledged) || acknowledged.empty()) return;

  const std::vector<std::string> previous = pendingQueue.serialize();
  for (const auto& txnUuid : acknowledged) pendingQueue.ack(txnUuid);
  if (!pendingQueueStorage.save(pendingQueue)) {
    // Restore the in-memory view. The previous on-disk snapshot remains the
    // source of truth and the server will safely deduplicate a retry.
    pendingQueue.load(previous);
    Serial.println("Queue ack not committed; retaining pending transactions");
    return;
  }
  refreshServerState(true);
}

void resolvePendingTopup() {
  const String pendingUuid = preferences.getString("pending_topup_uuid", "");
  if (pendingUuid.length() == 0) {
    pendingTopupUnresolved = false;
    return;
  }
  pendingTopupUnresolved = true;
  if (WiFi.status() != WL_CONNECTED || millis() - lastTopupResolveMs < 5000) return;
  lastTopupResolveMs = millis();
  const mgroup::ServerReply reply = api.getTransaction(std::string(pendingUuid.c_str()));
  if (reply.kind == mgroup::ServerReply::Kind::NotFound) {
    const uint32_t started = preferences.getUInt("pending_topup_started", 0);
    const int64_t now = deviceClock.epochSeconds();
    if (started > 0 && now > started && now - started >= 30 &&
        !pendingTopupWarningShown) {
      // NotFound is not proof that the original POST cannot still be processed.
      // Keep the UUID locked so an operator cannot accidentally create a second credit.
      showTopupLock(pendingUuid);
      screen = Screen::Result;
      screenStarted = millis();
      pendingTopupWarningShown = true;
    }
  } else if (reply.kind == mgroup::ServerReply::Kind::Ok && reply.status == "COMPLETED") {
    preferences.remove("pending_topup_uuid");
    preferences.remove("pending_topup_started");
    pendingTopupUnresolved = false;
    pendingTopupWarningShown = false;
    show("TOP-UP TERCATAT", "Saldo Rp " + String(reply.balanceAfter));
    screen = Screen::Result;
    screenStarted = millis();
  }
}

void handleWebSocketMessage(const String& type, JsonObjectConst data, JsonObject ackData) {
  if (type == "bind.start") {
    bindSessionUuid = data["session_uuid"] | "";
    bindMemberName = data["member_name"] | "";
    bindTimeoutMs = data["timeout_s"].is<uint32_t>()
                        ? data["timeout_s"].as<uint32_t>() * 1000UL
                        : 90000UL;
    bindingActive = bindSessionUuid.length() > 0;
    bindingStartedMs = millis();
    bindPinBuffer = "";
    pinBuffer = "";
    if (bindingActive) {
      screen = Screen::BindCard;
      screenStarted = millis();
      show("Binding: " + bindMemberName, "Tempelkan kartu");
    }
  } else if (type == "bind.error") {
    if (bindingActive && data["session_uuid"].as<String>() == bindSessionUuid) {
      const String code = data["code"] | "BIND_FAILED";
      const String message = data["message"] | "Binding gagal";
      pinBuffer = "";
      if (code == "VALIDATION_ERROR") {
        screen = Screen::BindPin;
        screenStarted = millis();
        show("PIN tidak cocok", "Ulangi PIN baru");
      } else {
        bindingActive = false;
        screen = Screen::Result;
        screenStarted = millis();
        show("BINDING GAGAL", message);
      }
    }
  } else if (type == "bind.done") {
    if (bindingActive && data["session_uuid"].as<String>() == bindSessionUuid) {
      bindingActive = false;
      cacheRefreshRequested = true;
      screen = Screen::Result;
      screenStarted = millis();
      show("KARTU BERHASIL", data["uid_masked"] | "Aktif");
    }
  } else if (type == "bind.cancel") {
    if (bindingActive && data["session_uuid"].as<String>() == bindSessionUuid) {
      bindingActive = false;
      showHome();
    }
  } else if (type == "cache.invalidate" || type == "cache.update" ||
             type == "card.status_changed" || type == "config.changed") {
    cacheRefreshRequested = true;
  } else if (type == "topup.reset") {
    // Admin reset the locked top-up UUID after checking the ledger (N-01 stage 2).
    // Unlock only when the UUID matches the pending one; ack is sent regardless.
    const String voidedUuid = data["txn_uuid"] | "";
    const String pendingUuid = preferences.getString("pending_topup_uuid", "");
    // Server marks the reset ACKED only when "unlocked" is true (N-02).
    const bool unlocked = voidedUuid.length() > 0 && voidedUuid == pendingUuid;
    ackData["unlocked"] = unlocked;
    if (unlocked) {
      preferences.remove("pending_topup_uuid");
      preferences.remove("pending_topup_started");
      pendingTopupUnresolved = false;
      pendingTopupWarningShown = false;
      show("KUNCI TOP-UP DIBUKA", "Silakan ulangi");
      screen = Screen::Result;
      screenStarted = millis();
    }
  } else if (type == "force_disconnect") {
    webSocket.stopUntilReboot();
    bindingActive = false;
    show("PERANGKAT DICABUT", "Hubungi admin");
    screen = Screen::Result;
    screenStarted = millis();
  }
}

void beginBalanceCheck() {
  screen = Screen::BalanceCard;
  screenStarted = millis();
  show("CEK SALDO", "Tempelkan kartu");
}

void submitBalancePin() {
  if (!validPin(pinBuffer)) {
    show("PIN harus 4 digit", "Coba lagi");
    delay(900);
    pinBuffer = "";
    show("Masukkan PIN", "----");
    return;
  }
  const int64_t timestamp = deviceClock.epochSeconds();
  if (timestamp == 0) {
    show("Jam belum sinkron", "Coba lagi");
    delay(1200);
    showHome();
    return;
  }
  String memberName;
  String errorCode;
  int64_t balance = 0;
  show("Memeriksa saldo", "Mohon tunggu");
  const bool ok = api.balanceCheck(currentUid, pinBuffer, timestamp, memberName, balance, errorCode);
  pinBuffer = "";
  if (ok) {
    memberCache.recordPinSuccess(currentUid.c_str());
    if (memberCacheStorageReady) memberCacheStorage.save(memberCache);
    show(memberName, "Saldo Rp " + String(balance));
  } else {
    show("CEK SALDO GAGAL", errorCode);
  }
  screen = Screen::Result;
  screenStarted = millis();
}

bool setupCodeStored();
void startProvisioning(const String& setupPassword, uint32_t portalSeconds);

// Tahan D + * selama 5 detik di layar utama (spec 6.8). Tidak butuh server.
void beginSetupCodeEntry() {
  if (millis() < setupLockedUntilMs) {
    show("Terkunci", "Coba lagi " + String((setupLockedUntilMs - millis()) / 1000) + " dtk");
    screen = Screen::Result;
    screenStarted = millis();
    return;
  }
  if (!setupCodeStored()) {
    show("Kode Setup belum ada", "Hubungi admin");
    screen = Screen::Result;
    screenStarted = millis();
    return;
  }
  setupCodeBuffer = "";
  screen = Screen::SetupCode;
  screenStarted = millis();
  show("Kode Setup:", "8 digit  # lanjut");
}

void runSetupPortal(const String& code) {
  show("Mode setup", "Portal 10 menit");
  startProvisioning(code, mgroup::kSetupPortalSeconds);
  ESP.restart();
}

void submitSetupCode() {
  const String code = setupCodeBuffer;
  setupCodeBuffer = "";
  show("Memeriksa kode", "Tunggu...");
  const String salt = preferences.getString("setup_salt", "");
  const String verifier = preferences.getString("setup_verifier", "");
  if (mgroup::verifySetupCode(code.c_str(), salt.c_str(), verifier.c_str())) {
    preferences.putUInt("setup_fail", 0);
    runSetupPortal(code);
    return;
  }
  const uint32_t fails = preferences.getUInt("setup_fail", 0) + 1;
  preferences.putUInt("setup_fail", fails);
  if (fails >= mgroup::kSetupLockFailures) {
    setupLockedUntilMs = millis() + mgroup::kSetupLockSeconds * 1000UL;
    show("Terkunci 5 menit", "Kode salah berulang");
  } else {
    show("Kode salah", "Sisa " + String(mgroup::kSetupLockFailures - fails) + " kali");
  }
  screen = Screen::Result;
  screenStarted = millis();
}

void checkSetupHold() {
  if (screen != Screen::Home || !keypad.isPressed('D') || !keypad.isPressed('*')) {
    setupHoldStartMs = 0;
    return;
  }
  if (setupHoldStartMs == 0) {
    setupHoldStartMs = millis();
    return;
  }
  if (millis() - setupHoldStartMs >= 5000) {
    setupHoldStartMs = 0;
    beginSetupCodeEntry();
  }
}

void handleKey(char key) {
  if (key == NO_KEY) return;
  screenStarted = millis();
  if (key == 'D') {
    if (bindingActive && webSocket.connected()) {
      webSocket.sendCancel(bindSessionUuid, "cancelled_by_device");
    }
    bindingActive = false;
    showHome();
    return;
  }

  switch (screen) {
    case Screen::Home:
      if (key == 'A') {
        amountBuffer = "";
        screen = Screen::Amount;
        screenStarted = millis();
        show("Masukkan nominal", "# untuk lanjut");
      } else if (key == 'B') {
        beginBalanceCheck();
      } else if (key == 'C') {
        beginTopup();
      }
      break;
    case Screen::Amount:
      if (key >= '0' && key <= '9' && amountBuffer.length() < 8) {
        amountBuffer += key;
        show("Nominal Rp " + amountBuffer, "* hapus  # lanjut");
      } else if (key == '*') {
        if (amountBuffer.length() > 0) amountBuffer.remove(amountBuffer.length() - 1);
        show("Nominal Rp " + amountBuffer, "* hapus  # lanjut");
      } else if (key == '#') {
        startPayment();
      }
      break;
    case Screen::Pin:
    case Screen::BalancePin:
      if (key >= '0' && key <= '9' && pinBuffer.length() < 4) {
        pinBuffer += key;
        show("Masukkan PIN", String("****").substring(0, pinBuffer.length()));
      } else if (key == '*') {
        if (pinBuffer.length() > 0) pinBuffer.remove(pinBuffer.length() - 1);
        show("Masukkan PIN", String("****").substring(0, pinBuffer.length()));
      } else if (key == '#' && screen == Screen::Pin) {
        submitPayment();
      } else if (key == '#' && screen == Screen::BalancePin) {
        submitBalancePin();
      }
      break;
    case Screen::SetupCode:
      if (key >= '0' && key <= '9' && setupCodeBuffer.length() < mgroup::kSetupCodeDigits) {
        setupCodeBuffer += key;
        show("Kode Setup:", String("********").substring(0, setupCodeBuffer.length()));
      } else if (key == '*') {
        if (setupCodeBuffer.length() > 0) setupCodeBuffer.remove(setupCodeBuffer.length() - 1);
        show("Kode Setup:", String("********").substring(0, setupCodeBuffer.length()));
      } else if (key == '#' && setupCodeBuffer.length() == mgroup::kSetupCodeDigits) {
        submitSetupCode();
      }
      break;
    case Screen::TopupOperatorNo:
      if (key >= '0' && key <= '9' && operatorNoBuffer.length() < 6) {
        operatorNoBuffer += key;
        show("Operator #" + operatorNoBuffer, "* hapus  # lanjut");
      } else if (key == '*' && operatorNoBuffer.length() > 0) {
        operatorNoBuffer.remove(operatorNoBuffer.length() - 1);
        show("Operator #" + operatorNoBuffer, "* hapus  # lanjut");
      } else if (key == '#' && operatorNoBuffer.toInt() > 0) {
        screen = Screen::TopupOperatorPin;
        screenStarted = millis();
        show("PIN operator 6 digit", "******");
      }
      break;
    case Screen::TopupOperatorPin:
      if (key >= '0' && key <= '9' && operatorPinBuffer.length() < 6) {
        operatorPinBuffer += key;
        show("PIN operator", String("******").substring(0, operatorPinBuffer.length()));
      } else if (key == '*' && operatorPinBuffer.length() > 0) {
        operatorPinBuffer.remove(operatorPinBuffer.length() - 1);
        show("PIN operator", String("******").substring(0, operatorPinBuffer.length()));
      } else if (key == '#' && operatorPinBuffer.length() == 6) {
        screen = Screen::TopupAmount;
        amountBuffer = "";
        screenStarted = millis();
        show("Nominal top-up", "* hapus  # lanjut");
      }
      break;
    case Screen::TopupAmount:
      if (key >= '0' && key <= '9' && amountBuffer.length() < 8) {
        amountBuffer += key;
        show("Top-up Rp " + amountBuffer, "* hapus  # lanjut");
      } else if (key == '*' && amountBuffer.length() > 0) {
        amountBuffer.remove(amountBuffer.length() - 1);
        show("Top-up Rp " + amountBuffer, "* hapus  # lanjut");
      } else if (key == '#' && validAmount(amountBuffer)) {
        screen = Screen::TopupCard;
        screenStarted = millis();
        show("Top-up Rp " + amountBuffer, "Tempel kartu member");
      }
      break;
    case Screen::TopupMemberPin:
      if (key >= '0' && key <= '9' && pinBuffer.length() < 4) {
        pinBuffer += key;
        show("PIN member", String("****").substring(0, pinBuffer.length()));
      } else if (key == '*' && pinBuffer.length() > 0) {
        pinBuffer.remove(pinBuffer.length() - 1);
        show("PIN member", String("****").substring(0, pinBuffer.length()));
      } else if (key == '#' && validPin(pinBuffer)) {
        submitTopup();
      }
      break;
    case Screen::BindPin:
      if (key >= '0' && key <= '9' && pinBuffer.length() < 4) {
        pinBuffer += key;
        show("Buat PIN", String("****").substring(0, pinBuffer.length()));
      } else if (key == '*' && pinBuffer.length() > 0) {
        pinBuffer.remove(pinBuffer.length() - 1);
        show("Buat PIN", String("****").substring(0, pinBuffer.length()));
      } else if (key == '#' && validPin(pinBuffer)) {
        bindPinBuffer = pinBuffer;
        pinBuffer = "";
        screen = Screen::BindConfirm;
        screenStarted = millis();
        show("Ulangi PIN", "****");
      }
      break;
    case Screen::BindConfirm:
      if (key >= '0' && key <= '9' && pinBuffer.length() < 4) {
        pinBuffer += key;
        show("Ulangi PIN", String("****").substring(0, pinBuffer.length()));
      } else if (key == '*' && pinBuffer.length() > 0) {
        pinBuffer.remove(pinBuffer.length() - 1);
        show("Ulangi PIN", String("****").substring(0, pinBuffer.length()));
      } else if (key == '#' && validPin(pinBuffer)) {
        if (webSocket.sendPinSubmitted(bindSessionUuid, bindPinBuffer, pinBuffer)) {
          screen = Screen::BindWaiting;
          screenStarted = millis();
          show("Menyimpan PIN", "Tunggu server");
        } else {
          show("WS TERPUTUS", "Binding dibatalkan");
          bindingActive = false;
          screen = Screen::Result;
          screenStarted = millis();
        }
        bindPinBuffer = "";
        pinBuffer = "";
      }
      break;
    case Screen::TopupCard:
    case Screen::BindCard:
    case Screen::BindWaiting:
    case Screen::WaitingCard:
    case Screen::BalanceCard:
    case Screen::Result:
      break;
  }
}

// Kode Setup 8 digit acak. Hanya verifier (PBKDF2 + salt) yang disimpan di NVS.
String generateSetupCode() {
  const uint32_t code = esp_random() % 90000000UL + 10000000UL;
  return String(code);
}

bool setupCodeStored() {
  return preferences.getString("setup_verifier", "").length() > 0 &&
         preferences.getString("setup_salt", "").length() > 0;
}

void saveSetupCode(const String& code) {
  std::vector<uint8_t> salt(mgroup::kSetupSaltBytes);
  for (uint8_t& b : salt) b = static_cast<uint8_t>(esp_random() & 0xFF);
  preferences.putString("setup_salt", mgroup::bytesToHex(salt).c_str());
  preferences.putString("setup_verifier", mgroup::setupCodeVerifierHex(code.c_str(), salt).c_str());
}

void startProvisioning(const String& setupPassword, uint32_t portalSeconds) {
  WiFiManager manager;
  show("Setup Wi-Fi", setupPassword);
  WiFiManagerParameter serverField("server", "Server URL", baseUrl.c_str(), 160);
  WiFiManagerParameter idField("device_id", "Device ID dari server", deviceId.c_str(), 32);
  WiFiManagerParameter tokenField("device_token", "Device Token", "", 96);
  WiFiManagerParameter caField("tls_ca", "Root CA PEM (wajib HTTPS)", caCertificate.c_str(), 1800);
  manager.addParameter(&serverField);
  manager.addParameter(&idField);
  manager.addParameter(&tokenField);
  manager.addParameter(&caField);
  manager.setWebServerCallback([&manager]() {
    cashier_portal::registerRoutes(manager.server.get(), preferences);
  });
  manager.setConfigPortalTimeout(portalSeconds);
  manager.setConnectTimeout(20);
  manager.setSaveParamsCallback([&]() {
    preferences.putString("server_url", serverField.getValue());
    preferences.putString("device_id", idField.getValue());
    if (strlen(tokenField.getValue()) > 0) preferences.putString("device_token", tokenField.getValue());
    preferences.putString("tls_ca", caField.getValue());
  });
  const bool portalSaved = manager.startConfigPortal("MGROUP-CASHIER-SETUP", setupPassword.c_str());
  if (!portalSaved) ESP.restart();
  if (WiFi.status() != WL_CONNECTED) {
    WiFi.begin();
    const uint32_t started = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - started < 20000) delay(250);
  }
  baseUrl = preferences.getString("server_url", "");
  deviceId = preferences.getString("device_id", "");
  deviceToken = preferences.getString("device_token", "");
  caCertificate = preferences.getString("tls_ca", "");
}

void setupHardware() {
  const uint8_t rows[] = {PIN_KEYPAD_ROW1, PIN_KEYPAD_ROW2, PIN_KEYPAD_ROW3, PIN_KEYPAD_ROW4};
  for (uint8_t pin : rows) {
    pinMode(pin, OUTPUT);
    digitalWrite(pin, HIGH);
  }
  Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR)) {
    Serial.println("OLED SSD1306 tidak terdeteksi");
  } else {
    show("M-GROUP CASHIER", "Memulai...");
  }

  SPI.begin(PIN_RC522_SCK, PIN_RC522_MISO, PIN_RC522_MOSI, PIN_RC522_SS);
  rfid.PCD_Init();
  pinMode(PIN_STATUS_LED, OUTPUT);
  digitalWrite(PIN_STATUS_LED, LOW);
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);
}

}  // namespace

void setup() {
  Serial.begin(115200);
  delay(100);
  const bool preferencesReady = preferences.begin("mg-cashier", false);
  if (!preferencesReady) Serial.println("NVS unavailable; automatic filesystem format disabled");
  baseUrl = preferences.getString("server_url", "");
  deviceId = preferences.getString("device_id", "");
  deviceToken = preferences.getString("device_token", "");
  caCertificate = preferences.getString("tls_ca", "");
  const bool freshNvs = preferencesReady && preferences.getUInt("boot_count", 0) == 0;
  // Kunci Kode Setup tidak bisa dilewati dengan restart: hitungan gagal tetap tersimpan.
  if (preferences.getUInt("setup_fail", 0) >= mgroup::kSetupLockFailures) {
    setupLockedUntilMs = millis() + mgroup::kSetupLockSeconds * 1000UL;
  }
  bootCounter = preferences.getUInt("boot_count", 0) + 1;
  preferences.putUInt("boot_count", bootCounter);

  setupHardware();
  pendingQueueStorageReady = pendingQueueStorage.begin(pendingQueue, freshNvs);
  if (!pendingQueueStorageReady) {
    Serial.println("Persistent queue unavailable; offline payments must remain disabled");
  } else {
    Serial.printf("Persistent queue recovered: %u records, %u corrupt\n",
                  static_cast<unsigned>(pendingQueue.size()),
                  static_cast<unsigned>(pendingQueueStorage.corruptRecords()));
  }
  if (pendingQueueStorageReady) {
    memberCacheStorageReady = memberCacheStorage.begin(memberCache);
    if (!memberCacheStorageReady) {
      Serial.println("Encrypted member cache unavailable; offline payments disabled");
    }
  }
  if (baseUrl.length() == 0 || deviceId.length() == 0 || deviceToken.length() == 0 || WiFi.SSID().length() == 0) {
    const String setupCode = generateSetupCode();
    saveSetupCode(setupCode);
    Serial.printf("Setup AP password: %s\n", setupCode.c_str());
    startProvisioning(setupCode, 300);
  } else {
    if (!setupCodeStored()) {
      // Perangkat lama (sebelum Kode Setup ada): buat kode sekali, tampilkan di layar.
      const String setupCode = generateSetupCode();
      saveSetupCode(setupCode);
      show("Kode Setup baru", setupCode);
      Serial.printf("Setup code (new): %s\n", setupCode.c_str());
      delay(10000);
    }
    WiFi.mode(WIFI_STA);
    WiFi.begin();
    const uint32_t started = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - started < 15000) delay(250);
  }

  configTime(7 * 3600, 0, "pool.ntp.org", "time.google.com");
  const uint32_t ntpStarted = millis();
  while (deviceClock.epochSeconds() == 0 && millis() - ntpStarted < 10000) delay(250);
  api.begin(baseUrl, deviceId, deviceToken, caCertificate);
  webSocket.begin(baseUrl, deviceId, deviceToken, caCertificate, handleWebSocketMessage);
  resolvePendingTopup();
  offlineSettings.enabled = false;
  offlineSettings.txnMax = preferences.getUInt("offline_txn_max", 30000);
  offlineSettings.maxWindowSeconds = preferences.getUInt("offline_window_s", 86400);
  offlineSettings.lastSuccessfulSync = preferences.getUInt("last_sync", 0);
  if (WiFi.status() == WL_CONNECTED) refreshServerState(true);
  offlineSettings.enabled = offlineSettings.enabled && memberCacheStorageReady;
  showHome();
}

void loop() {
  webSocket.loop();
  handleKey(keypad.getKey());
  checkSetupHold();
  syncPendingQueue();
  resolvePendingTopup();
  refreshServerState(false);
  if (cacheRefreshRequested && WiFi.status() == WL_CONNECTED) {
    cacheRefreshRequested = false;
    refreshServerState(true);
  }

  if (bindingActive && millis() - bindingStartedMs >= bindTimeoutMs) {
    if (webSocket.connected()) webSocket.sendCancel(bindSessionUuid, "timeout");
    bindingActive = false;
    show("Binding kedaluwarsa", "Ulangi dari admin");
    screen = Screen::Result;
    screenStarted = millis();
  }

  if ((screen == Screen::WaitingCard || screen == Screen::BalanceCard ||
       screen == Screen::Pin || screen == Screen::BalancePin ||
       screen == Screen::TopupOperatorNo || screen == Screen::TopupOperatorPin ||
       screen == Screen::TopupAmount || screen == Screen::TopupCard ||
       screen == Screen::TopupMemberPin || screen == Screen::SetupCode) &&
      millis() - screenStarted >= 30000) {
    show("Waktu habis", "Silakan ulangi");
    delay(1000);
    showHome();
  }

  if ((screen == Screen::WaitingCard || screen == Screen::BalanceCard ||
       screen == Screen::BindCard || screen == Screen::TopupCard) &&
      millis() - lastRfidPollMs >= 100) {
    lastRfidPollMs = millis();
    String uid;
    if (readCard(uid)) {
      if (screen == Screen::BindCard) {
        if (webSocket.sendCardScanned(bindSessionUuid, uid, deviceClock.epochSeconds())) {
          pinBuffer = "";
          screen = Screen::BindPin;
          screenStarted = millis();
          show("Buat PIN 4 digit", "# untuk lanjut");
        } else {
          bindingActive = false;
          screen = Screen::Result;
          screenStarted = millis();
          show("WS TERPUTUS", "Binding dibatalkan");
        }
      } else if (screen == Screen::TopupCard) {
        currentUid = uid;
        pinBuffer = "";
        screen = Screen::TopupMemberPin;
        screenStarted = millis();
        show("PIN member", "----");
      } else {
        currentUid = uid;
        pinBuffer = "";
        screen = screen == Screen::WaitingCard ? Screen::Pin : Screen::BalancePin;
        screenStarted = millis();
        show("Masukkan PIN", "----");
      }
    }
  }

  if (screen == Screen::Result && millis() - screenStarted >= 5000) showHome();
  if (WiFi.status() == WL_CONNECTED) digitalWrite(PIN_STATUS_LED, HIGH);
  else digitalWrite(PIN_STATUS_LED, LOW);
}
