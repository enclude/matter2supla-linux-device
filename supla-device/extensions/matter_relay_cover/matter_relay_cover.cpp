// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Rozszerzenie supla-device dla Linuksa: kanał "MatterRelayCover" - roleta na dwóch
// przekaźnikach Matter (podwójny przekaźnik: endpoint "góra" i "dół"). Pozycję liczy silnik
// czasowy Supla::Control::RollerShutter z supla-device (czasy otwierania i zamykania z SUPLA
// Cloud, kalibracja przejazdem do krańca, odwrócony silnik, margines czasu) - ten sam, co
// w zwykłych sterownikach rolet SUPLA. Zamiast GPIO idą polecenia do łącznika m2s-bridge,
// który przekłada je na komendy OnOff obu przekaźników.
//
// - Całą logikę silnika (RollerShutter::onTimer) wykonuje główny wątek w iterateAlways, a nie
//   wątek zegara supla-device: polecenia z serwera, polecenia z panelu łącznika i liczenie
//   pozycji nie ścigają się między wątkami.
// - Blokada: przekaźnik włączamy dopiero, gdy drugi potwierdził raportem, że jest wyłączony;
//   bez potwierdzenia w ciągu 3 s ruch jest przerywany. W czasie oczekiwania pozycja się nie
//   zmienia (czas ruchu liczy się od faktycznego włączenia przekaźnika). Oba włączone naraz (np. przyciski na
//   urządzeniu bez własnej blokady) = natychmiastowe wyłączenie obu. Łącznik pilnuje blokady
//   niezależnie (nie włączy przekaźnika, gdy drugi nie jest zgłoszony jako wyłączony).
// - Zmiana przekaźnika nie przez to rozszerzenie (przycisk na urządzeniu, przekaźnik włączony
//   w chwili restartu) jest traktowana jak ruch w tę stronę albo stop, więc pozycja dalej się
//   liczy, a limit czasu ruchu wyłącza zapomniany przekaźnik.
// - Pozycja i czasy przejazdu są zapisywane po zatrzymaniu we własnym pliku w katalogu stanu
//   (`state_files_path`), bo zapis stanu supla-device przepada po każdym dopisaniu kanału
//   (zmienia się rozmiar sekcji stanu).
// Odpowiednik klasy MatterRelayCover z wersji ESP (ta sama klasa bazowa, typ i flagi kanału).
//
// Tematy (zwykły tekst):
//   state_topic     "S U D"  od łącznika (zachowany). S: 1 = urządzenie dostępne, -1 = nie;
//                            U, D: przekaźnik góra / dół: 1 = włączony, 0 = wyłączony,
//                            -1 = nieznany. Niedostępne: "-1 -1 -1".
//   set_topic       "UP ON" | "UP OFF" | "DOWN ON" | "DOWN OFF" - do łącznika (bez retain)
//   command_topic   "OPEN" | "CLOSE" | "STOP" | "0".."100" - polecenia z panelu łącznika
//                   (bez retain; starsze niż 5 s są pomijane)
//   position_topic  "P D C T" do łącznika (bez retain), po zmianie i co 15 s.
//                   P: pozycja 0 (otwarta) - 100 (zamknięta), -1 = nieznana; D: 0 = stoi,
//                   1 = otwiera się, 2 = zamyka się; C: 1 = kalibracja w toku;
//                   T: 1 = czasy przejazdu ustawione w SUPLA Cloud
//
// Konfiguracja kanału w supla-device.yaml:
//   - type: MatterRelayCover
//     state_topic: "m2s/7/1/cover_relays/state"
//     set_topic: "m2s/7/1/cover_relays/set"
//     command_topic: "m2s/7/1/cover_relays/cmd"
//     position_topic: "m2s/7/1/cover_relays/position"
//     expiration_time_sec: 120      # opcjonalnie; 0 = stan nie wygasa

#include <supla-common/proto.h>
#include <supla/channels/channel.h>
#include <supla/control/roller_shutter.h>
#include <supla/log_wrapper.h>
#include <supla/time.h>

#include <cstdint>
#include <cstdio>
#include <exception>
#include <fstream>
#include <string>
#include <utility>

