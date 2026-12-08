#include "cashier_api.h"

#include <WiFi.h>

#include <ArduinoJson.h>
#include <algorithm>
#include <cstring>
#include <cstdio>
#include <ctime>
#include <utility>

void CashierApi::begin(const String& baseUrl, const String& deviceId,
                       const String& deviceToken, const String& caCertificate) {
  baseUrl_ = baseUrl;
  while (baseUrl_.endsWith("/")) baseUrl_.remove(baseUrl_.length() - 1);
  deviceId_ = deviceId;
  deviceToken_ = deviceToken;
  caCertificate_ = caCertificate;
}

bool CashierApi::request(const char* method, const String& path, const String& body,
                         int& statusCode, String& responseBody) {
  if (WiFi.status() != WL_CONNECTED || baseUrl_.length() == 0 ||
      deviceId_.length() == 0 || deviceToken_.length() == 0) return false;

  HTTPClient http;
  WiFiClient plainClient;
  WiFiClientSecure tlsClient;
  const String url = baseUrl_ + path;
  bool started = false;

  if (url.startsWith("https://")) {
    if (caCertificate_.length() == 0) return false;
    tlsClient.setCACert(caCertificate_.c_str());
    started = http.begin(tlsClient, url);
  } else if (url.startsWith("http://")) {
    started = http.begin(plainClient, url);
  }
  if (!started) return false;

  http.setConnectTimeout(2000);
  http.setTimeout(3000);
  http.addHeader("Accept", "application/json");
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", "Bearer " + deviceToken_);
  http.addHeader("X-Device-Id", deviceId_);

  if (strcmp(method, "GET") == 0) {
    statusCode = http.GET();
  } else if (strcmp(method, "POST") == 0) {
    statusCode = http.POST(body);
  } else {
    http.end();
    return false;
  }

  responseBody = statusCode > 0 ? http.getString() : "";
  http.end();
  return statusCode > 0;
}

mgroup::ServerReply CashierApi::parsePaymentResponse(int statusCode, const String& body,
                                                      bool transactionStatus) {
  mgroup::ServerReply reply;
  if (statusCode <= 0 || statusCode >= 500) return reply;

  JsonDocument doc;
  if (deserializeJson(doc, body)) {
    if (statusCode == 404 && transactionStatus) {
      reply.kind = mgroup::ServerReply::Kind::NotFound;
    }
    return reply;
  }

  if (statusCode >= 200 && statusCode < 300) {
    if (!doc["txn_uuid"].is<const char*>() || !doc["status"].is<const char*>() ||
        !doc["balance_after"].is<int64_t>()) return reply;
    reply.status = doc["status"].as<String>().c_str();
    if (!transactionStatus && reply.status != "COMPLETED") return reply;
    reply.kind = mgroup::ServerReply::Kind::Ok;
    reply.balanceAfter = doc["balance_after"].as<int64_t>();
    return reply;
  }

  reply.kind = statusCode == 404 && transactionStatus
                   ? mgroup::ServerReply::Kind::NotFound
                   : mgroup::ServerReply::Kind::Error;
  reply.errorCode = doc["error"]["code"] | "HTTP_ERROR";
  reply.attemptsLeft = doc["error"]["details"]["attempts_left"] | -1;
  return reply;
}

mgroup::ServerReply CashierApi::postPayment(const mgroup::PayInput& input) {
  JsonDocument doc;
  doc["txn_uuid"] = input.txnUuid;
  doc["uid"] = input.uid;
  doc["amount"] = input.amount;
  doc["ts"] = input.ts;
  doc["pin"] = input.pin;
  String body;
  serializeJson(doc, body);

  int statusCode = 0;
  String responseBody;
  if (!request("POST", "/api/v1/payments", body, statusCode, responseBody)) return {};
  return parsePaymentResponse(statusCode, responseBody, false);
}

mgroup::ServerReply CashierApi::getTransaction(const std::string& txnUuid) {
  int statusCode = 0;
  String responseBody;
  const String path = "/api/v1/transactions/" + String(txnUuid.c_str());
  if (!request("GET", path, "", statusCode, responseBody)) return {};
  return parsePaymentResponse(statusCode, responseBody, true);
}

