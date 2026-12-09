#pragma once

#include <Arduino.h>
#include <Preferences.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include "cashier_pay.h"

class CashierApi final : public mgroup::ServerLink {
 public:
  void begin(const String& baseUrl, const String& deviceId, const String& deviceToken,
             const String& caCertificate);
  mgroup::ServerReply postPayment(const mgroup::PayInput& input) override;
  mgroup::ServerReply getTransaction(const std::string& txnUuid) override;
  bool balanceCheck(const String& uid, const String& pin, int64_t timestamp,
                    String& memberName, int64_t& balance, String& errorCode);
  bool syncPending(const std::vector<mgroup::PendingTxn>& items, const String& batchUuid,
                   std::vector<std::string>& acknowledgedTxnUuids);
  bool refreshMemberCache(mgroup::MemberCache& cache);
  bool getOfflineSettings(mgroup::OfflineSettings& settings);
  bool topup(const String& uid, const String& memberPin, int64_t amount,
             uint32_t operatorNo, const String& operatorPin, const String& txnUuid,
             int64_t timestamp, String& memberName, int64_t& balanceBefore,
             int64_t& balanceAfter, String& errorCode);
  bool secureTransport() const { return baseUrl_.startsWith("https://"); }

 private:
  String baseUrl_;
  String deviceId_;
  String deviceToken_;
  String caCertificate_;
  bool request(const char* method, const String& path, const String& body,
               int& statusCode, String& responseBody);
  mgroup::ServerReply parsePaymentResponse(int statusCode, const String& body,
                                           bool transactionStatus);
};