#include "linux_channel_factory.h"
#include "linux_mqtt_client.h"
#include "linux_yaml_config.h"

namespace {

constexpr uint32_t kPollMs = 50;
constexpr uint32_t kInterlockMs = 3000;  // czas na potwierdzenie wyłączenia drugiego przekaźnika
constexpr uint32_t kResendMs = 3000;     // ponowienie polecenia bez potwierdzenia
constexpr uint32_t kEchoMs = 5000;  // raport zgodny z poleceniem w tym czasie = odpowiedź na nie
constexpr uint32_t kBothOnRepeatMs = 1000;
constexpr uint32_t kCommandMaxAgeMs = 5000;  // polecenie z panelu starsze niż to - pomijane
constexpr uint32_t kPositionRepeatMs = 15000;
constexpr uint32_t kPositionMinIntervalMs = 1000;  // w trakcie ruchu najwyżej raz na sekundę
constexpr uint32_t kSaveIntervalMs = 10000;
constexpr int kUp = 0;
constexpr int kDown = 1;
const char *const kRelayName[2] = {"UP", "DOWN"};

class MatterRelayCover : public Supla::Control::RollerShutter {
 public:
  MatterRelayCover(std::string stateTopic,
                   std::string setTopic,
                   std::string commandTopic,
                   std::string positionTopic,
                   uint32_t expirationSec,
                   std::string saveFile)
      : RollerShutter(-1, -1, true, false),
        stateTopic(std::move(stateTopic)),
        setTopic(std::move(setTopic)),
        commandTopic(std::move(commandTopic)),
        positionTopic(std::move(positionTopic)),
        expirationMs(expirationSec * 1000),
        saveFile(std::move(saveFile)) {
    setRsConfigButtonsUpsideDownEnabled(false);  // bez przycisków SUPLA
    channel.setStateOffline();
  }

  // Pozycja i czasy przejazdu z pliku (przed SuplaDevice.begin()). Ważny zapis stanu
  // supla-device je nadpisze; czasy z serwera inne niż zapisane wymagają kalibracji.
  void restoreState() {
    std::ifstream file(saveFile);
    int version = 0;
    uint32_t closing = 0;
    uint32_t opening = 0;
    int position = UNKNOWN_POSITION;
    if (!(file >> version >> closing >> opening >> position) || version != 1 ||
        closing > RS_MAX_OPERATION_TIME_MS || opening > RS_MAX_OPERATION_TIME_MS) {
      return;
    }
    closingTimeMs = closing;
    openingTimeMs = opening;
    if (position >= 0 && position <= 100 && closing && opening) {
      setCurrentPosition(position);
    }
    savedClosingMs = closing;
    savedOpeningMs = opening;
    savedPosition = getCurrentPosition();
    saved = true;
    SUPLA_LOG_INFO(
        "MatterRelayCover[%d] restored position %d, times %u/%u ms",
        getChannelNumber(),
        savedPosition,
        opening,
        closing);
  }

  void onInit() override {
    RollerShutterInterface::onInit();  // bez GPIO
  }

  void onTimer() override {
    // Logika w iterateAlways (główny wątek), patrz opis na górze pliku.
  }

  void iterateAlways() override {
    uint32_t now = millis();
    if (now - lastPollMs >= kPollMs) {
      lastPollMs = now;
      readDeviceState(now);
      readCommand(now);
    }
    if (isOnline) {
      handleReports(now);
      RollerShutter::onTimer();
      driveRelays(now);
    } else {
      RollerShutter::onTimer();  // isOutputReady() == false: tylko logicznie wyłącza przekaźniki
    }
    publishPosition(now);
    saveIfChanged(now);
    RollerShutterInterface::iterateAlways();
  }