bool CashierApi::balanceCheck(const String& uid, const String& pin, int64_t timestamp,
                              String& memberName, int64_t& balance, String& errorCode) {
  JsonDocument doc;
  doc["uid"] = uid;
  doc["pin"] = pin;
  doc["ts"] = timestamp;
  String body;
  serializeJson(doc, body);

  int statusCode = 0;
  String responseBody;
  if (!request("POST", "/api/v1/balance-check", body, statusCode, responseBody)) {
    errorCode = "SERVER_UNREACHABLE";
    return false;
  }

  JsonDocument result;
  if (deserializeJson(result, responseBody)) {
    errorCode = "INVALID_RESPONSE";
    return false;
  }
  if (statusCode != 200) {
    errorCode = result["error"]["code"] | "HTTP_ERROR";
    return false;
  }
  if (!result["full_name"].is<const char*>() || !result["balance"].is<int64_t>()) {
    errorCode = "INVALID_RESPONSE";
    return false;
  }

  memberName = result["full_name"].as<String>();
  balance = result["balance"].as<int64_t>();
  return true;
}

bool CashierApi::syncPending(const std::vector<mgroup::PendingTxn>& items,
                             const String& batchUuid,
                             std::vector<std::string>& acknowledgedTxnUuids) {
  acknowledgedTxnUuids.clear();
  if (items.empty() || items.size() > 50 || batchUuid.length() == 0 ||
      batchUuid.length() > 36) return false;

  JsonDocument requestDoc;
  requestDoc["batch_uuid"] = batchUuid;
  JsonArray requestItems = requestDoc["items"].to<JsonArray>();
  for (const auto& txn : items) {
    if (txn.slotNo != 0 || !txn.productId.empty() || txn.txnUuid.empty() ||
        txn.txnUuid.size() > 36 || txn.uid.empty() || txn.price <= 0 || txn.offlineTs < 0) {
      return false;
    }
    JsonObject item = requestItems.add<JsonObject>();
    item["txn_uuid"] = txn.txnUuid;
    item["uid"] = txn.uid;
    item["slot_no"] = nullptr;
    item["product_id"] = nullptr;
    item["manual_amount"] = txn.price;
    item["price"] = txn.price;
    item["offline_ts"] = txn.offlineTs;
    item["dispense_result"] = nullptr;
    item["pin_fail_events"] = 0;
  }

  String body;
  serializeJson(requestDoc, body);
  int statusCode = 0;
  String responseBody;
  if (!request("POST", "/api/v1/device/sync", body, statusCode, responseBody) ||
      statusCode != 200) return false;

  JsonDocument responseDoc;
  if (deserializeJson(responseDoc, responseBody) ||
      !responseDoc["batch_uuid"].is<const char*>() ||
      responseDoc["batch_uuid"].as<String>() != batchUuid ||
      !responseDoc["results"].is<JsonArray>()) return false;

  JsonArrayConst results = responseDoc["results"].as<JsonArrayConst>();
  std::vector<std::string> seen;
  seen.reserve(items.size());
  acknowledgedTxnUuids.reserve(items.size());

  for (JsonVariantConst result : results) {
    if (!result["txn_uuid"].is<const char*>() || !result["status"].is<const char*>()) {
      return false;
    }
    const std::string txnUuid = result["txn_uuid"].as<std::string>();
    const auto input = std::find_if(items.begin(), items.end(), [&](const auto& item) {
      return item.txnUuid == txnUuid;
    });
    if (input == items.end() ||
        std::find(seen.begin(), seen.end(), txnUuid) != seen.end()) return false;

    const String status = result["status"].as<String>();
    if (status != "ACCEPTED" && status != "DUPLICATE" && status != "REJECTED") {
      return false;
    }
    seen.push_back(txnUuid);
    acknowledgedTxnUuids.push_back(txnUuid);

    if (status == "REJECTED") {
      const char* reason = result["reason"] | "UNKNOWN";
      Serial.printf("Offline Cashier transaction rejected by server: %s (%s)\n",
                    txnUuid.c_str(), reason);
    }
  }

  if (seen.size() != items.size()) {
    acknowledgedTxnUuids.clear();
    return false;
  }
  return true;
}

bool CashierApi::getOfflineSettings(mgroup::OfflineSettings& settings) {
  int statusCode = 0;
  String responseBody;
  if (!request("GET", "/api/v1/device/config", "", statusCode, responseBody) ||
      statusCode != 200) return false;
  JsonDocument document;
  if (deserializeJson(document, responseBody) ||
      !document["offline_enabled"].is<bool>() ||
      !document["offline_txn_max"].is<int64_t>() ||
      !document["offline_max_window_h"].is<int>()) return false;
  const int64_t transactionMax = document["offline_txn_max"].as<int64_t>();
  const int windowHours = document["offline_max_window_h"].as<int>();
  if (transactionMax <= 0 || windowHours <= 0 || windowHours > 168) return false;
  settings.enabled = document["offline_enabled"].as<bool>();
  settings.txnMax = transactionMax;
  settings.maxWindowSeconds = static_cast<int64_t>(windowHours) * 3600;
  return true;
}

