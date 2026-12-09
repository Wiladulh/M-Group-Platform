#include "pending_queue_storage.h"

#include <limits>
#include <utility>

#include "mgroup_util.h"

namespace {
constexpr char kSlotA[] = "/pending-a.dat";
constexpr char kSlotB[] = "/pending-b.dat";
constexpr char kTemp[] = "/pending.tmp";
constexpr size_t kMaxSnapshotBytes = 256 * 1024;

bool parseUnsigned(const String& value, uint64_t& out) {
  if (value.isEmpty()) return false;
  uint64_t parsed = 0;
  for (size_t i = 0; i < value.length(); ++i) {
    const char c = value[i];
    if (c < '0' || c > '9') return false;
    const uint8_t digit = static_cast<uint8_t>(c - '0');
    if (parsed > (std::numeric_limits<uint64_t>::max() - digit) / 10ULL) return false;
    parsed = parsed * 10ULL + digit;
  }
  out = parsed;
  return true;
}

String readLine(File& file) {
  String line = file.readStringUntil('\n');
  if (line.endsWith("\r")) line.remove(line.length() - 1);
  return line;
}
}  // namespace

PendingQueueStorage::Snapshot PendingQueueStorage::readSnapshot(const char* path) const {
  Snapshot snapshot;
  File file = LittleFS.open(path, "r");
  if (!file) return snapshot;
  const size_t size = file.size();
  if (size == 0 || size > kMaxSnapshotBytes) {
    file.close();
    return snapshot;
  }

  String header = readLine(file);
  const int first = header.indexOf('|');
  const int second = first < 0 ? -1 : header.indexOf('|', first + 1);
  const int third = second < 0 ? -1 : header.indexOf('|', second + 1);
  if (first < 0 || second < 0 || third >= 0) {
    file.close();
    return snapshot;
  }

  uint64_t generation = 0;
  uint64_t count = 0;
  if (!parseUnsigned(header.substring(0, first), generation) ||
      !parseUnsigned(header.substring(first + 1, second), count) ||
      count > 500 || header.substring(second + 1) != "MGQ1") {
    file.close();
    return snapshot;
  }

  std::vector<std::string> lines;
  lines.reserve(static_cast<size_t>(count));
  while (file.available() && lines.size() < count) {
    String line = readLine(file);
    if (line.isEmpty()) {
      file.close();
      return snapshot;
    }
    lines.emplace_back(line.c_str());
  }
  String footer = readLine(file);
  const bool exact = lines.size() == count && footer.length() == 12 &&
                     footer.startsWith("CRC:") && !file.available();
  file.close();
  if (!exact) return snapshot;

  std::string payload;
  for (const auto& line : lines) {
    payload += line;
    payload.push_back('\n');
  }
  const String expected = footer.substring(4, 12);
  if (expected.length() != 8 || expected != String(mgroup::toHex8(mgroup::crc32(payload)).c_str())) {
    return snapshot;
  }

  snapshot.valid = true;
  snapshot.generation = generation;
  snapshot.lines = std::move(lines);
  return snapshot;
}

bool PendingQueueStorage::writeSnapshot(const char* path, uint64_t generation,
                                        const std::vector<std::string>& lines) const {
  std::string payload;
  for (const auto& line : lines) {
    payload += line;
    payload.push_back('\n');
  }
  const String header = String(static_cast<unsigned long long>(generation)) + "|" +
                        String(static_cast<unsigned long long>(lines.size())) + "|MGQ1\n";
  const String footer = "CRC:" + String(mgroup::toHex8(mgroup::crc32(payload)).c_str()) + "\n";

  LittleFS.remove(kTemp);
  File file = LittleFS.open(kTemp, "w");
  if (!file) return false;
  const size_t expected = header.length() + payload.size() + footer.length();
  const size_t headerWritten = file.print(header);
  const size_t bodyWritten = file.write(reinterpret_cast<const uint8_t*>(payload.data()), payload.size());
  const size_t footerWritten = file.print(footer);
  file.flush();
  const bool writeOk = headerWritten == header.length() &&
                       bodyWritten == payload.size() && footerWritten == footer.length() &&
                       file.size() == expected;
  file.close();
  if (!writeOk) {
    LittleFS.remove(kTemp);
    return false;
  }

  Snapshot verify = readSnapshot(kTemp);
  if (!verify.valid || verify.generation != generation || verify.lines != lines) {
    LittleFS.remove(kTemp);
    return false;
  }
  LittleFS.remove(path);
  if (!LittleFS.rename(kTemp, path)) {
    LittleFS.remove(kTemp);
    return false;
  }
  Snapshot committed = readSnapshot(path);
  return committed.valid && committed.generation == generation && committed.lines == lines;
}

bool PendingQueueStorage::begin(mgroup::PendingQueue& queue, bool allowFormatIfUnmounted) {
  if (!LittleFS.begin(false)) {
    if (!allowFormatIfUnmounted || !LittleFS.begin(true)) {
      Serial.println("LittleFS mount failed; queue storage unavailable");
      return false;
    }
    Serial.println("Fresh device LittleFS formatted");
  }
  Snapshot a = readSnapshot(kSlotA);
  Snapshot b = readSnapshot(kSlotB);
  const Snapshot* selected = nullptr;
  if (a.valid && b.valid) {
    selected = a.generation >= b.generation ? &a : &b;
    activeSlot_ = selected == &a ? 0 : 1;
  } else if (a.valid) {
    selected = &a;
    activeSlot_ = 0;
  } else if (b.valid) {
    selected = &b;
    activeSlot_ = 1;
  }

  if (selected == nullptr) {
    // Do not silently initialize an empty queue when persisted data exists but
    // neither redundant snapshot can be validated.
    if (LittleFS.exists(kSlotA) || LittleFS.exists(kSlotB)) {
      Serial.println("Both persistent queue snapshots are invalid; refusing to overwrite");
      return false;
    }
    generation_ = 0;
    corruptRecords_ = 0;
    return true;
  }
  generation_ = selected->generation;
  corruptRecords_ = queue.load(selected->lines);
  if (corruptRecords_ != 0) {
    // A partial financial queue must never be treated as recovered. Keep the
    // on-disk snapshots untouched and discard the partial in-memory view.
    queue.load({});
    Serial.printf("Persistent queue contains %u invalid records; refusing recovery\\n",
                  static_cast<unsigned>(corruptRecords_));
    return false;
  }
  return true;
}

bool PendingQueueStorage::save(const mgroup::PendingQueue& queue) {
  if (generation_ == std::numeric_limits<uint64_t>::max()) return false;
  const uint8_t targetSlot = activeSlot_ == 0 ? 1 : 0;
  const char* target = targetSlot == 0 ? kSlotA : kSlotB;
  if (!writeSnapshot(target, generation_ + 1, queue.serialize())) return false;
  activeSlot_ = targetSlot;
  ++generation_;
  return true;
}
