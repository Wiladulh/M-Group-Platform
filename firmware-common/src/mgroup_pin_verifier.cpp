#include "mgroup_pin_verifier.h"

#include <array>

namespace mgroup {

namespace {

constexpr std::array<uint32_t, 64> kRoundConstants = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

inline uint32_t rotr(uint32_t value, unsigned bits) {
  return (value >> bits) | (value << (32 - bits));
}

}  // namespace

std::vector<uint8_t> sha256(const std::vector<uint8_t>& data) {
  std::array<uint32_t, 8> state = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                   0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};

  // Padding: 0x80, zeros up to 56 mod 64, then the 64-bit big-endian bit length.
  std::vector<uint8_t> message = data;
  const uint64_t bitLength = static_cast<uint64_t>(data.size()) * 8;
  message.push_back(0x80);
  while (message.size() % 64 != 56) message.push_back(0);
  for (int shift = 56; shift >= 0; shift -= 8) {
    message.push_back(static_cast<uint8_t>(bitLength >> shift));
  }

  for (size_t offset = 0; offset < message.size(); offset += 64) {
    std::array<uint32_t, 64> w{};
    for (size_t i = 0; i < 16; ++i) {
      const size_t p = offset + 4 * i;
      w[i] = (static_cast<uint32_t>(message[p]) << 24) |
             (static_cast<uint32_t>(message[p + 1]) << 16) |
             (static_cast<uint32_t>(message[p + 2]) << 8) | static_cast<uint32_t>(message[p + 3]);
    }
    for (size_t i = 16; i < 64; ++i) {
      const uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
      const uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }

    uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
    uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
    for (size_t i = 0; i < 64; ++i) {
      const uint32_t s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const uint32_t choose = (e & f) ^ (~e & g);
      const uint32_t t1 = h + s1 + choose + kRoundConstants[i] + w[i];
      const uint32_t s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const uint32_t majority = (a & b) ^ (a & c) ^ (b & c);
      const uint32_t t2 = s0 + majority;
      h = g;
      g = f;
      f = e;
      e = d + t1;
      d = c;
      c = b;
      b = a;
      a = t1 + t2;
    }
    state[0] += a;
    state[1] += b;
    state[2] += c;
    state[3] += d;
    state[4] += e;
    state[5] += f;
    state[6] += g;
    state[7] += h;
  }

  std::vector<uint8_t> digest(32);
  for (size_t i = 0; i < 8; ++i) {
    digest[4 * i] = static_cast<uint8_t>(state[i] >> 24);
    digest[4 * i + 1] = static_cast<uint8_t>(state[i] >> 16);
    digest[4 * i + 2] = static_cast<uint8_t>(state[i] >> 8);
    digest[4 * i + 3] = static_cast<uint8_t>(state[i]);
  }
  return digest;
}

std::vector<uint8_t> hmacSha256(const std::vector<uint8_t>& key, const std::vector<uint8_t>& message) {
  constexpr size_t kBlock = 64;
  std::vector<uint8_t> keyBlock = key;
  if (keyBlock.size() > kBlock) keyBlock = sha256(keyBlock);
  keyBlock.resize(kBlock, 0);

  std::vector<uint8_t> inner(kBlock + message.size());
  std::vector<uint8_t> outer(kBlock + 32);
  for (size_t i = 0; i < kBlock; ++i) {
    inner[i] = keyBlock[i] ^ 0x36;
    outer[i] = keyBlock[i] ^ 0x5c;
  }
  for (size_t i = 0; i < message.size(); ++i) inner[kBlock + i] = message[i];
  const std::vector<uint8_t> innerDigest = sha256(inner);
  for (size_t i = 0; i < 32; ++i) outer[kBlock + i] = innerDigest[i];
  return sha256(outer);
}

std::vector<uint8_t> pbkdf2HmacSha256(const std::string& password, const std::vector<uint8_t>& salt,
                                      uint32_t iterations, size_t dkLen) {
  if (iterations == 0) return {};
  const std::vector<uint8_t> key(password.begin(), password.end());
  std::vector<uint8_t> output;
  output.reserve(dkLen);

  for (uint32_t block = 1; output.size() < dkLen; ++block) {
    std::vector<uint8_t> seed = salt;
    seed.push_back(static_cast<uint8_t>(block >> 24));
    seed.push_back(static_cast<uint8_t>(block >> 16));
    seed.push_back(static_cast<uint8_t>(block >> 8));
    seed.push_back(static_cast<uint8_t>(block));

    std::vector<uint8_t> u = hmacSha256(key, seed);
    std::vector<uint8_t> t = u;
    for (uint32_t i = 1; i < iterations; ++i) {
      u = hmacSha256(key, u);
      for (size_t j = 0; j < t.size(); ++j) t[j] ^= u[j];
    }
    for (size_t j = 0; j < t.size() && output.size() < dkLen; ++j) output.push_back(t[j]);
  }
  return output;
}

namespace {

int hexValue(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

}  // namespace

bool hexDecode(const std::string& hex, std::vector<uint8_t>& out) {
  out.clear();
  if (hex.size() % 2 != 0) return false;
  out.reserve(hex.size() / 2);
  for (size_t i = 0; i < hex.size(); i += 2) {
    const int high = hexValue(hex[i]);
    const int low = hexValue(hex[i + 1]);
    if (high < 0 || low < 0) {
      out.clear();
      return false;
    }
    out.push_back(static_cast<uint8_t>((high << 4) | low));
  }
  return true;
}

bool verifyOfflinePin(const CacheEntry& entry, const std::string& pin) {
  if (entry.pinVerifier.empty() || entry.pinSalt.empty()) return false;
  std::vector<uint8_t> salt;
  std::vector<uint8_t> expected;
  if (!hexDecode(entry.pinSalt, salt) || !hexDecode(entry.pinVerifier, expected)) return false;
  if (expected.size() != kOfflineVerifierBytes) return false;

  const std::vector<uint8_t> derived =
      pbkdf2HmacSha256(pin, salt, kOfflinePbkdf2Iterations, kOfflineVerifierBytes);
  // Constant-time comparison: every byte is examined regardless of where the first mismatch is.
  uint8_t difference = 0;
  for (size_t i = 0; i < kOfflineVerifierBytes; ++i) difference |= derived[i] ^ expected[i];
  return difference == 0;
}

bool verifyCachedPin(const MemberCache& cache, const std::string& uid, const std::string& pin) {
  const CacheEntry* entry = cache.find(uid);
  return entry != nullptr && verifyOfflinePin(*entry, pin);
}

}  // namespace mgroup