bool CashierApi::refreshMemberCache(mgroup::MemberCache& cache) {
  auto fetchCache = [&](uint64_t since, JsonDocument& document) {
    int statusCode = 0;
    String responseBody;
    const String path = "/api/v1/device/member-cache?since=" + String(static_cast<unsigned long long>(since));
    if (!request("GET", path, "", statusCode, responseBody) || statusCode != 200) return false;
    if (deserializeJson(document, responseBody) ||
        !document["cache_version"].is<uint64_t>() ||
        !document["entries"].is<JsonArray>() ||
        !document["removed"].is<JsonArray>()) return false;
    return true;
  };

  uint64_t requestedSince = cache.cacheVersion();
  JsonDocument document;
  if (!fetchCache(requestedSince, document)) return false;
  uint64_t serverVersion = document["cache_version"].as<uint64_t>();
  bool fullRefresh = requestedSince == 0;
  if (serverVersion < requestedSince) {
    requestedSince = 0;
    document.clear();
    if (!fetchCache(0, document)) return false;
    serverVersion = document["cache_version"].as<uint64_t>();
    fullRefresh = true;
  }

  JsonArrayConst entries = document["entries"].as<JsonArrayConst>();
  JsonArrayConst removed = document["removed"].as<JsonArrayConst>();
  if (entries.size() > mgroup::MemberCache::kCapacity) return false;

  auto parseSnapshotTime = [](const char* value, int64_t& output) {
    int year = 0;
    int month = 0;
    int day = 0;
    int hour = 0;
    int minute = 0;
    int second = 0;
    if (value == nullptr ||
        std::sscanf(value, "%4d-%2d-%2dT%2d:%2d:%2d", &year, &month, &day,
                    &hour, &minute, &second) != 6 ||
        month < 1 || month > 12 || day < 1 || day > 31 ||
        hour < 0 || hour > 23 || minute < 0 || minute > 59 ||
        second < 0 || second > 59) return false;

    year -= month <= 2;
    const int era = (year >= 0 ? year : year - 399) / 400;
    const unsigned yearOfEra = static_cast<unsigned>(year - era * 400);
    const unsigned adjustedMonth = static_cast<unsigned>(month + (month > 2 ? -3 : 9));
    const unsigned dayOfYear = (153 * adjustedMonth + 2) / 5 + static_cast<unsigned>(day - 1);
    const unsigned dayOfEra = yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear;
    const int64_t days = static_cast<int64_t>(era) * 146097 + dayOfEra - 719468;
    output = days * 86400 + hour * 3600 + minute * 60 + second;
    return output > 0;
  };

  std::vector<mgroup::CacheEntry> decoded;
  decoded.reserve(entries.size());
  for (JsonVariantConst value : entries) {
    const bool verifierString = value["pin_verifier"].is<const char*>();
    const bool verifierNull = value["pin_verifier"].isNull();
    const bool saltString = value["pin_salt"].is<const char*>();
    const bool saltNull = value["pin_salt"].isNull();
    if (!value["uid"].is<const char*>() ||
        !value["member_code"].is<const char*>() ||
        !value["name"].is<const char*>() ||
        !value["balance_snapshot"].is<int64_t>() ||
        !value["offline_allowance"].is<int64_t>() ||
        !(verifierString || verifierNull) || !(saltString || saltNull) ||
        !value["local_fail_count"].is<uint32_t>() ||
        !value["entry_version"].is<uint64_t>() ||
        !value["snapshot_ts"].is<const char*>() ||
        !value["card_status"].is<const char*>()) return false;

    const String cardStatus = value["card_status"].as<String>();
    if (cardStatus != "ACTIVE" && cardStatus != "INACTIVE") return false;

    mgroup::CacheEntry entry;
    entry.uid = value["uid"].as<std::string>();
    entry.memberCode = value["member_code"].as<std::string>();
    entry.name = value["name"].as<std::string>();
    entry.pinVerifier = verifierString ? value["pin_verifier"].as<std::string>() : "";
    entry.pinSalt = saltString ? value["pin_salt"].as<std::string>() : "";
    entry.balanceSnapshot = value["balance_snapshot"].as<int64_t>();
    entry.offlineAllowance = value["offline_allowance"].as<int64_t>();
    entry.localFailCount = value["local_fail_count"].as<uint32_t>();
    entry.entryVersion = value["entry_version"].as<uint64_t>();
    entry.cardActive = cardStatus == "ACTIVE";
    if (!parseSnapshotTime(value["snapshot_ts"].as<const char*>(), entry.snapshotTs)) return false;

    const bool noVerifier = entry.pinVerifier.empty() && entry.pinSalt.empty();
    const bool validVerifier = entry.pinVerifier.size() == 64 && entry.pinSalt.size() == 32;
    if (entry.uid.empty() || entry.uid.size() > 32 || entry.memberCode.empty() ||
        entry.name.empty() || (!noVerifier && !validVerifier) ||
        entry.balanceSnapshot < 0 || entry.offlineAllowance < 0 ||
        entry.localFailCount >= mgroup::MemberCache::kLocalPinLimit) return false;
    decoded.push_back(std::move(entry));
  }

  std::vector<std::pair<std::string, uint64_t>> tombstones;
  tombstones.reserve(removed.size());
  for (JsonVariantConst value : removed) {
    if (!value["uid"].is<const char*>() || !value["entry_version"].is<uint64_t>()) {
      return false;
    }
    tombstones.emplace_back(value["uid"].as<std::string>(),
                            value["entry_version"].as<uint64_t>());
  }

  mgroup::MemberCache updated = cache;
  if (fullRefresh) {
    std::vector<std::string> staleUids;
    for (const auto& current : updated.entries()) {
      const auto found = std::find_if(decoded.begin(), decoded.end(), [&](const auto& entry) {
        return entry.uid == current.uid;
      });
      if (found == decoded.end()) staleUids.push_back(current.uid);
    }
    for (const auto& uid : staleUids) updated.remove(uid);
  }

  for (const auto& entry : decoded) {
    if (!updated.upsert(entry)) return false;
  }
  for (const auto& tombstone : tombstones) {
    const mgroup::CacheEntry* current = updated.find(tombstone.first);
    if (current != nullptr && current->entryVersion <= tombstone.second) {
      updated.remove(tombstone.first);
    }
  }
  updated.setCacheVersion(serverVersion);
  cache = std::move(updated);
  return true;
}

