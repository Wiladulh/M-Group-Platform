#pragma once
#include <Preferences.h>
#include <WebServer.h>

// Rute tambahan Local Setup Portal Cashier (P-01). Dipasang lewat WiFiManager::setWebServerCallback.
// Portal hanya bisa dibuka lewat AP dengan Setup Code, sehingga kedua rute ikut terlindungi.
namespace cashier_portal {

// GET/POST /berkas  : unggah berkas mgroup-<device_id>.json, lalu simpan dan restart.
// GET/POST /alamat  : ganti server_url (dan cadangan). Test Connection wajib lulus sebelum simpan.
void registerRoutes(WebServer* server, Preferences& prefs);

}  // namespace cashier_portal
