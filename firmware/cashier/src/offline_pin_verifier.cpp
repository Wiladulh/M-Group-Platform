#include "offline_pin_verifier.h"

#include "mgroup_pin_verifier.h"

bool verifyOfflinePin(const std::string& pin, const mgroup::CacheEntry& entry) {
  return mgroup::verifyOfflinePin(entry, pin);
}