bool CashierApi::topup(const String& uid, const String& memberPin, int64_t amount,
                       uint32_t operatorNo, const String& operatorPin,
                       const String& txnUuid, int64_t timestamp,
                       String& memberName, int64_t& balanceBefore,
                       int64_t& balanceAfter, String& errorCode) {
  if (!secureTransport()) {
    errorCode = "HTTPS_REQUIRED_FOR_OPERATOR_PIN";
    return false;
  }
  if (uid.length() == 0 || memberPin.length() != 4 || operatorPin.length() != 6 ||
      amount <= 0 || amount % 1000 != 0 || operatorNo == 0 ||
      txnUuid.length() == 0 || txnUuid.length() > 36) {
    errorCode = "VALIDATION_ERROR";
    return false;
  }

  JsonDocument document;
  document["txn_uuid"] = txnUuid;
  document["uid"] = uid;
  document["amount"] = amount;
  document["operator_no"] = operatorNo;
  document["operator_pin"] = operatorPin;
  document["pin"] = memberPin;
  document["ts"] = timestamp;
  String body;
  serializeJson(document, body);

  int statusCode = 0;
  String responseBody;
  if (!request("POST", "/api/v1/topups", body, statusCode, responseBody)) {
    errorCode = "SERVER_UNREACHABLE";
    return false;
  }
  JsonDocument result;
  if (deserializeJson(result, responseBody)) {
    errorCode = "INVALID_RESPONSE";
    return false;
  }
  if (statusCode != 200) {
    errorCode = result["error"]["code"] | "HTTP_ERROR";
    return false;
  }
  if (!result["full_name"].is<const char*>() ||
      !result["balance_before"].is<int64_t>() ||
      !result["balance_after"].is<int64_t>() ||
      result["status"] != "COMPLETED") {
    errorCode = "INVALID_RESPONSE";
    return false;
  }
  memberName = result["full_name"].as<String>();
  balanceBefore = result["balance_before"].as<int64_t>();
  balanceAfter = result["balance_after"].as<int64_t>();
  return true;
}
