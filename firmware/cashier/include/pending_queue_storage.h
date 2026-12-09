#pragma once

#include <Arduino.h>
#include <LittleFS.h>

#include "mgroup_pending_queue.h"

class PendingQueueStorage {
 public:
  bool begin(mgroup::PendingQueue& queue, bool allowFormatIfUnmounted = false);
  bool save(const mgroup::PendingQueue& queue);
  uint64_t generation() const { return generation_; }
  size_t corruptRecords() const { return corruptRecords_; }

 private:
  struct Snapshot {
    bool valid = false;
    uint64_t generation = 0;
    size_t corrupt = 0;
    std::vector<std::string> lines;
  };

  Snapshot readSnapshot(const char* path) const;
  bool writeSnapshot(const char* path, uint64_t generation,
                     const std::vector<std::string>& lines) const;

  uint64_t generation_ = 0;
  uint8_t activeSlot_ = 0;
  size_t corruptRecords_ = 0;
};
