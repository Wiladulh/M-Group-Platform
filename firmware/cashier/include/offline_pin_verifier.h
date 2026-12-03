#pragma once

#include <string>

#include "mgroup_member_cache.h"

bool verifyOfflinePin(const std::string& pin, const mgroup::CacheEntry& entry);
