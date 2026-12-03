#include "cashier_websocket.h"

#include <ctime>
#include <string>
#include <utility>

#include <WiFi.h>

CashierWebSocket* CashierWebSocket::activeInstance_ = nullptr;

void CashierWebSocket::eventThunk(WStype_t type, uint8_t* payload, size_t length) {
  if (activeInstance_ != nullptr) activeInstance_->onEvent(type, payload, length);
}

void CashierWebSocket::begin(const String& baseUrl, const String& deviceId,
                             const String& deviceToken, const String& caCertificate,
                             MessageHandler handler) {
  deviceId_ = deviceId;
  deviceToken_ = deviceToken;
  hardwareMac_ = WiFi.macAddress();
  hardwareMac_.toUpperCase();
  handler_ = std::move(handler);

  String endpoint = baseUrl;
  bool secure = false;
  if (endpoint.startsWith("https://")) {
    secure = true;
    endpoint.remove(0, 8);
  } else if (endpoint.startsWith("http://")) {
    endpoint.remove(0, 7);
  } else {
    return;
  }
  const int slash = endpoint.indexOf('/');
  if (slash >= 0) endpoint = endpoint.substring(0, slash);
  const int colon = endpoint.lastIndexOf(':');
  String host = endpoint;
  uint16_t port = secure ? 443 : 80;
  if (colon > 0) {
    host = endpoint.substring(0, colon);
    const long parsedPort = endpoint.substring(colon + 1).toInt();
    if (parsedPort <= 0 || parsedPort > 65535) return;
    port = static_cast<uint16_t>(parsedPort);
  }
  if (host.length() == 0 || (secure && caCertificate.length() == 0)) return;

  activeInstance_ = this;
  client_.onEvent(eventThunk);
  client_.setReconnectInterval(5000);
  if (secure) {
    client_.beginSslWithCA(host.c_str(), port, "/ws/device", caCertificate.c_str());
  } else {
    client_.begin(host.c_str(), port, "/ws/device");
  }
}

void CashierWebSocket::loop() {
  client_.loop();
  if (connected_ && millis() - lastPingMs_ >= 10000) sendPing();
}

bool CashierWebSocket::sendEnvelope(const char* type, JsonObjectConst data) {
  if (!client_.isConnected()) return false;
  JsonDocument envelope;
  envelope["v"] = 1;
  envelope["id"] = deviceId_ + "-" + String(++sequence_);
  envelope["type"] = type;
  const time_t now = time(nullptr);
  envelope["ts"] = now >= 1700000000 ? static_cast<int64_t>(now) : 0;
  envelope["data"] = data;
  String payload;
  if (serializeJson(envelope, payload) == 0) return false;
  return client_.sendTXT(payload);
}

void CashierWebSocket::sendHello() {
  JsonDocument document;
  JsonObject data = document.to<JsonObject>();
  data["device_id"] = deviceId_;
  data["token"] = deviceToken_;
  data["fw_version"] = "cashier-v1";
  data["hw_mac"] = hardwareMac_;
  sendEnvelope("hello", data);
}

void CashierWebSocket::sendPing() {
  JsonDocument document;
  JsonObject data = document.to<JsonObject>();
  if (sendEnvelope("ping", data)) lastPingMs_ = millis();
}

void CashierWebSocket::sendAck(const String& messageId) {
  JsonDocument document;
  JsonObject data = document.to<JsonObject>();
  data["id"] = messageId;
  sendEnvelope("ack", data);
}

void CashierWebSocket::onEvent(WStype_t type, uint8_t* payload, size_t length) {
  if (type == WStype_CONNECTED) {
    connected_ = false;
    sendHello();
    return;
  }
  if (type == WStype_DISCONNECTED || type == WStype_ERROR) {
    connected_ = false;
    return;
  }
  if (type != WStype_TEXT || payload == nullptr || length == 0) return;

  const std::string raw(reinterpret_cast<const char*>(payload), length);
  JsonDocument document;
  if (deserializeJson(document, raw) ||
      !document["type"].is<const char*>() ||
      !document["id"].is<const char*>() ||
      !document["data"].is<JsonObject>()) return;

  const String messageType = document["type"].as<String>();
  const String messageId = document["id"].as<String>();
  JsonObjectConst data = document["data"].as<JsonObjectConst>();
  if (messageType == "hello_ok") {
    connected_ = true;
    lastPingMs_ = millis();
  }
  if (handler_) handler_(messageType, data);
  if (messageType.startsWith("bind.")) sendAck(messageId);
}

bool CashierWebSocket::sendCardScanned(const String& sessionUuid, const String& uid,
                                       int64_t timestamp) {
  JsonDocument document;
  JsonObject data = document.to<JsonObject>();
  data["session_uuid"] = sessionUuid;
  data["uid"] = uid;
  data["ts"] = timestamp;
  return sendEnvelope("bind.card_scanned", data);
}

bool CashierWebSocket::sendPinSubmitted(const String& sessionUuid, const String& pin,
                                        const String& confirm) {
  JsonDocument document;
  JsonObject data = document.to<JsonObject>();
  data["session_uuid"] = sessionUuid;
  data["pin"] = pin;
  data["confirm"] = confirm;
  return sendEnvelope("bind.pin_submitted", data);
}

bool CashierWebSocket::sendCancel(const String& sessionUuid, const String& reason) {
  JsonDocument document;
  JsonObject data = document.to<JsonObject>();
  data["session_uuid"] = sessionUuid;
  data["reason"] = reason;
  return sendEnvelope("bind.cancel", data);
}
