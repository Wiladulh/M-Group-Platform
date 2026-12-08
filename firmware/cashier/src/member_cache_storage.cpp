#include "member_cache_storage.h"

#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include <Arduino.h>
#include <LittleFS.h>

#include <ArduinoJson.h>
#include <Preferences.h>
#include <esp_system.h>
#include <psa/crypto.h>

namespace {
constexpr char kCachePath[] = "/member-cache.dat";
constexpr char kTempPath[] = "/member-cache.tmp";
constexpr char kBackupPath[] = "/member-cache.bak";
constexpr size_t kNonceSize = 12;
constexpr size_t kTagSize = 16;
constexpr size_t kHeaderSize = 4 + kNonceSize + 4;
constexpr size_t kMaxCacheBytes = 64 * 1024;

psa_status_t initializeCrypto() {
  static const psa_status_t status = psa_crypto_init();
  return status;
}

void writeU32(uint8_t* out, uint32_t value) {
  out[0] = static_cast<uint8_t>(value >> 24);
  out[1] = static_cast<uint8_t>(value >> 16);
  out[2] = static_cast<uint8_t>(value >> 8);
  out[3] = static_cast<uint8_t>(value);
}

uint32_t readU32(const uint8_t* in) {
  return (static_cast<uint32_t>(in[0]) << 24) |
         (static_cast<uint32_t>(in[1]) << 16) |
         (static_cast<uint32_t>(in[2]) << 8) |
         static_cast<uint32_t>(in[3]);
}

bool readAll(File& file, std::vector<uint8_t>& bytes) {
  const size_t size = file.size();
  if (size < kHeaderSize + kTagSize || size > kMaxCacheBytes) return false;
  bytes.resize(size);
  return file.read(bytes.data(), size) == size;
}

psa_status_t importAesKey(const std::array<uint8_t, 32>& key, psa_key_usage_t usage,
                          psa_key_id_t& keyId) {
  psa_key_attributes_t attributes = PSA_KEY_ATTRIBUTES_INIT;
  psa_set_key_type(&attributes, PSA_KEY_TYPE_AES);
  psa_set_key_bits(&attributes, 256);
  psa_set_key_usage_flags(&attributes, usage);
  psa_set_key_algorithm(&attributes, PSA_ALG_GCM);
  const psa_status_t status = psa_import_key(&attributes, key.data(), key.size(), &keyId);
  psa_reset_key_attributes(&attributes);
  return status;
}
}  // namespace

bool MemberCacheStorage::begin(mgroup::MemberCache& cache) {
  Preferences keyStore;
  if (!keyStore.begin("mg-cache", false)) return false;
  const size_t keyLength = keyStore.getBytesLength("aes_key");
  if (keyLength == key_.size()) {
    if (keyStore.getBytes("aes_key", key_.data(), key_.size()) != key_.size()) {
      keyStore.end();
      return false;
    }
  } else {
    if (LittleFS.exists(kCachePath) || LittleFS.exists(kBackupPath) || keyLength != 0) {
      keyStore.end();
      return false;
    }
    esp_fill_random(key_.data(), key_.size());
    if (keyStore.putBytes("aes_key", key_.data(), key_.size()) != key_.size()) {
      keyStore.end();
      return false;
    }
  }
  keyStore.end();
  if (initializeCrypto() != PSA_SUCCESS) return false;
  keyReady_ = true;

  bool primaryExists = LittleFS.exists(kCachePath);
  const bool backupExists = LittleFS.exists(kBackupPath);
  if (!primaryExists && backupExists) {
    if (!LittleFS.rename(kBackupPath, kCachePath)) return false;
    primaryExists = true;
  }
  if (!primaryExists) {
    cache.clear();
    cache.setCacheVersion(0);
    LittleFS.remove(kTempPath);
    return true;
  }
  if (!loadFile(kCachePath, cache)) {
    cache.clear();
    cache.setCacheVersion(0);
    if (!LittleFS.exists(kBackupPath)) return false;
    LittleFS.remove(kCachePath);
    if (!LittleFS.rename(kBackupPath, kCachePath) || !loadFile(kCachePath, cache)) {
      cache.clear();
      cache.setCacheVersion(0);
      return false;
    }
  }
  LittleFS.remove(kBackupPath);
  LittleFS.remove(kTempPath);
  return true;
}