 protected:
  bool isOutputReady() const override {
    return isOnline;
  }
  void relayUpOn() override {
    want[kUp] = true;
  }
  void relayUpOff() override {
    want[kUp] = false;
  }
  void relayDownOn() override {
    want[kDown] = true;
  }
  void relayDownOff() override {
    want[kDown] = false;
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
      // Bez łączności nie da się sterować: odrzucamy zaległy cel. Jeśli roleta była
      // w ruchu, pozycja jest niepewna.
      if (inMove()) {
        setCalibrationNeeded();
      }
      setTargetPosition(STOP_REQUEST);
      for (int r = 0; r < 2; r++) {
        reported[r] = -1;
        previous[r] = -1;
        sent[r] = -1;
      }
      waiting = false;
    }
    SUPLA_LOG_INFO("MatterRelayCover[%d] %s",
                   getChannelNumber(),
                   online ? "online" : "offline");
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
    int up = -1;
    int down = -1;
    if (sscanf(message.content.c_str(), "%d %d %d", &state, &up, &down) != 3 ||
        state != 1 || up < -1 || up > 1 || down < -1 || down > 1) {
      setOnline(false);
      return;
    }
    setOnline(true);
    reported[kUp] = up;
    reported[kDown] = down;
  }

  // Polecenie z panelu łącznika: tak samo jak polecenie z SUPLA trafia do silnika czasowego.
  void readCommand(uint32_t now) {
    auto &client = Supla::LinuxMqttClient::getInstance();
    if (!client) {
      return;
    }
    auto messages = client->getMessages({commandTopic});
    if (messages.empty() || !messages[0].received ||
        messages[0].revision == commandRevision) {
      return;
    }
    const auto &message = messages[0];
    commandRevision = message.revision;
    if (now - message.updatedMs > kCommandMaxAgeMs) {
      return;
    }
    const std::string &text = message.content;
    int position = -1;
    char extra = 0;
    if (!isOnline) {
      SUPLA_LOG_WARNING("MatterRelayCover[%d] command \"%s\" dropped: offline",
                        getChannelNumber(),
                        text.c_str());
      return;
    }
    if (text == "OPEN") {
      open();
    } else if (text == "CLOSE") {
      close();
    } else if (text == "STOP") {
      stop();
    } else if (sscanf(text.c_str(), "%d%c", &position, &extra) == 1 &&
               position >= 0 && position <= 100) {
      setTargetPosition(position);
    } else {
      SUPLA_LOG_WARNING("MatterRelayCover[%d] unknown command \"%s\"",
                        getChannelNumber(),
                        text.substr(0, 40).c_str());
      return;
    }
    SUPLA_LOG_INFO(
        "MatterRelayCover[%d] panel command \"%s\"", getChannelNumber(), text.c_str());
  }

  void send(int relay, bool on, uint32_t now) {
    sent[relay] = on ? 1 : 0;
    sentMs[relay] = now;
    std::string payload = std::string(kRelayName[relay]) + (on ? " ON" : " OFF");
    auto &client = Supla::LinuxMqttClient::getInstance();
    // Trzeci argument to flagi biblioteki MQTT-C, nie numer QoS: wartość 1 oznaczałaby
    // "retain", a zachowane polecenie wróciłoby do przekaźnika po restarcie łącznika.
    auto error = client ? client->publish(setTopic, payload, MQTT_PUBLISH_QOS_1)
                        : MQTT_ERROR_NULLPTR;
    if (error != MQTT_OK) {
      SUPLA_LOG_WARNING("MatterRelayCover[%d] command \"%s\" not sent (error %d)",
                        getChannelNumber(),
                        payload.c_str(),
                        static_cast<int>(error));
      return;
    }
    SUPLA_LOG_INFO(
        "MatterRelayCover[%d] sent \"%s\"", getChannelNumber(), payload.c_str());
  }

