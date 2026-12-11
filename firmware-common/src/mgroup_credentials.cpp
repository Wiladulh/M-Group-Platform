#include "mgroup_credentials.h"

#include <cctype>
#include <cstdlib>

namespace mgroup {

namespace {

constexpr size_t kDeviceKeyLength = 43;  // token_urlsafe(32) on the server
constexpr size_t kDeviceIdMaxLength = 12;  // keeps txn_uuid within 36 characters (R-01)

struct Cursor {
  const std::string& s;
  size_t i = 0;

  void skipSpace() {
    while (i < s.size() && std::isspace(static_cast<unsigned char>(s[i]))) ++i;
  }
  bool at(char c) const { return i < s.size() && s[i] == c; }
};

bool parseString(Cursor& c, std::string& out) {
  if (!c.at('"')) return false;
  ++c.i;
  out.clear();
  while (c.i < c.s.size()) {
    char ch = c.s[c.i++];
    if (ch == '"') return true;
    if (static_cast<unsigned char>(ch) < 0x20) return false;  // control characters are not allowed
    if (ch != '\\') {
      out.push_back(ch);
      continue;
    }
    if (c.i >= c.s.size()) return false;
    char esc = c.s[c.i++];
    switch (esc) {
      case '"': out.push_back('"'); break;
      case '\\': out.push_back('\\'); break;
      case '/': out.push_back('/'); break;
      case 'n': out.push_back('\n'); break;
      case 't': out.push_back('\t'); break;
      case 'r': out.push_back('\r'); break;
      case 'b': out.push_back('\b'); break;
      case 'f': out.push_back('\f'); break;
      case 'u': {
        if (c.i + 4 > c.s.size()) return false;
        unsigned code = 0;
        for (int k = 0; k < 4; ++k) {
          char h = c.s[c.i++];
          if (!std::isxdigit(static_cast<unsigned char>(h))) return false;
          code = code * 16 + static_cast<unsigned>(std::isdigit(static_cast<unsigned char>(h))
                                                       ? h - '0'
                                                       : std::tolower(static_cast<unsigned char>(h)) - 'a' + 10);
        }
        if (code > 0x7F) return false;  // the file only needs ASCII
        out.push_back(static_cast<char>(code));
        break;
      }
      default:
        return false;
    }
  }
  return false;  // unterminated string
}

// Reads a scalar that is not a string (number, true, false, null) as raw text.
bool parseBareScalar(Cursor& c, std::string& raw) {
  size_t start = c.i;
  while (c.i < c.s.size() && c.s[c.i] != ',' && c.s[c.i] != '}' &&
         !std::isspace(static_cast<unsigned char>(c.s[c.i]))) {
    ++c.i;
  }
  raw = c.s.substr(start, c.i - start);
  return !raw.empty() && raw != "{" && raw != "[";
}

}  // namespace

std::string parseCredentialJson(const std::string& text, CredentialFields& out) {
  const std::string bad = "Isi berkas tidak bisa dibaca";
  if (text.size() > kCredentialMaxBytes) return "Berkas terlalu besar";
  Cursor c{text};
  c.skipSpace();
  if (!c.at('{')) return bad;
  ++c.i;
  CredentialFields fields;
  c.skipSpace();
  if (c.at('}')) return "Berkas kosong";
  while (true) {
    c.skipSpace();
    std::string key;
    if (!parseString(c, key)) return bad;
    c.skipSpace();
    if (!c.at(':')) return bad;
    ++c.i;
    c.skipSpace();
    if (c.at('"')) {
      std::string value;
      if (!parseString(c, value)) return bad;
      if (key == "device_type") fields.deviceType = value;
      else if (key == "device_id") fields.deviceId = value;
      else if (key == "device_key") fields.deviceKey = value;
      else if (key == "server_url") fields.serverUrl = value;
      else if (key == "server_url_fallback") fields.serverUrlFallback = value;
    } else if (c.at('{') || c.at('[')) {
      return "Format berkas tidak dikenal";
    } else {
      std::string raw;
      if (!parseBareScalar(c, raw)) return bad;
      if (key == "schema_version") {
        char* end = nullptr;
        long v = std::strtol(raw.c_str(), &end, 10);
        if (end == raw.c_str() || *end != '\0' || v < 0 || v > 1000000) return bad;
        fields.schemaVersion = static_cast<int>(v);
      }
    }
    c.skipSpace();
    if (c.at(',')) {
      ++c.i;
      continue;
    }
    if (c.at('}')) {
      ++c.i;
      break;
    }
    return bad;
  }
  c.skipSpace();
  if (c.i != text.size()) return bad;
  out = fields;
  return "";
}

std::string validateCredentialFields(const CredentialFields& f, const std::string& expectedType) {
  if (f.schemaVersion != 1) return "Versi berkas tidak didukung";
  if (f.deviceType != expectedType) {
    return "Berkas untuk " + f.deviceType + ", bukan " + expectedType;
  }
  if (!isValidDeviceId(f.deviceId)) return "Device ID tidak valid";
  if (!isValidDeviceKey(f.deviceKey)) return "Device Key tidak valid";
  if (!isValidServerUrl(f.serverUrl)) return "Server URL harus diawali http:// atau https://";
  if (!f.serverUrlFallback.empty() && !isValidServerUrl(f.serverUrlFallback)) {
    return "Server URL cadangan tidak valid";
  }
  return "";
}

bool isValidDeviceId(const std::string& id) {
  if (id.size() > kDeviceIdMaxLength || id.size() < 7) return false;
  if (id.compare(0, 4, "CSH-") != 0 && id.compare(0, 4, "VND-") != 0) return false;
  size_t digits = id.size() - 4;
  if (digits < 3) return false;
  for (size_t i = 4; i < id.size(); ++i) {
    if (!std::isdigit(static_cast<unsigned char>(id[i]))) return false;
  }
  return true;
}

bool isValidDeviceKey(const std::string& key) {
  if (key.size() != kDeviceKeyLength) return false;
  for (char ch : key) {
    bool ok = std::isalnum(static_cast<unsigned char>(ch)) || ch == '-' || ch == '_';
    if (!ok) return false;
  }
  return true;
}

bool isValidServerUrl(const std::string& url) {
  std::string rest;
  if (url.compare(0, 7, "http://") == 0) {
    rest = url.substr(7);
  } else if (url.compare(0, 8, "https://") == 0) {
    rest = url.substr(8);
  } else {
    return false;
  }
  if (rest.empty() || rest[0] == '/') return false;  // needs a host
  for (char ch : url) {
    if (std::isspace(static_cast<unsigned char>(ch)) || static_cast<unsigned char>(ch) < 0x21) return false;
  }
  return true;
}

}  // namespace mgroup