bool MemberCacheStorage::encrypt(const std::string& plaintext,
                                 std::vector<uint8_t>& output) const {
  if (!keyReady_ || initializeCrypto() != PSA_SUCCESS || plaintext.empty() ||
      plaintext.size() > kMaxCacheBytes - kHeaderSize - kTagSize) {
    return false;
  }

  output.assign(kHeaderSize + plaintext.size() + kTagSize, 0);
  std::memcpy(output.data(), "MGC1", 4);
  uint8_t* nonce = output.data() + 4;
  if (psa_generate_random(nonce, kNonceSize) != PSA_SUCCESS) return false;
  writeU32(output.data() + 4 + kNonceSize, static_cast<uint32_t>(plaintext.size()));

  psa_key_id_t keyId = 0;
  if (importAesKey(key_, PSA_KEY_USAGE_ENCRYPT, keyId) != PSA_SUCCESS) return false;
  size_t encryptedLength = 0;
  const psa_status_t status = psa_aead_encrypt(
      keyId, PSA_ALG_GCM, nonce, kNonceSize, output.data(), kHeaderSize,
      reinterpret_cast<const uint8_t*>(plaintext.data()), plaintext.size(),
      output.data() + kHeaderSize, plaintext.size() + kTagSize, &encryptedLength);
  psa_destroy_key(keyId);
  return status == PSA_SUCCESS && encryptedLength == plaintext.size() + kTagSize;
}

bool MemberCacheStorage::decrypt(const std::vector<uint8_t>& input,
                                 std::string& plaintext) const {
  if (!keyReady_ || initializeCrypto() != PSA_SUCCESS ||
      input.size() < kHeaderSize + kTagSize ||
      std::memcmp(input.data(), "MGC1", 4) != 0) {
    return false;
  }

  const uint32_t length = readU32(input.data() + 4 + kNonceSize);
  if (length == 0 || length > kMaxCacheBytes - kHeaderSize - kTagSize ||
      input.size() != kHeaderSize + static_cast<size_t>(length) + kTagSize) {
    return false;
  }

  std::vector<uint8_t> output(length);
  const uint8_t* nonce = input.data() + 4;
  const uint8_t* ciphertextAndTag = input.data() + kHeaderSize;
  psa_key_id_t keyId = 0;
  if (importAesKey(key_, PSA_KEY_USAGE_DECRYPT, keyId) != PSA_SUCCESS) return false;
  size_t plaintextLength = 0;
  const psa_status_t status = psa_aead_decrypt(
      keyId, PSA_ALG_GCM, nonce, kNonceSize, input.data(), kHeaderSize,
      ciphertextAndTag, static_cast<size_t>(length) + kTagSize,
      output.data(), output.size(), &plaintextLength);
  psa_destroy_key(keyId);
  if (status != PSA_SUCCESS || plaintextLength != length) return false;

  plaintext.assign(reinterpret_cast<const char*>(output.data()), plaintextLength);
  return true;
}

bool MemberCacheStorage::loadFile(const char* path, mgroup::MemberCache& cache) {
  File file = LittleFS.open(path, "r");
  if (!file) return false;
  std::vector<uint8_t> bytes;
  const bool readOk = readAll(file, bytes);
  file.close();
  if (!readOk) return false;

  std::string plaintext;
  if (!decrypt(bytes, plaintext)) return false;
  JsonDocument document;
  if (deserializeJson(document, plaintext) || !document["entries"].is<JsonArray>() ||
      !document["cache_version"].is<uint64_t>()) return false;
  JsonArrayConst entries = document["entries"].as<JsonArrayConst>();
  if (entries.size() > mgroup::MemberCache::kCapacity) return false;

  std::vector<mgroup::CacheEntry> decoded;
  decoded.reserve(entries.size());
  for (JsonVariantConst value : entries) {
    if (!value["uid"].is<const char*>() || !value["member_code"].is<const char*>() ||
        !value["name"].is<const char*>() ||
        !(value["pin_verifier"].is<const char*>() || value["pin_verifier"].isNull()) ||
        !(value["pin_salt"].is<const char*>() || value["pin_salt"].isNull()) ||
        !value["balance_snapshot"].is<int64_t>() ||
        !value["snapshot_ts"].is<int64_t>() || !value["offline_allowance"].is<int64_t>() ||
        !value["card_active"].is<bool>() || !value["local_fail_count"].is<uint32_t>() ||
        !value["entry_version"].is<uint64_t>()) return false;

    mgroup::CacheEntry entry;
    entry.uid = value["uid"].as<std::string>();
    entry.memberCode = value["member_code"].as<std::string>();
    entry.name = value["name"].as<std::string>();
    entry.pinVerifier = value["pin_verifier"].is<const char*>()
                            ? value["pin_verifier"].as<std::string>() : "";
    entry.pinSalt = value["pin_salt"].is<const char*>()
                        ? value["pin_salt"].as<std::string>() : "";
    entry.balanceSnapshot = value["balance_snapshot"].as<int64_t>();
    entry.snapshotTs = value["snapshot_ts"].as<int64_t>();
    entry.offlineAllowance = value["offline_allowance"].as<int64_t>();
    entry.cardActive = value["card_active"].as<bool>();
    entry.localFailCount = value["local_fail_count"].as<uint32_t>();
    entry.entryVersion = value["entry_version"].as<uint64_t>();
    const bool noVerifier = entry.pinVerifier.empty() && entry.pinSalt.empty();
    const bool validVerifier = entry.pinVerifier.size() == 64 && entry.pinSalt.size() == 32;
    if (entry.uid.empty() || entry.uid.size() > 32 || (!noVerifier && !validVerifier) ||
        entry.balanceSnapshot < 0 || entry.offlineAllowance < 0) {
      return false;
    }
    decoded.push_back(std::move(entry));
  }

  cache.clear();
  for (const auto& entry : decoded) {
    if (!cache.upsert(entry)) {
      cache.clear();
      return false;
    }
  }
  cache.setCacheVersion(document["cache_version"].as<uint64_t>());
  return true;
}

