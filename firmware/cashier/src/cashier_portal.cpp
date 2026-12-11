#include "cashier_portal.h"

#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>

#include <algorithm>
#include <string>

#include "mgroup_credentials.h"

namespace cashier_portal {
namespace {

// Isi berkas dikumpulkan di RAM dan dihapus setelah diproses. Tidak pernah ditulis ke log.
std::string uploadBuffer;
bool uploadTooLarge = false;

String htmlEscape(const String& text) {
  String out;
  for (size_t i = 0; i < text.length(); ++i) {
    char c = text[i];
    switch (c) {
      case '&': out += "&amp;"; break;
      case '<': out += "&lt;"; break;
      case '>': out += "&gt;"; break;
      case '"': out += "&quot;"; break;
      case '\'': out += "&#39;"; break;
      default: out += c;
    }
  }
  return out;
}

void sendPage(WebServer* server, int status, const String& title, const String& message) {
  String html =
      "<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
      "<title>" + htmlEscape(title) + "</title>"
      "<style>body{font-family:sans-serif;margin:16px}button,input{font-size:16px;width:100%;"
      "box-sizing:border-box;margin:8px 0;padding:8px}</style></head><body>"
      "<h2>" + htmlEscape(title) + "</h2><p>" + htmlEscape(message) + "</p>"
      "<p><a href='/'>Kembali ke menu</a></p></body></html>";
  server->send(status, "text/html", html);
}

String uploadForm() {
  return String(
      "<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
      "<title>Unggah berkas</title><style>body{font-family:sans-serif;margin:16px}"
      "button,input{font-size:16px;width:100%;box-sizing:border-box;margin:8px 0;padding:8px}"
      "</style></head><body><h2>Unggah berkas konfigurasi</h2>"
      "<p>Pilih berkas mgroup-&lt;device_id&gt;.json dari server. Berkas berisi Device Key; "
      "hapus dari komputer setelah berhasil.</p>"
      "<form method=POST action='/berkas' enctype='multipart/form-data'>"
      "<input type=file name=berkas accept='.json,application/json' required>"
      "<button type=submit>Unggah dan simpan</button></form></body></html>");
}

String addressForm(Preferences& prefs) {
  return String(
      "<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
      "<title>Ganti alamat server</title><style>body{font-family:sans-serif;margin:16px}"
      "button,input{font-size:16px;width:100%;box-sizing:border-box;margin:8px 0;padding:8px}"
      "</style></head><body><h2>Ganti alamat server</h2>"
      "<p>Alamat disimpan hanya jika Test Connection berhasil. Sertakan port jika perlu, "
      "misalnya http://10.0.0.5:8000.</p>"
      "<form method=POST action='/alamat'>"
      "<label>Server URL</label><input name=server_url required value='" +
      htmlEscape(prefs.getString("server_url", "")) + "'>"
      "<label>Server URL cadangan (opsional)</label><input name=server_url_fallback value='" +
      htmlEscape(prefs.getString("server_url_fallback", "")) + "'>"
      "<button type=submit>Test Connection dan simpan</button></form></body></html>");
}

// Mengirim GET /api/v1/device/config ke alamat baru memakai Device ID dan Device Key yang tersimpan.
bool testConnection(const String& url, const String& deviceId, const String& token,
                    const String& caCertificate, String& reason) {
  if (WiFi.status() != WL_CONNECTED) {
    reason = "Perangkat belum tersambung ke WiFi";
    return false;
  }
  HTTPClient http;
  WiFiClient plainClient;
  WiFiClientSecure tlsClient;
  const String endpoint = url + "/api/v1/device/config";
  bool started = false;
  if (url.startsWith("https://")) {
    if (caCertificate.length() == 0) {
      reason = "Root CA belum tersimpan untuk HTTPS";
      return false;
    }
    tlsClient.setCACert(caCertificate.c_str());
    started = http.begin(tlsClient, endpoint);
  } else {
    started = http.begin(plainClient, endpoint);
  }
  if (!started) {
    reason = "Alamat tidak bisa dibuka";
    return false;
  }
  http.setConnectTimeout(4000);
  http.setTimeout(5000);
  http.addHeader("Accept", "application/json");
  http.addHeader("Authorization", "Bearer " + token);
  http.addHeader("X-Device-Id", deviceId);
  const int status = http.GET();
  http.end();
  if (status == 200) return true;
  if (status == 401 || status == 403) {
    reason = "Server ditemukan, tetapi Device ID atau Device Key ditolak";
  } else if (status > 0) {
    reason = "Server menjawab HTTP " + String(status);
  } else {
    reason = "Tidak bisa terhubung ke server";
  }
  return false;
}

void handleUploadChunk(WebServer* server) {
  HTTPUpload& upload = server->upload();
  if (upload.status == UPLOAD_FILE_START) {
    uploadBuffer.clear();
    uploadTooLarge = false;
  } else if (upload.status == UPLOAD_FILE_WRITE) {
    if (uploadBuffer.size() + upload.currentSize > mgroup::kCredentialMaxBytes) {
      uploadTooLarge = true;
    } else {
      uploadBuffer.append(reinterpret_cast<const char*>(upload.buf), upload.currentSize);
    }
  } else if (upload.status == UPLOAD_FILE_ABORTED) {
    uploadBuffer.clear();
    uploadTooLarge = false;
  }
}

void handleUploadComplete(WebServer* server, Preferences& prefs) {
  std::string text;
  text.swap(uploadBuffer);
  const bool tooLarge = uploadTooLarge;
  uploadTooLarge = false;
  if (tooLarge) {
    sendPage(server, 400, "Berkas ditolak", "Berkas terlalu besar");
    return;
  }
  if (text.empty()) {
    sendPage(server, 400, "Berkas ditolak", "Pilih berkas konfigurasi terlebih dahulu");
    return;
  }
  mgroup::CredentialFields fields;
  std::string reason = mgroup::parseCredentialJson(text, fields);
  if (reason.empty()) reason = mgroup::validateCredentialFields(fields, "cashier");
  std::fill(text.begin(), text.end(), '\0');  // hapus salinan Device Key dari RAM
  if (!reason.empty()) {
    sendPage(server, 400, "Berkas ditolak", String(reason.c_str()));
    return;
  }
  prefs.putString("server_url", fields.serverUrl.c_str());
  prefs.putString("server_url_fallback", fields.serverUrlFallback.c_str());
  prefs.putString("device_id", fields.deviceId.c_str());
  prefs.putString("device_token", fields.deviceKey.c_str());
  sendPage(server, 200, "Berkas diterima", "Konfigurasi disimpan. Perangkat akan restart.");
  delay(1500);
  ESP.restart();
}

void handleAddressSave(WebServer* server, Preferences& prefs) {
  String url = server->arg("server_url");
  url.trim();
  while (url.endsWith("/")) url.remove(url.length() - 1);
  String fallback = server->arg("server_url_fallback");
  fallback.trim();
  while (fallback.endsWith("/")) fallback.remove(fallback.length() - 1);

  if (!mgroup::isValidServerUrl(std::string(url.c_str()))) {
    sendPage(server, 400, "Alamat ditolak", "Server URL harus diawali http:// atau https://");
    return;
  }
  if (fallback.length() > 0 && !mgroup::isValidServerUrl(std::string(fallback.c_str()))) {
    sendPage(server, 400, "Alamat ditolak", "Server URL cadangan tidak valid");
    return;
  }
  const String deviceId = prefs.getString("device_id", "");
  const String token = prefs.getString("device_token", "");
  if (deviceId.length() == 0 || token.length() == 0) {
    sendPage(server, 409, "Belum dikonfigurasi", "Unggah berkas konfigurasi terlebih dahulu");
    return;
  }
  String reason;
  if (!testConnection(url, deviceId, token, prefs.getString("tls_ca", ""), reason)) {
    sendPage(server, 400, "Test Connection gagal",
             reason + ". Alamat lama tetap dipakai.");
    return;
  }
  prefs.putString("server_url", url);
  prefs.putString("server_url_fallback", fallback);
  sendPage(server, 200, "Alamat disimpan", "Test Connection berhasil. Perangkat akan restart.");
  delay(1500);
  ESP.restart();
}

}  // namespace

void registerRoutes(WebServer* server, Preferences& prefs) {
  if (server == nullptr) return;
  server->on("/berkas", HTTP_GET, [server]() { server->send(200, "text/html", uploadForm()); });
  server->on(
      "/berkas", HTTP_POST, [server, &prefs]() { handleUploadComplete(server, prefs); },
      [server]() { handleUploadChunk(server); });
  server->on("/alamat", HTTP_GET,
             [server, &prefs]() { server->send(200, "text/html", addressForm(prefs)); });
  server->on("/alamat", HTTP_POST, [server, &prefs]() { handleAddressSave(server, prefs); });
}

}  // namespace cashier_portal
