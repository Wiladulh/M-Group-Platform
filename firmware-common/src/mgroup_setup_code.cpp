#include "mgroup_setup_code.h"

#include <cctype>

#include "mgroup_pin_verifier.h"

namespace mgroup {

bool isValidSetupCodeFormat(const std::string& code) {
  if (code.size() != kSetupCodeDigits) return false;
  for (char ch : code) {
    if (!std::isdigit(static_cast<unsigned char>(ch))) return false;
  }
  return true;
}

std::string bytesToHex(const std::vector<uint8_t>& bytes) {
  static const char kDigits[] = "0123456789abcdef";
  std::string out;
  out.reserve(bytes.size() * 2);
  for (uint8_t b : bytes) {
    out.push_back(kDigits[b >> 4]);
    out.push_back(kDigits[b & 0x0F]);
  }
  return out;
}

std::string setupCodeVerifierHex(const std::string& code, const std::vector<uint8_t>& salt) {
  return bytesToHex(pbkdf2HmacSha256(code, salt, kOfflinePbkdf2Iterations, kOfflineVerifierBytes));
}

bool verifySetupCode(const std::string& code, const std::string& saltHex, const std::string& verifierHex) {
  if (verifierHex.size() != kOfflineVerifierBytes * 2) return false;
  std::vector<uint8_t> salt;
  if (!hexDecode(saltHex, salt) || salt.size() != kSetupSaltBytes) return false;
  if (!isValidSetupCodeFormat(code)) return false;
  const std::string candidate = setupCodeVerifierHex(code, salt);
  unsigned diff = 0;
  for (size_t i = 0; i < candidate.size(); ++i) {
    diff |= static_cast<unsigned>(candidate[i] ^ verifierHex[i]);
  }
  return diff == 0;
}

}  // namespace mgroup
