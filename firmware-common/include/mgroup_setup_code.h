#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace mgroup {

// Kode Setup (spec 6.8): 8 digit. Dipakai sebagai password AP Local Setup Portal.
// Server tidak pernah tahu kode ini. Perangkat hanya menyimpan verifier-nya di NVS.
constexpr size_t kSetupCodeDigits = 8;
constexpr uint32_t kSetupLockFailures = 3;   // gagal berturut-turut sebelum terkunci
constexpr uint32_t kSetupLockSeconds = 300;  // lama kunci
constexpr uint32_t kSetupPortalSeconds = 600;  // portal terbuka setelah kode benar
constexpr size_t kSetupSaltBytes = 16;

// True when the code is exactly 8 ASCII digits.
bool isValidSetupCodeFormat(const std::string& code);

// Verifier = PBKDF2-HMAC-SHA256(code, salt, 20000, 32), lower-case hex (64 characters).
std::string setupCodeVerifierHex(const std::string& code, const std::vector<uint8_t>& salt);

// Constant-time check of the code against a stored salt and verifier (both hex).
// False on malformed hex, a wrong length, or a mismatch.
bool verifySetupCode(const std::string& code, const std::string& saltHex, const std::string& verifierHex);

// Lower-case hex encoding of raw bytes.
std::string bytesToHex(const std::vector<uint8_t>& bytes);

}  // namespace mgroup
