// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Rozszerzenie supla-device dla Linuksa: usuwanie pojedynczych kanałów w SUPLA Cloud.
//
// 1. Flagi urządzenia (gdy w konfiguracji `m2s: {channel_deletion: true}`):
//    - SUPLA_DEVICE_FLAG_ALWAYS_ALLOW_CHANNEL_DELETION: Cloud pozwala usunąć każdy kanał bramki,
//    - SUPLA_DEVICE_FLAG_BLOCK_ADDING_CHANNELS_AFTER_DELETION: po usunięciu kanału serwer nie dopisze
//      go z powrotem przy następnej rejestracji (bez tej flagi usunięty kanał wróciłby jako NOWY,
//      bez historii), tylko odpowie konfliktem z raportem kanałów - do pierwszej udanej rejestracji.
//    Serwer zapisuje flagi przy udanej rejestracji i łączy je (OR) z dotychczasowymi - nie da się ich
//    potem zdjąć (supla-cloud: procedura supla_update_iodevice).
// 2. Raport konfliktu (zawsze): rejestracja odrzucona z „Channel conflict” przychodzi z raportem
//    kanałów (TSD_SuplaRegisterDeviceResult_B, protokół >= 25). Rozszerzenie NIE usuwa niczego samo:
//    zapisuje fakty z raportu do pliku conflict-report.json, a decyzję podejmuje łącznik (bridge),
//    który zna urządzenia i blokadę kanałów.
// 3. Stan rejestracji (zawsze): po udanej rejestracji i przy zmianie stanu połączenia plik
//    supla-status.json z numerami i typami wysłanych kanałów - po nim łącznik wie, które kanały
//    serwer przyjął.
//
// Oba pliki mają pole `identity`: 16 znaków szesnastkowych SHA-256 z nazwy serwera (małymi literami)
// i GUID - łącznik wycofuje kanały tylko na podstawie raportu od tego samego serwera i tożsamości,
// dla których wcześniej zapisał przyjęte kanały (po zmianie serwera albo GUID inny serwer nie zna
// tych kanałów, więc ich brak w raporcie nie znaczy, że ktoś je usunął). Pole `server` - nazwa serwera
// (tylko litery, cyfry, „.” i „-”), do diagnostyki.
//
// Katalog plików: zmienna M2S_SUPLA_STATUS_DIR (entrypoint ustawia katalog pliku konfiguracji).
// Plik konfiguracji z opcją `m2s`: zmienna M2S_SUPLA_CONFIG. Brak opcji = flagi wyłączone.

#include <SuplaDevice.h>
#include <supla-common/proto.h>
#include <supla/channels/channel.h>
#include <supla/device/channel_conflict_resolver.h>
#include <supla/device/register_device.h>
#include <supla/element.h>
#include <supla/log_wrapper.h>
#include <supla/sha256.h>
#include <yaml-cpp/yaml.h>

#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <exception>
#include <string>
#include <vector>

