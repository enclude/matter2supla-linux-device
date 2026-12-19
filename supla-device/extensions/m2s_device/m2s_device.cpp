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
#include <linux_mqtt_client.h>
#include <supla-common/proto.h>
#include <supla/channels/channel.h>
#include <supla/control/relay.h>
#include <supla/device/channel_conflict_resolver.h>
#include <supla/device/register_device.h>
#include <supla/element.h>
#include <supla/log_wrapper.h>
#include <supla/protocol/supla_srpc.h>
#include <supla/sha256.h>
#include <yaml-cpp/yaml.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <exception>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

constexpr int32_t kDeletionFlags =
    SUPLA_DEVICE_FLAG_ALWAYS_ALLOW_CHANNEL_DELETION |
    SUPLA_DEVICE_FLAG_BLOCK_ADDING_CHANNELS_AFTER_DELETION;
constexpr char kIdentifyTopic[] = "m2s/bridge/subdevice/identify";

template <size_t Size>
void copySubdeviceText(const YAML::Node &node, char (&field)[Size],
                       bool allowEmpty) {
  const auto text = node.as<std::string>();
  if (!node.IsScalar() || (!allowEmpty && text.empty()) ||
      text.find('\0') != std::string::npos) {
    throw std::runtime_error("invalid name or software version");
  }
  size_t end = std::min(text.size(), Size - 1);
  // Nie przecinaj znaku UTF-8 przy skracaniu do rozmiaru pola SRPC.
  while (end > 0 && end < text.size() &&
         (static_cast<unsigned char>(text[end]) & 0xC0) == 0x80) {
    --end;
  }
  std::memcpy(field, text.data(), end);
}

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
    readOptions();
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
    srpc = suplaSrpc;
    nextSubdevice = 0;
    lastStatus = STATUS_REGISTERED_AND_READY;
    writeStatus(STATUS_REGISTERED_AND_READY, true);
  }

  bool iterateConnected() override {
    if (srpc == nullptr || !srpc->isRegisteredAndReady() ||
        nextSubdevice == subdevices.size()) {
      return true;
    }
    // Kolejka SRPC ma ograniczoną pojemność. Wyślij jedno podurządzenie na obieg.
    srpc->sendSubdeviceDetails(&subdevices[nextSubdevice++]);
    return false;
  }

  bool isOwnerOfSubDeviceId(int subdeviceId) const override {
    return mqtt != nullptr && identifyChannels.count(subdeviceId) != 0;
  }

  int handleCalcfgFromServer(TSD_DeviceCalCfgRequest *request) override {
    if (request->Command != SUPLA_CALCFG_CMD_IDENTIFY_SUBDEVICE) {
      return SUPLA_CALCFG_RESULT_NOT_SUPPORTED;
    }
    if (request->SuperUserAuthorized != 1) {
      return SUPLA_CALCFG_RESULT_UNAUTHORIZED;
    }
    auto channel = Supla::Channel::GetByChannelNumber(request->ChannelNumber);
    if (channel == nullptr || mqtt == nullptr) {
      return SUPLA_CALCFG_RESULT_NOT_SUPPORTED;
    }
    const auto target = identifyChannels.find(channel->getSubDeviceId());
    if (target == identifyChannels.end()) {
      return SUPLA_CALCFG_RESULT_NOT_SUPPORTED;
    }
    if (request->DataType != 0 || request->DataSize != 0 ||
        !mqtt->isConnected() ||
        mqtt->publish(kIdentifyTopic, std::to_string(target->second),
                      MQTT_PUBLISH_QOS_0) != MQTT_OK) {
      return SUPLA_CALCFG_RESULT_FALSE;
    }
    return SUPLA_CALCFG_RESULT_DONE;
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
  void readOptions() {
    const char *path = getenv("M2S_SUPLA_CONFIG");
    if (path == nullptr || path[0] == '\0') {
      return;
    }
    try {
      const auto config = YAML::LoadFile(path);
      const auto options = config["m2s"];
      if (!options) {
        return;
      }
      readIdentifyMqtt(config["mqtt"]);
      readSubdevices(options["subdevices"]);
      readMeterLinks(options["meter_links"]);
      if (options["channel_deletion"]) {
        deletionEnabled = options["channel_deletion"].as<bool>();
      }
    } catch (const std::exception &ex) {
      SUPLA_LOG_WARNING("M2S: cannot read option m2s.channel_deletion: %s",
                        ex.what());
    }
  }

  void readMeterLinks(const YAML::Node &links) {
    if (!links || !links.IsSequence()) {
      return;
    }
    for (const auto &link : links) {
      if (!link.IsMap()) {
        continue;
      }
      const int number = link["relay"].as<int>(-1);
      const int meter = link["meter"].as<int>(-1);
      if (number < 0 || number > 255 || meter < 0 || meter > 255 ||
          number == meter) {
        SUPLA_LOG_WARNING("M2S: invalid relay or meter number");
        continue;
      }
      auto relay = dynamic_cast<Supla::Control::Relay *>(
          Supla::Element::getElementByChannelNumber(number));
      auto channel = Supla::Channel::GetByChannelNumber(meter);
      if (!relay || !channel ||
          channel->getChannelType() != SUPLA_CHANNELTYPE_ELECTRICITY_METER ||
          relay->isDefaultRelatedMeterChannelSet()) {
        SUPLA_LOG_WARNING("M2S: ignoring meter link %d -> %d", number, meter);
        continue;
      }
      // SUPLA Cloud stosuje tę wskazówkę tylko przy braku powiązania użytkownika.
      relay->setDefaultRelatedMeterChannelNo(meter);
    }
  }

  void readIdentifyMqtt(const YAML::Node &broker) {
    try {
      if (broker && broker["host"].as<std::string>() == "127.0.0.1" &&
          broker["port"].as<int>() == 1883) {
        mqtt = Supla::LinuxMqttClient::getInstance();
      }
    } catch (const YAML::Exception &) {
      SUPLA_LOG_WARNING("M2S: cannot read the local MQTT configuration");
    }
  }

  void readSubdevices(const YAML::Node &devices) {
    if (!devices) {
      return;
    }
    try {
      readSubdeviceList(devices);
    } catch (const std::exception &ex) {
      SUPLA_LOG_ERROR("M2S: invalid m2s.subdevices: %s", ex.what());
      std::exit(EXIT_FAILURE);
    }
  }

  void readSubdeviceList(const YAML::Node &devices) {
    if (!devices.IsSequence() || devices.size() > 255) {
      throw std::runtime_error("expected a list of at most 255 subdevices");
    }
    std::array<bool, 256> usedIds{};
    std::array<int, SUPLA_CHANNELMAXCOUNT> assignedIds{};
    for (const auto &device : devices) {
      const int id = device["id"].as<int>();
      if (id < 1 || id > 255 || usedIds[id]) {
        throw std::runtime_error("invalid or duplicate id");
      }
      usedIds[id] = true;

      TDS_SubdeviceDetails details{};
      details.SubDeviceId = static_cast<uint8_t>(id);
      copySubdeviceText(device["name"], details.Name, false);
      if (device["software_version"]) {
        copySubdeviceText(device["software_version"], details.SoftVer, true);
      }

      const auto channels = device["channels"];
      if (!channels.IsSequence() || channels.size() == 0 ||
          channels.size() > SUPLA_CHANNELMAXCOUNT) {
        throw std::runtime_error("expected a nonempty list of channels");
      }
      for (const auto &item : channels) {
        const int number = item.as<int>();
        if (number < 0 || number >= SUPLA_CHANNELMAXCOUNT ||
            assignedIds[number] != 0 ||
            Supla::Channel::GetByChannelNumber(number) == nullptr) {
          throw std::runtime_error("invalid, missing or duplicate channel");
        }
        assignedIds[number] = id;
      }
      const auto identify = device["identify"];
      const auto identifyChannel = device["identify_channel"];
      if (identify && identify.as<bool>()) {
        const int number = identifyChannel.as<int>();
        if (number < 0 || number >= SUPLA_CHANNELMAXCOUNT ||
            assignedIds[number] != id) {
          throw std::runtime_error("identify_channel must belong to its subdevice");
        }
        identifyChannels.emplace(id, number);
      } else if (identifyChannel) {
        throw std::runtime_error("identify_channel requires identify: true");
      }
      subdevices.push_back(details);
    }

    for (auto channel = Supla::Channel::Begin(); channel != nullptr;
         channel = channel->next()) {
      const int number = channel->getChannelNumber();
      if (number >= 0 && number < SUPLA_CHANNELMAXCOUNT &&
          assignedIds[number] != 0) {
        const auto id = assignedIds[number];
        channel->setSubDeviceId(static_cast<uint8_t>(id));
        if (isOwnerOfSubDeviceId(id)) {
          channel->setFlag(SUPLA_CHANNEL_FLAG_CALCFG_IDENTIFY_SUBDEVICE);
        }
      }
    }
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
  std::vector<TDS_SubdeviceDetails> subdevices;
  std::map<int, int> identifyChannels;
  std::shared_ptr<Supla::LinuxMqttClient> mqtt;
  Supla::Protocol::SuplaSrpc *srpc = nullptr;
  size_t nextSubdevice = 0;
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