  // Zmiany zgłoszone przez urządzenie, które nie są odpowiedzią na nasze polecenie.
  void handleReports(uint32_t now) {
    if (reported[kUp] == 1 && reported[kDown] == 1) {  // oba włączone: wyłączamy oba
      if (now - bothOnMs > kBothOnRepeatMs) {
        bothOnMs = now;
        SUPLA_LOG_WARNING("MatterRelayCover[%d] both relays on, switching off",
                          getChannelNumber());
        send(kUp, false, now);
        send(kDown, false, now);
        stop();
      }
      previous[kUp] = reported[kUp];
      previous[kDown] = reported[kDown];
      return;
    }
    for (int r = 0; r < 2; r++) {
      int report = reported[r];
      if (report == previous[r]) {
        continue;
      }
      previous[r] = report;
      if (report < 0) {
        continue;
      }
      if (sent[r] == report && now - sentMs[r] < kEchoMs) {
        continue;  // potwierdzenie naszego polecenia
      }
      // Przekaźnik "góra" przy odwróconym silniku zamyka (jak w
      // RollerShutter::startOpening/startClosing).
      bool up = (r == kUp) != (rsConfig.motorUpsideDown == 2);
      if (report == 1 && !want[r]) {
        SUPLA_LOG_INFO(
            "MatterRelayCover[%d] relay %s switched on outside, moving %s",
            getChannelNumber(),
            kRelayName[r],
            up ? "up" : "down");
        sent[r] = 1;
        sentMs[r] = now;
        if (up) {
          moveUp();
        } else {
          moveDown();
        }
      } else if (report == 0 && want[r]) {
        SUPLA_LOG_INFO("MatterRelayCover[%d] relay %s switched off outside, stop",
                       getChannelNumber(),
                       kRelayName[r]);
        sent[r] = 0;
        sentMs[r] = now;
        stop();
      }
    }
  }

  void driveRelays(uint32_t now) {
    // Najpierw wyłączenia (blokada), potem ewentualne włączenie.
    for (int r = 0; r < 2; r++) {
      if (want[r]) {
        continue;
      }
      if (sent[r] == 1 ||
          (reported[r] == 1 && (sent[r] != 0 || now - sentMs[r] > kResendMs))) {
        send(r, false, now);
      }
    }
    for (int r = 0; r < 2; r++) {
      if (!want[r]) {
        continue;
      }
      int other = 1 - r;
      if (want[other] || reported[other] != 0) {
        // Silnik jeszcze nie ruszył: czas ruchu nie biegnie, więc pozycja stoi w miejscu
        // (także gdy ruch zostanie przerwany z braku potwierdzenia).
        lastMovementStartTime = now;
        if (!waiting) {
          waiting = true;
          waitSinceMs = now;
        } else if (now - waitSinceMs > kInterlockMs) {
          waiting = false;
          SUPLA_LOG_WARNING(
              "MatterRelayCover[%d] relay %s not confirmed off, movement aborted",
              getChannelNumber(),
              kRelayName[other]);
          stop();
        }
        return;
      }
      waiting = false;
      if (sent[r] != 1) {
        send(r, true, now);
        // Czas ruchu liczony od faktycznego polecenia (po blokadzie), nie od decyzji.
        lastMovementStartTime = now;
      } else if (reported[r] != 1 && now - sentMs[r] > kResendMs) {
        send(r, true, now);
      }
    }
  }

  void publishPosition(uint32_t now) {
    int position = getCurrentPosition();
    int direction = currentDirection == Supla::Control::Directions::UP_DIR
                        ? 1
                        : (currentDirection == Supla::Control::Directions::DOWN_DIR
                               ? 2
                               : 0);
    int calibration = isCalibrationInProgress() ? 1 : 0;
    int times = openingTimeMs != 0 && closingTimeMs != 0 ? 1 : 0;
    char payload[32] = {};
    snprintf(payload,
             sizeof(payload),
             "%d %d %d %d",
             position,
             direction,
             calibration,
             times);
    bool changed = lastPosition != payload;
    if (!(changed && now - lastPositionMs >= kPositionMinIntervalMs) &&
        !(lastPositionMs == 0 || now - lastPositionMs >= kPositionRepeatMs)) {
      return;
    }
    auto &client = Supla::LinuxMqttClient::getInstance();
    if (!client || !client->isConnected()) {
      return;
    }
    if (client->publish(positionTopic, payload, MQTT_PUBLISH_QOS_1) == MQTT_OK) {
      lastPosition = payload;
      lastPositionMs = now ? now : 1;
    }
  }

