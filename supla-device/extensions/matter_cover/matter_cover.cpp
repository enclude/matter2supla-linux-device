// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Rozszerzenie supla-device dla Linuksa: kanał "MatterCover" - roleta Matter (klaster
// WindowCovering) sterowana przez łącznik m2s-bridge. Klasa bazowa RollerShutterInterface
// obsługuje stronę SUPLA (polecenia z aplikacji, raportowanie pozycji); pozycję i kierunek
// ruchu podaje samo urządzenie, więc nie ma tu silnika czasowego ani kalibracji z SUPLA.
//
// Tematy (zwykły tekst):
//   state_topic  "S P D C"  S: 1 = dostępna, -1 = niedostępna
//                           P: pozycja 0 (otwarta) - 100 (zamknięta), -1 = nieznana
//                           D: 0 = stoi, 1 = otwiera się, 2 = zamyka się
//                           C: 1 = urządzenie się kalibruje
//   set_topic    "OPEN" | "CLOSE" | "STOP" | "1".."99" (pozycja)
//
// Konfiguracja kanału w supla-device.yaml:
//   - type: MatterCover
//     state_topic: "m2s/7/1/cover/state"
//     set_topic: "m2s/7/1/cover/set"
//     expiration_time_sec: 120      # opcjonalnie; 0 = stan nie wygasa

#include <supla-common/proto.h>
#include <supla/channels/channel.h>
#include <supla/control/roller_shutter_interface.h>
#include <supla/log_wrapper.h>
#include <supla/time.h>

#include <cstdint>
#include <cstdio>
#include <exception>
#include <string>
#include <utility>

#include "linux_channel_factory.h"
#include "linux_mqtt_client.h"
#include "linux_yaml_config.h"

namespace {

constexpr uint32_t kPollMs = 100;
constexpr int kNoCommand = -100;

class MatterCover : public Supla::Control::RollerShutterInterface {
 public:
  MatterCover(std::string stateTopic,
              std::string setTopic,
              uint32_t expirationSec)
      : RollerShutterInterface(false),
        stateTopic(std::move(stateTopic)),
        setTopic(std::move(setTopic)),
        expirationMs(expirationSec * 1000) {
    channel.setFlag(SUPLA_CHANNEL_FLAG_TIME_SETTING_NOT_AVAILABLE);
    channel.setFlag(SUPLA_CHANNEL_FLAG_RS_SBS_AND_STOP_ACTIONS);
    // Kierunek silnika i przyciski ustawia się w samym urządzeniu.
    setRsConfigMotorUpsideDownEnabled(false);
    setRsConfigButtonsUpsideDownEnabled(false);
    setRsConfigTimeMarginEnabled(false);
    channel.setStateOffline();
  }

  // Kalibracja tylko w samym urządzeniu; polecenie z Cloud odrzucamy.
  int handleCalcfgFromServer(TSD_DeviceCalCfgRequest *request) override {
    if (request && request->Command == SUPLA_CALCFG_CMD_RECALIBRATE) {
      SUPLA_LOG_WARNING(
          "MatterCover[%d] calibration from SUPLA is not supported",
          getChannelNumber());
      return SUPLA_CALCFG_RESULT_NOT_SUPPORTED;
    }
    return RollerShutterInterface::handleCalcfgFromServer(request);
  }

  void triggerCalibration() override {
  }

  bool isCalibrationInProgress() const override {
    return isOnline && calibrating;
  }

  // Do rolety trafiają wyłącznie polecenia z serwera SUPLA; wewnętrzne zmiany celu
  // (odtworzenie stanu, przyjęcie pozycji z urządzenia) niczego nie wysyłają.
  int32_t handleNewValueFromServer(TSD_SuplaChannelNewValue *newValue) override {
    fromServer = true;
    int32_t result = RollerShutterInterface::handleNewValueFromServer(newValue);
    fromServer = false;
    return result;
  }

  void setTargetPosition(int newPosition,
                         int newTilt = UNKNOWN_POSITION) override {
    RollerShutterInterface::setTargetPosition(newPosition, newTilt);
    if (fromServer) {
      pendingCommand = newPosition;
    }
  }

  void iterateAlways() override {
    uint32_t now = millis();
    if (now - lastPollMs >= kPollMs) {
      lastPollMs = now;
      readDeviceState(now);
      publishCommand();
    }
    RollerShutterInterface::iterateAlways();
  }

 private:
  void setOnline(bool online) {
    if (online == isOnline && onlineKnown) {
      return;
    }
    onlineKnown = true;
    isOnline = online;
    if (online) {
      channel.setStateOnline();
    } else {
      channel.setStateOffline();
    }
    SUPLA_LOG_INFO("MatterCover[%d] %s",
                   getChannelNumber(),
                   online ? "online" : "offline");
  }

