#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <WebSocketsClient.h>

#include <functional>

class CashierWebSocket {
 public:
  // The handler may add fields to ackData; they are sent with the ack (N-02:
  // topup.reset sets "unlocked"). Other message types leave it empty.
  using MessageHandler = std::function<void(const String&, JsonObjectConst, JsonObject)>;

  void begin(const String& baseUrl, const String& deviceId, const String& deviceToken,
             const String& caCertificate, MessageHandler handler);
  void loop();
  void stopUntilReboot();
  bool connected() const { return connected_; }
  bool sendCardScanned(const String& sessionUuid, const String& uid, int64_t timestamp);
  bool sendPinSubmitted(const String& sessionUuid, const String& pin, const String& confirm);
  bool sendCancel(const String& sessionUuid, const String& reason);

 private:
  static void eventThunk(WStype_t type, uint8_t* payload, size_t length);
  static CashierWebSocket* activeInstance_;
  void onEvent(WStype_t type, uint8_t* payload, size_t length);
  void sendHello();
  void sendPing();
  bool sendEnvelope(const char* type, JsonObjectConst data);
  void sendAck(JsonObjectConst data);

  WebSocketsClient client_;
  String deviceId_;
  String deviceToken_;
  String hardwareMac_;
  MessageHandler handler_;
  uint32_t lastPingMs_ = 0;
  uint32_t lastPongMs_ = 0;
  bool connected_ = false;
  bool reconnectDisabled_ = false;
};