bool MemberCacheStorage::save(const mgroup::MemberCache& cache) {
  if (!keyReady_ || cache.size() > mgroup::MemberCache::kCapacity) return false;
  JsonDocument document;
  document["cache_version"] = cache.cacheVersion();
  JsonArray entries = document["entries"].to<JsonArray>();
  for (const auto& entry : cache.entries()) {
    JsonObject value = entries.add<JsonObject>();
    value["uid"] = entry.uid;
    value["member_code"] = entry.memberCode;
    value["name"] = entry.name;
    value["pin_verifier"] = entry.pinVerifier.empty() ? nullptr : entry.pinVerifier.c_str();
    value["pin_salt"] = entry.pinSalt.empty() ? nullptr : entry.pinSalt.c_str();
    value["balance_snapshot"] = entry.balanceSnapshot;
    value["snapshot_ts"] = entry.snapshotTs;
    value["offline_allowance"] = entry.offlineAllowance;
    value["card_active"] = entry.cardActive;
    value["local_fail_count"] = entry.localFailCount;
    value["entry_version"] = entry.entryVersion;
  }
  String json;
  if (serializeJson(document, json) == 0 || json.length() > kMaxCacheBytes) return false;

  std::vector<uint8_t> encrypted;
  if (!encrypt(std::string(json.c_str(), json.length()), encrypted)) return false;
  LittleFS.remove(kTempPath);
  File file = LittleFS.open(kTempPath, "w");
  if (!file) return false;
  const size_t written = file.write(encrypted.data(), encrypted.size());
  file.flush();
  const bool writeOk = written == encrypted.size() && file.size() == encrypted.size();
  file.close();
  if (!writeOk) {
    LittleFS.remove(kTempPath);
    return false;
  }

  File verifyFile = LittleFS.open(kTempPath, "r");
  std::vector<uint8_t> verifyBytes;
  const bool verifyRead = verifyFile && readAll(verifyFile, verifyBytes);
  if (verifyFile) verifyFile.close();
  std::string verified;
  if (!verifyRead || !decrypt(verifyBytes, verified) || verified != json.c_str()) {
    LittleFS.remove(kTempPath);
    return false;
  }
  LittleFS.remove(kBackupPath);
  if (LittleFS.exists(kCachePath) && !LittleFS.rename(kCachePath, kBackupPath)) {
    LittleFS.remove(kTempPath);
    return false;
  }
  if (!LittleFS.rename(kTempPath, kCachePath)) {
    if (LittleFS.exists(kBackupPath)) LittleFS.rename(kBackupPath, kCachePath);
    LittleFS.remove(kTempPath);
    return false;
  }

  File committedFile = LittleFS.open(kCachePath, "r");
  std::vector<uint8_t> committedBytes;
  const bool committedRead = committedFile && readAll(committedFile, committedBytes);
  if (committedFile) committedFile.close();
  std::string committedPlaintext;
  if (!committedRead || !decrypt(committedBytes, committedPlaintext) ||
      committedPlaintext != json.c_str()) {
    LittleFS.remove(kCachePath);
    if (LittleFS.exists(kBackupPath)) LittleFS.rename(kBackupPath, kCachePath);
    return false;
  }
  LittleFS.remove(kBackupPath);
  return true;
}
