#include "offline_pin_verifier.h"

#include <array>
#include <cstdint>

#include <mbedtls/md.h>
#include <mbedtls/pkcs5.h>

namespace {
constexpr size_t kSaltBytes = 16;
constexpr size_t kVerifierBytes = 32;
constexpr unsigned kIterations = 20000;

bool decodeHex(const std::string& value, uint8_t* output, size_t outputSize) {
  if (value.size() != outputSize * 2) return false;
  for (size_t i = 0; i < outputSize; ++i) {
    auto nibble = [](char c) -> int {
      if (c >= '0' && c <= '9') return c - '0';
      if (c >= 'a' && c <= 'f') return c - 'a' + 10;
      if (c >= 'A' && c <= 'F') return c - 'A' + 10;
      return -1;
    };
    const int high = nibble(value[i * 2]);
    const int low = nibble(value[i * 2 + 1]);
    if (high < 0 || low < 0) return false;
    output[i] = static_cast<uint8_t>((high << 4) | low);
  }
  return true;
}
}  // namespace

bool verifyOfflinePin(const std::string& pin, const mgroup::CacheEntry& entry) {
  if (pin.size() != 4) return false;
  for (unsigned char c : pin) {
    if (c < '0' || c > '9') return false;
  }

  std::array<uint8_t, kSaltBytes> salt{};
  std::array<uint8_t, kVerifierBytes> expected{};
  std::array<uint8_t, kVerifierBytes> actual{};
  if (!decodeHex(entry.pinSalt, salt.data(), salt.size()) ||
      !decodeHex(entry.pinVerifier, expected.data(), expected.size())) return false;

  const int result = mbedtls_pkcs5_pbkdf2_hmac_ext(
      MBEDTLS_MD_SHA256,
      reinterpret_cast<const unsigned char*>(pin.data()), pin.size(),
      salt.data(), salt.size(), kIterations,
      static_cast<uint32_t>(actual.size()), actual.data());
  if (result != 0) return false;

  uint8_t difference = 0;
  for (size_t i = 0; i < actual.size(); ++i) {
    difference |= static_cast<uint8_t>(actual[i] ^ expected[i]);
  }
  return difference == 0;
}
