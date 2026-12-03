#include "cashier_api.h"

#include <ArduinoJson.h>
#include <algorithm>
#include <cstring>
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
    // This endpoint adapter is for manual Cashier payments. Vending records
    // require the product/slot mapping contract and must not be misencoded.
    if (txn.slotNo != 0 || !txn.productId.empty()) return false;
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

  JsonArray results = responseDoc["results"].as<JsonArray>();
  std::vector<std::pair<std::string, size_t>> resultCounts;
  resultCounts.reserve(items.size());
  for (const auto& txn : items) resultCounts.emplace_back(txn.txnUuid, 0);

  for (JsonVariant result : results) {
    if (!result["txn_uuid"].is<const char*>() || !result["status"].is<const char*>()) continue;
    const String status = result["status"].as<String>();
    if (status != "ACCEPTED" && status != "DUPLICATE" && status != "REJECTED") continue;
    const std::string txnUuid = result["txn_uuid"].as<std::string>();
    for (auto& count : resultCounts) {
      if (count.first == txnUuid) ++count.second;
    }
  }

  for (const auto& count : resultCounts) {
    if (count.second == 1) acknowledgedTxnUuids.push_back(count.first);
  }
  return true;
}
