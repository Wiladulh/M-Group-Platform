#pragma once

// Offline PIN verification for cached cards (spec 10.1 and 10.2).
//
// The server derives the verifier as PBKDF2-HMAC-SHA256(pin, salt, 20000 iterations, 32 bytes)
// and stores it as hex with the 16-byte salt. This module reproduces that on the device, in plain
// C++ so the host tests can check it against the server's own vectors. The ESP32 port only adds
// the hardware glue around it.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "mgroup_member_cache.h"

namespace mgroup {

// Must match server/app/security/offline_pin.py (_ITERATIONS and _DKLEN).
constexpr uint32_t kOfflinePbkdf2Iterations = 20000;
constexpr size_t kOfflineVerifierBytes = 32;

std::vector<uint8_t> sha256(const std::vector<uint8_t>& data);
std::vector<uint8_t> hmacSha256(const std::vector<uint8_t>& key, const std::vector<uint8_t>& message);

// PBKDF2-HMAC-SHA256 with any output length. Returns an empty vector when iterations is 0.
std::vector<uint8_t> pbkdf2HmacSha256(const std::string& password, const std::vector<uint8_t>& salt,
                                      uint32_t iterations, size_t dkLen);

// Strict hex decode. Returns false on odd length or a non-hex character.
bool hexDecode(const std::string& hex, std::vector<uint8_t>& out);

// Verifies the PIN against a cached entry. Returns false, and never checks the PIN, when the
// entry has no verifier or salt. The device must then refuse the offline payment (spec 10.1).
bool verifyOfflinePin(const CacheEntry& entry, const std::string& pin);

// Looks the UID up in the cache and verifies the PIN against its stored verifier. False when the
// UID is not cached. Pass this as the Cashier/Vending PIN check so the offline rule is enforced
// by the code, not left to each caller.
bool verifyCachedPin(const MemberCache& cache, const std::string& uid, const std::string& pin);

}  // namespace mgroup
