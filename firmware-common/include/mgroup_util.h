#pragma once
#include <cstdint>
#include <string>

namespace mgroup {

// Canonical upper-case "AA:BB:CC:DD:EE:FF", or "" when the input is not a 6-byte MAC.
std::string normalizeMac(const std::string& raw);

// txn_uuid per spec 10.3: <device_id>-<boot_counter>-<seq>-<rand8>.
std::string makeTxnUuid(const std::string& deviceId, uint32_t bootCounter, uint32_t seq,
                        const std::string& rand8);

// CRC-32 (IEEE 802.3, reflected, poly 0xEDB88320).
uint32_t crc32(const std::string& data);

// Eight lower-case hex digits.
std::string toHex8(uint32_t value);

// Strict decimal parse with optional '-'. Returns false on empty input, non-digits, or overflow.
bool parseInt64(const std::string& s, int64_t& out);

}  // namespace mgroup