  void publishCommand() {
    int command = pendingCommand;
    pendingCommand = kNoCommand;
    if (command == kNoCommand) {
      return;
    }
    char payload[8] = {};
    if (command == STOP_REQUEST) {
      snprintf(payload, sizeof(payload), "STOP");
    } else if (command == MOVE_UP_POSITION || command == 0) {
      snprintf(payload, sizeof(payload), "OPEN");
    } else if (command == MOVE_DOWN_POSITION || command == 100) {
      snprintf(payload, sizeof(payload), "CLOSE");
    } else if (command > 0 && command < 100) {
      snprintf(payload, sizeof(payload), "%d", command);
    } else {
      return;  // np. samo nachylenie lameli (bez obsługi)
    }
    auto &client = Supla::LinuxMqttClient::getInstance();
    if (!client || !isOnline) {
      SUPLA_LOG_WARNING("MatterCover[%d] command dropped: cover unavailable",
                        getChannelNumber());
      return;
    }
    // Trzeci argument to flagi biblioteki MQTT-C, nie numer QoS: wartość 1 oznaczałaby
    // "retain", a zachowane polecenie wróciłoby do rolety po restarcie łącznika.
    auto error = client->publish(setTopic, payload, MQTT_PUBLISH_QOS_1);
    if (error != MQTT_OK) {
      SUPLA_LOG_WARNING("MatterCover[%d] command \"%s\" not sent (error %d)",
                        getChannelNumber(),
                        payload,
                        static_cast<int>(error));
      return;
    }
    SUPLA_LOG_INFO(
        "MatterCover[%d] sent \"%s\"", getChannelNumber(), payload);
  }

  void readDeviceState(uint32_t now) {
    auto &client = Supla::LinuxMqttClient::getInstance();
    if (!client || !client->isConnected()) {
      setOnline(false);
      return;
    }
    auto messages = client->getMessages({stateTopic});
    if (messages.empty() || !messages[0].received) {
      setOnline(false);
      return;
    }
    const auto &message = messages[0];
    if (expirationMs != 0 && now - message.updatedMs > expirationMs) {
      setOnline(false);
      return;
    }
    int state = -1;
    int position = -1;
    int direction = 0;
    int calibration = 0;
    if (sscanf(message.content.c_str(),
               "%d %d %d %d",
               &state,
               &position,
               &direction,
               &calibration) != 4 ||
        state != 1 || position < -1 || position > 100 || direction < 0 ||
        direction > 2) {
      setOnline(false);
      return;
    }
    setOnline(true);
    calibrating = calibration != 0;
    // Pozycja i kierunek ruchu z urządzenia (inMove() jest potrzebne poleceniom
    // "krok po kroku" i "zamknij albo stop").
    setCurrentPosition(position < 0 ? UNKNOWN_POSITION : position);
    currentDirection =
        direction == 1 ? Supla::Control::Directions::UP_DIR
                       : (direction == 2 ? Supla::Control::Directions::DOWN_DIR
                                         : Supla::Control::Directions::STOP_DIR);
  }

  const std::string stateTopic;
  const std::string setTopic;
  const uint32_t expirationMs;
  uint32_t lastPollMs = 0;
  int pendingCommand = kNoCommand;
  bool fromServer = false;
  bool calibrating = false;
  bool isOnline = false;
  bool onlineKnown = false;
};

bool AddMatterCover(const Supla::Linux::ChannelFactoryContext &context) {
  const auto &ch = context.channel;
  auto &config = context.config;

  auto stateParameter = config.getAndMarkChannelParameter(ch, "state_topic");
  auto setParameter = config.getAndMarkChannelParameter(ch, "set_topic");
  if (!stateParameter || !setParameter) {
    SUPLA_LOG_ERROR(
        "Channel[%d] config: MatterCover requires state_topic and set_topic",
        context.channelNumber);
    return false;
  }
  int expirationSec = 0;
  if (auto expirationParameter =
          config.getAndMarkChannelParameter(ch, "expiration_time_sec")) {
    expirationSec = expirationParameter.as<int>();
    if (expirationSec < 0 || expirationSec > 86400) {
      SUPLA_LOG_ERROR(
          "Channel[%d] config: expiration_time_sec has to be in range 0..86400",
          context.channelNumber);
      return false;
    }
  }

  auto stateTopic = stateParameter.as<std::string>();
  try {
    Supla::LinuxMqttClient::getInstance(config)->subscribeTopic(stateTopic);
  } catch (const std::exception &) {
    SUPLA_LOG_ERROR(
        "Channel[%d] config: MatterCover requires a valid mqtt section",
        context.channelNumber);
    return false;
  }

  SUPLA_LOG_INFO(
      "Channel[%d] config: adding MatterCover", context.channelNumber);
  auto cover = new MatterCover(stateTopic,
                               setParameter.as<std::string>(),
                               static_cast<uint32_t>(expirationSec));
  return config.addCommonChannelParameters(ch, cover);
}

}  // namespace

namespace Supla {
namespace Linux {

void initMatterCoverExtension() {
  ChannelFactoryRegistry::instance().registerFactory("matter_cover",
                                                     "MatterCover",
                                                     AddMatterCover);
}

}  // namespace Linux
}  // namespace Supla
