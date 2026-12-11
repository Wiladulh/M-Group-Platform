#pragma once
#include <cstddef>
#include <string>

namespace mgroup {

// Berkas kredensial P-01 (schema_version 1). Berkas dibuat server dan diunggah ke portal perangkat.
struct CredentialFields {
  int schemaVersion = 0;
  std::string deviceType;
  std::string deviceId;
  std::string deviceKey;
  std::string serverUrl;
  std::string serverUrlFallback;  // optional; "" when absent
};

// Hard upper bound for an uploaded file. A real file is about 400 bytes.
constexpr size_t kCredentialMaxBytes = 2048;

// Parses a flat JSON object whose values are strings, numbers, booleans or null.
// Unknown keys are ignored. Nested objects and arrays are rejected.
// Returns "" on success, otherwise a short reason for the portal (Bahasa Indonesia).
std::string parseCredentialJson(const std::string& text, CredentialFields& out);

// Checks the fields against the rules in P-01 B2. expectedType is "cashier" or "vending".
// Returns "" when valid, otherwise the first failed rule.
std::string validateCredentialFields(const CredentialFields& fields, const std::string& expectedType);

// Format checks, reused by the portal's URL form.
bool isValidDeviceId(const std::string& deviceId);   // CSH-nnn or VND-nnn, at most 12 characters
bool isValidDeviceKey(const std::string& deviceKey); // 43 characters, URL-safe Base64
bool isValidServerUrl(const std::string& url);       // http:// or https://, with a host

}  // namespace mgroup