  // Zapis po zatrzymaniu (najwyżej co 10 s), gdy zmieniła się pozycja albo czasy przejazdu.
  void saveIfChanged(uint32_t now) {
    if (inMove() || now - lastSaveMs < kSaveIntervalMs) {
      return;
    }
    int position = getCurrentPosition();
    if (saved && closingTimeMs == savedClosingMs && openingTimeMs == savedOpeningMs &&
        position == savedPosition) {
      return;
    }
    if (!saved && closingTimeMs == 0 && openingTimeMs == 0) {
      return;  // nic do zapamiętania (czasy jeszcze nieustawione)
    }
    lastSaveMs = now;
    std::string temporary = saveFile + ".tmp";
    {
      std::ofstream file(temporary, std::ios::trunc);
      file << 1 << ' ' << closingTimeMs << ' ' << openingTimeMs << ' ' << position
           << '\n';
      if (!file.flush()) {
        SUPLA_LOG_WARNING("MatterRelayCover[%d] cannot write %s",
                          getChannelNumber(),
                          temporary.c_str());
        return;
      }
    }
    if (std::rename(temporary.c_str(), saveFile.c_str()) != 0) {
      SUPLA_LOG_WARNING("MatterRelayCover[%d] cannot write %s",
                        getChannelNumber(),
                        saveFile.c_str());
      return;
    }
    saved = true;
    savedClosingMs = closingTimeMs;
    savedOpeningMs = openingTimeMs;
    savedPosition = position;
  }

  const std::string stateTopic;
  const std::string setTopic;
  const std::string commandTopic;
  const std::string positionTopic;
  const uint32_t expirationMs;
  const std::string saveFile;
  uint32_t lastPollMs = 0;
  bool isOnline = false;
  bool onlineKnown = false;
  int reported[2] = {-1, -1};
  int previous[2] = {-1, -1};
  bool want[2] = {false, false};
  int sent[2] = {-1, -1};
  uint32_t sentMs[2] = {0, 0};
  bool waiting = false;
  uint32_t waitSinceMs = 0;
  uint32_t bothOnMs = 0;
  uint32_t commandRevision = 0;
  std::string lastPosition;
  uint32_t lastPositionMs = 0;
  uint32_t lastSaveMs = 0;
  bool saved = false;
  uint32_t savedClosingMs = 0;
  uint32_t savedOpeningMs = 0;
  int savedPosition = UNKNOWN_POSITION;
};

bool AddMatterRelayCover(const Supla::Linux::ChannelFactoryContext &context) {
  const auto &ch = context.channel;
  auto &config = context.config;

  auto stateParameter = config.getAndMarkChannelParameter(ch, "state_topic");
  auto setParameter = config.getAndMarkChannelParameter(ch, "set_topic");
  auto commandParameter = config.getAndMarkChannelParameter(ch, "command_topic");
  auto positionParameter = config.getAndMarkChannelParameter(ch, "position_topic");
  if (!stateParameter || !setParameter || !commandParameter || !positionParameter) {
    SUPLA_LOG_ERROR(
        "Channel[%d] config: MatterRelayCover requires state_topic, set_topic, "
        "command_topic and position_topic",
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
  auto commandTopic = commandParameter.as<std::string>();
  try {
    auto &client = Supla::LinuxMqttClient::getInstance(config);
    client->subscribeTopic(stateTopic);
    client->subscribeTopic(commandTopic);
  } catch (const std::exception &) {
    SUPLA_LOG_ERROR(
        "Channel[%d] config: MatterRelayCover requires a valid mqtt section",
        context.channelNumber);
    return false;
  }

  SUPLA_LOG_INFO(
      "Channel[%d] config: adding MatterRelayCover", context.channelNumber);
  auto cover = new MatterRelayCover(
      stateTopic,
      setParameter.as<std::string>(),
      commandTopic,
      positionParameter.as<std::string>(),
      static_cast<uint32_t>(expirationSec),
      config.getStateFilesPath() + "/m2s_relay_cover_" +
          std::to_string(context.channelNumber) + ".txt");
  if (!config.addCommonChannelParameters(ch, cover)) {
    return false;
  }
  cover->restoreState();
  return true;
}

}  // namespace

namespace Supla {
namespace Linux {

void initMatterRelayCoverExtension() {
  ChannelFactoryRegistry::instance().registerFactory("matter_relay_cover",
                                                     "MatterRelayCover",
                                                     AddMatterRelayCover);
}

}  // namespace Linux
}  // namespace Supla
