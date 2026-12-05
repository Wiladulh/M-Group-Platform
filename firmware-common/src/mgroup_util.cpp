#include "mgroup_util.h"

#include <cctype>
#include <limits>

namespace mgroup {

namespace {
bool isHex(char c) {
  return std::isxdigit(static_cast<unsigned char>(c)) != 0;
}
}  // namespace

std::string normalizeMac(const std::string& raw) {
  std::string s;
  for (char c : raw) {
    if (!std::isspace(static_cast<unsigned char>(c))) s.push_back(c);
  }
  if (s.size() != 17) return "";
  for (size_t i = 0; i < s.size(); ++i) {
    if (i % 3 == 2) {
      if (s[i] != ':') return "";
    } else if (!isHex(s[i])) {
      return "";
    }
  }
  std::string out = s;
  for (char& c : out) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
  return out;
}

std::string makeTxnUuid(const std::string& deviceId, uint32_t bootCounter, uint32_t seq,
                        const std::string& rand8) {
  return deviceId + "-" + std::to_string(bootCounter) + "-" + std::to_string(seq) + "-" + rand8;
}

uint32_t crc32(const std::string& data) {
  uint32_t crc = 0xFFFFFFFFu;
  for (unsigned char byte : data) {
    crc ^= byte;
    for (int bit = 0; bit < 8; ++bit) {
      crc = (crc & 1u) ? (crc >> 1) ^ 0xEDB88320u : (crc >> 1);
    }
  }
  return ~crc;
}

std::string toHex8(uint32_t value) {
  static const char kDigits[] = "0123456789abcdef";
  std::string out(8, '0');
  for (int i = 7; i >= 0; --i) {
    out[static_cast<size_t>(i)] = kDigits[value & 0xFu];
    value >>= 4;
  }
  return out;
}

bool parseInt64(const std::string& s, int64_t& out) {
  if (s.empty()) return false;
  size_t i = 0;
  bool negative = false;
  if (s[0] == '-') {
    negative = true;
    i = 1;
    if (s.size() == 1) return false;
  }
  // Accumulate the magnitude in unsigned space and stop before it exceeds the range.
  const uint64_t limit = negative ? static_cast<uint64_t>(std::numeric_limits<int64_t>::max()) + 1
                                  : static_cast<uint64_t>(std::numeric_limits<int64_t>::max());
  uint64_t magnitude = 0;
  for (; i < s.size(); ++i) {
    if (s[i] < '0' || s[i] > '9') return false;
    const uint64_t digit = static_cast<uint64_t>(s[i] - '0');
    if (magnitude > (limit - digit) / 10) return false;  // magnitude * 10 + digit would exceed limit
    magnitude = magnitude * 10 + digit;
  }
  if (!negative) {
    out = static_cast<int64_t>(magnitude);
  } else if (magnitude == limit) {
    out = std::numeric_limits<int64_t>::min();
  } else {
    out = -static_cast<int64_t>(magnitude);
  }
  return true;
}

}  // namespace mgroup