namespace {

constexpr int32_t kDeletionFlags =
    SUPLA_DEVICE_FLAG_ALWAYS_ALLOW_CHANNEL_DELETION |
    SUPLA_DEVICE_FLAG_BLOCK_ADDING_CHANNELS_AFTER_DELETION;

struct LocalChannel {
  int number;
  uint32_t type;
};

std::vector<LocalChannel> localChannels() {
  std::vector<LocalChannel> result;
  for (auto channel = Supla::Channel::Begin(); channel != nullptr;
       channel = channel->next()) {
    if (channel->getChannelNumber() >= 0) {
      result.push_back({channel->getChannelNumber(), channel->getChannelType()});
    }
  }
  return result;
}

std::string channelsJson(const std::vector<LocalChannel> &channels) {
  std::string out = "[";
  for (size_t i = 0; i < channels.size(); i++) {
    char item[64];
    snprintf(item, sizeof(item), "%s{\"number\": %d, \"type\": %u}",
             i ? ", " : "", channels[i].number,
             static_cast<unsigned>(channels[i].type));
    out += item;
  }
  return out + "]";
}

std::string numbersJson(const std::vector<int> &numbers) {
  std::string out = "[";
  for (size_t i = 0; i < numbers.size(); i++) {
    out += (i ? ", " : "") + std::to_string(numbers[i]);
  }
  return out + "]";
}

// Nazwa serwera do JSON: tylko litery, cyfry, „.” i „-” (małymi literami), najwyżej 100 znaków.
std::string serverName() {
  std::string out;
  const char *server = Supla::RegisterDevice::getServerName();
  for (size_t i = 0; server != nullptr && server[i] != '\0' && out.size() < 100; i++) {
    unsigned char c = static_cast<unsigned char>(server[i]);
    if (isalnum(c) || c == '.' || c == '-') {
      out += static_cast<char>(tolower(c));
    }
  }
  return out;
}

// Skrót serwera i GUID: pierwsze 8 bajtów SHA-256(serwer, 0, GUID) szesnastkowo.
std::string identityHash() {
  std::string server = serverName();
  Supla::Sha256 hash;
  hash.update(reinterpret_cast<const uint8_t *>(server.data()),
              static_cast<int>(server.size()));
  const uint8_t zero = 0;
  hash.update(&zero, 1);
  hash.update(reinterpret_cast<const uint8_t *>(Supla::RegisterDevice::getGUID()),
              SUPLA_GUID_SIZE);
  uint8_t digest[32] = {};
  hash.digest(digest, sizeof(digest));
  char text[17];
  for (int i = 0; i < 8; i++) {
    snprintf(text + 2 * i, 3, "%02x", digest[i]);
  }
  return text;
}

// Wspólne pola obu plików: "identity" i "server" (z przecinkiem i spacją na końcu).
std::string identityJson() {
  return "\"identity\": \"" + identityHash() + "\", \"server\": \"" +
         serverName() + "\", ";
}

class M2sDevice : public Supla::Element,
                  public Supla::Device::ChannelConflictResolver {
 public:
  M2sDevice() {
    const char *dir = getenv("M2S_SUPLA_STATUS_DIR");
    if (dir != nullptr && dir[0] != '\0') {
      statusDir = dir;
    }
  }

  void onInit() override {
    // Jak w multi_ds_handler_base.cpp: flagi i resolver dopiero przy inicjalizacji elementów
    // (SuplaDevice.begin), przed pierwszą rejestracją.
    deletionEnabled = readDeletionOption();
    if (deletionEnabled) {
      SuplaDevice.addFlags(kDeletionFlags);
      SUPLA_LOG_INFO(
          "M2S: channel deletion enabled - device flags 0x%X "
          "(ALWAYS_ALLOW_CHANNEL_DELETION | BLOCK_ADDING_CHANNELS_AFTER_DELETION)",
          static_cast<unsigned>(kDeletionFlags));
    } else {
      SUPLA_LOG_INFO("M2S: channel deletion flags not requested");
    }
    // addChannelConflictResolver, nie setChannelConflictResolver - ten drugi czyści listę.
    SuplaDevice.addChannelConflictResolver(this);
    if (statusDir.empty()) {
      SUPLA_LOG_WARNING(
          "M2S: M2S_SUPLA_STATUS_DIR not set - conflict report and "
          "registration status will not be written");
    }
  }

  void onRegistered(Supla::Protocol::SuplaSrpc *suplaSrpc) override {
    Element::onRegistered(suplaSrpc);
    lastStatus = STATUS_REGISTERED_AND_READY;
    writeStatus(STATUS_REGISTERED_AND_READY, true);
  }

  void iterateAlways() override {
    int8_t status = SuplaDevice.getCurrentStatus();
    if (status == lastStatus) {
      return;
    }
    lastStatus = status;
    // Udaną rejestrację zapisuje onRegistered; tu odmowy serwera i utrata połączenia.
    if (status == STATUS_SERVER_DISCONNECTED ||
        (status >= STATUS_TEMPORARILY_UNAVAILABLE &&
         status <= STATUS_COUNTRY_REJECTED)) {
      writeStatus(status, false);
    }
  }

  bool onChannelConflictReport(uint8_t *channelReport,
                               uint8_t channelReportSize,
                               bool hasConflictInvalidType,
                               bool hasConflictChannelMissingOnServer,
                               bool hasConflictChannelMissingOnDevice) override {
    auto channels = localChannels();
    std::vector<bool> local(SUPLA_CHANNELMAXCOUNT, false);
    for (const auto &ch : channels) {
      if (ch.number < SUPLA_CHANNELMAXCOUNT) {
        local[ch.number] = true;
      }
    }
    int size = channelReportSize;
    if (channelReport == nullptr) {
      size = 0;
    }
    std::vector<int> missingOnServer;
    std::vector<int> missingOnDevice;
    std::vector<int> invalidType;
    std::string report = "[";
    for (int i = 0; i < size; i++) {
      report += (i ? ", " : "") + std::to_string(channelReport[i]);
      bool registered = channelReport[i] & CHANNEL_REPORT_CHANNEL_REGISTERED;
      bool onDevice = i < SUPLA_CHANNELMAXCOUNT && local[i];
      if (onDevice && !registered) {
        missingOnServer.push_back(i);
      } else if (!onDevice && registered) {
        missingOnDevice.push_back(i);
      } else if (channelReport[i] & CHANNEL_REPORT_INCORRECT_CHANNEL_TYPE) {
        invalidType.push_back(i);
      }
    }
    report += "]";
    // Raport sięga tylko do najwyższego numeru kanału znanego serwerowi: wyższe numery
    // urządzenia serwer pominął, czyli ich tam nie ma.
    for (const auto &ch : channels) {
      if (ch.number >= size) {
        missingOnServer.push_back(ch.number);
      }
    }
    SUPLA_LOG_WARNING(
        "M2S: channel conflict report: size %d, missing on server %s, missing "
        "on device %s, invalid type %s",
        size, numbersJson(missingOnServer).c_str(),
        numbersJson(missingOnDevice).c_str(), numbersJson(invalidType).c_str());

    char head[256];
    snprintf(head, sizeof(head),
             "{\"version\": 1, \"time\": %lld, \"report_size\": %d, "
             "\"deletion_enabled\": %s, \"has_invalid_type\": %s, "
             "\"has_missing_on_server\": %s, \"has_missing_on_device\": %s, ",
             static_cast<long long>(time(nullptr)), size,
             deletionEnabled ? "true" : "false",
             hasConflictInvalidType ? "true" : "false",
             hasConflictChannelMissingOnServer ? "true" : "false",
             hasConflictChannelMissingOnDevice ? "true" : "false");
    std::string json = head;
    json += identityJson();
    json += "\"report\": " + report;
    json += ", \"local_channels\": " + channelsJson(channels);
    json += ", \"missing_on_server\": " + numbersJson(missingOnServer);
    json += ", \"missing_on_device\": " + numbersJson(missingOnDevice);
    json += ", \"invalid_type\": " + numbersJson(invalidType);
    json += "}\n";
    writeFile("conflict-report.json", json);
    // Niczego nie rozwiązujemy w procesie: supla-device ponowi rejestrację (z narastającą
    // przerwą do 60 s), a łącznik po decyzji zapisze nową konfigurację.
    return false;
  }

 private:
  bool readDeletionOption() {
    const char *path = getenv("M2S_SUPLA_CONFIG");
    if (path == nullptr || path[0] == '\0') {
      return false;
    }
    try {
      YAML::Node config = YAML::LoadFile(path);
      if (config["m2s"] && config["m2s"]["channel_deletion"]) {
        return config["m2s"]["channel_deletion"].as<bool>();
      }
    } catch (const std::exception &ex) {
      SUPLA_LOG_WARNING("M2S: cannot read option m2s.channel_deletion: %s",
                        ex.what());
    }
    return false;
  }

  void writeStatus(int status, bool registered) {
    char head[256];
    snprintf(head, sizeof(head),
             "{\"version\": 1, \"time\": %lld, \"status\": %d, "
             "\"registered\": %s, \"deletion_enabled\": %s, \"flags\": %d, ",
             static_cast<long long>(time(nullptr)), status,
             registered ? "true" : "false", deletionEnabled ? "true" : "false",
             static_cast<int>(Supla::RegisterDevice::getRegDevHeaderPtr()->Flags));
    writeFile("supla-status.json",
              std::string(head) + identityJson() + "\"channels\": " +
                  channelsJson(localChannels()) + "}\n");
  }

  void writeFile(const char *name, const std::string &text) {
    if (statusDir.empty()) {
      return;
    }
    std::string path = statusDir + "/" + name;
    std::string tmp = statusDir + "/." + name + ".tmp";
    FILE *f = fopen(tmp.c_str(), "w");
    if (f == nullptr) {
      SUPLA_LOG_WARNING("M2S: cannot write %s", tmp.c_str());
      return;
    }
    bool ok = fwrite(text.data(), 1, text.size(), f) == text.size();
    ok = (fclose(f) == 0) && ok;
    if (!ok || rename(tmp.c_str(), path.c_str()) != 0) {
      SUPLA_LOG_WARNING("M2S: cannot write %s", path.c_str());
      remove(tmp.c_str());
    }
  }

  std::string statusDir;
  bool deletionEnabled = false;
  int8_t lastStatus = STATUS_UNKNOWN;
};

}  // namespace

namespace Supla {
namespace Linux {

void initZigbeePairing();

void initM2sDeviceExtension() {
  // Element bez kanału: wywoływany przy inicjalizacji, rejestracji i w każdej pętli.
  // initExtensions() działa przed wczytaniem kanałów i przed SuplaDevice.begin().
  new M2sDevice();
  initZigbeePairing();
}

}  // namespace Linux
}  // namespace Supla
