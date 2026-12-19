// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include <SuplaDevice.h>
#include <linux_mqtt_client.h>
#include <supla/device/subdevice_pairing_handler.h>
#include <supla/element.h>
#include <supla/log_wrapper.h>
#include <supla/protocol/supla_srpc.h>
#include <unistd.h>
#include <yaml-cpp/yaml.h>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>

namespace {

using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

constexpr auto kPairingDuration = 300s;
constexpr auto kStartTimeout = 5s;
constexpr auto kRequestTopic = "m2s/bridge/zigbee/pair/request";
constexpr auto kResultTopic = "m2s/bridge/zigbee/pair/result";
constexpr auto kCommand = SUPLA_CALCFG_CMD_START_SUBDEVICE_PAIRING;

std::string pairingId() {
  unsigned char bytes[8];
  if (getentropy(bytes, sizeof(bytes)) != 0) {
    return {};
  }
  constexpr char hex[] = "0123456789abcdef";
  std::string id;
  for (auto byte : bytes) {
    id += hex[byte >> 4];
    id += hex[byte & 15];
  }
  return id;
}

bool pairingEnabled() {
  const auto *enabled = getenv("M2S_ZIGBEE_PAIRING");
  if (enabled == nullptr || strcmp(enabled, "1") != 0) {
    return false;
  }
  const auto *path = getenv("M2S_SUPLA_CONFIG");
  if (path == nullptr) {
    return false;
  }
  try {
    const auto mqttConfig = YAML::LoadFile(path)["mqtt"];
    return mqttConfig["host"].as<std::string>() == "127.0.0.1" &&
           mqttConfig["port"].as<int>() == 1883;
  } catch (const YAML::Exception &) {
    SUPLA_LOG_WARNING("M2S: cannot read the local MQTT configuration");
    return false;
  }
}

class ZigbeePairing : public Supla::Element,
                      public Supla::Device::SubdevicePairingHandler {
 public:
  void onInit() override {
    mqtt = Supla::LinuxMqttClient::getInstance();
    if (mqtt == nullptr) {
      return;
    }
    // onInit działa przed uruchomieniem klienta i zapisaniem jego subskrypcji.
    mqtt->subscribeTopic(kResultTopic);
    SuplaDevice.setSubdevicePairingHandler(this);
    SuplaDevice.addFlags(SUPLA_DEVICE_FLAG_CALCFG_SUBDEVICE_PAIRING);
  }

  bool startPairing(Supla::Protocol::SuplaSrpc *srpc,
                    TCalCfg_SubdevicePairingResult *result) override {
    if (srpc == nullptr || result == nullptr) {
      return false;
    }
    *result = {};
    result->MaximumDurationSec = kPairingDuration.count();
    if (!activeId.empty()) {
      result->PairingResult = SUPLA_CALCFG_PAIRINGRESULT_ONGOING;
      result->ElapsedTimeSec = elapsedSeconds();
      return false;
    }

    result->PairingResult = SUPLA_CALCFG_PAIRINGRESULT_NOT_STARTED_NOT_READY;
    const auto id = pairingId();
    if (id.empty() ||
        mqtt->publish(kRequestTopic, id, MQTT_PUBLISH_QOS_0) != MQTT_OK) {
      return false;
    }
    // SRPC zapamiętuje odbiorcę dopiero po odpowiedzi PROCEDURE_STARTED.
    // Klient MQTT ma własny wątek, więc może odebrać odpowiedź podczas tej pętli.
    const auto deadline = Clock::now() + kStartTimeout;
    while (Clock::now() < deadline) {
      const auto reply = readReply(id);
      if (reply == "started" || reply == "success" || reply == "timeout") {
        started = Clock::now();
        activeId = id;
        terminalReply = reply == "started" ? "" : reply;
        activeSrpc = srpc;
        result->PairingResult = SUPLA_CALCFG_PAIRINGRESULT_PROCEDURE_STARTED;
        notifySubdevicePairingStarted(result->MaximumDurationSec);
        return true;
      }
      if (reply == "busy") {
        result->PairingResult = SUPLA_CALCFG_PAIRINGRESULT_NOT_STARTED_BUSY;
        return false;
      }
      if (reply == "unavailable") {
        return false;
      }
      std::this_thread::sleep_until(std::min(deadline, Clock::now() + 20ms));
    }
    return false;
  }

  void iterateAlways() override {
    if (!receivedId.empty()) {
      // Poprzedni obieg pętli pozwolił SRPC wysłać wynik przed zapisem YAML.
      mqtt->publish(kRequestTopic, receivedId + " received", MQTT_PUBLISH_QOS_0);
      receivedId.clear();
    }
    if (activeId.empty()) {
      return;
    }
    const auto reply =
        terminalReply.empty() ? readReply(activeId) : terminalReply;
    if (reply == "success") {
      finish(SUPLA_CALCFG_PAIRINGRESULT_SUCCESS);
    } else if (reply == "unavailable") {
      finish(SUPLA_CALCFG_PAIRINGRESULT_NOT_STARTED_NOT_READY);
    } else if (reply == "timeout" || Clock::now() >= started + kPairingDuration) {
      finish(SUPLA_CALCFG_PAIRINGRESULT_NO_NEW_DEVICE_FOUND);
    }
  }

 private:
  std::string readReply(const std::string &id) const {
    std::string message;
    const auto prefix = id + " ";
    if (!mqtt->getMessage(kResultTopic, message) ||
        message.compare(0, prefix.size(), prefix) != 0) {
      return {};
    }
    return message.substr(prefix.size());
  }

  uint16_t elapsedSeconds() const {
    return std::min(kPairingDuration,
                    std::chrono::duration_cast<std::chrono::seconds>(
                        Clock::now() - started))
        .count();
  }

  void finish(unsigned char status) {
    TCalCfg_SubdevicePairingResult result = {};
    result.MaximumDurationSec = kPairingDuration.count();
    result.ElapsedTimeSec = elapsedSeconds();
    result.PairingResult = status;
    notifySubdevicePairingFinished(result);
    activeSrpc->sendPendingCalCfgResult(
        -1, SUPLA_CALCFG_RESULT_TRUE, kCommand, sizeof(result), &result);
    activeSrpc->clearPendingCalCfgResult(-1, kCommand);
    if (status == SUPLA_CALCFG_PAIRINGRESULT_SUCCESS) {
      receivedId = activeId;
    }
    activeSrpc = nullptr;
    activeId.clear();
    terminalReply.clear();
  }

  std::shared_ptr<Supla::LinuxMqttClient> mqtt;
  Supla::Protocol::SuplaSrpc *activeSrpc = nullptr;
  Clock::time_point started;
  std::string activeId;
  std::string terminalReply;
  std::string receivedId;
};

}  // namespace

namespace Supla::Linux {

void initZigbeePairing() {
  if (pairingEnabled()) {
    new ZigbeePairing();
  }
}

}  // namespace Supla::Linux
