#pragma once

#include <array>
#include <cstdint>

#include "mgroup_member_cache.h"

class MemberCacheStorage {
 public:
  bool begin(mgroup::MemberCache& cache);
  bool save(const mgroup::MemberCache& cache);

 private:
  bool loadFile(const char* path, mgroup::MemberCache& cache);
  bool encrypt(const std::string& plaintext, std::vector<uint8_t>& output) const;
  bool decrypt(const std::vector<uint8_t>& input, std::string& plaintext) const;

  std::array<uint8_t, 32> key_{};
  bool keyReady_ = false;
};
