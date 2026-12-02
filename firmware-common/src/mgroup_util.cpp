#include "mgroup_util.h"

#include <cctype>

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

}  // namespace mgroup
