// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include <supla-common/proto.h>
#include <supla/channel_element.h>
#include <supla/control/hvac_base.h>
#include <supla/log_wrapper.h>
#include <supla/storage/config.h>
#include <supla/storage/storage.h>
#include <supla/time.h>

#include <algorithm>
#include <charconv>
#include <cstring>
#include <exception>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "linux_channel_factory.h"
#include "linux_mqtt_client.h"
#include "linux_yaml_config.h"
#include "weekly_schedule.h"

namespace {

constexpr uint32_t kPollMs = 100;
constexpr int kExpirationSec = 45;
constexpr int kSetpointStep = 50;
constexpr int kReportedSetpointMin = 800;
constexpr int kReportedSetpointMax = 3500;
constexpr int kIndoorMin = -5000;
constexpr int kIndoorMax = 8000;
constexpr int kHvacFunction = SUPLA_CHANNELFNC_HVAC_THERMOSTAT_HEAT_COOL;

using Supla::Control::HvacBase;
using MideaHvac::kSetpointMin;
using MideaHvac::kSetpointMax;
using MideaHvac::validTarget;

struct Mode {
  uint8_t supla;
  std::string_view bridge;
};

constexpr Mode kModes[] = {
    {SUPLA_HVAC_MODE_OFF, "OFF"},
    {SUPLA_HVAC_MODE_HEAT, "HEAT"},
    {SUPLA_HVAC_MODE_COOL, "COOL"},
    {SUPLA_HVAC_MODE_HEAT_COOL, "AUTO"},
    {SUPLA_HVAC_MODE_FAN_ONLY, "FAN"},
    {SUPLA_HVAC_MODE_DRY, "DRY"},
};

bool hasSetpoint(uint8_t mode) {
  return mode == SUPLA_HVAC_MODE_HEAT || mode == SUPLA_HVAC_MODE_COOL ||
         mode == SUPLA_HVAC_MODE_HEAT_COOL;
}

std::optional<int> parseTemperature(std::string_view value, int min, int max) {
  if (value.empty()) {
    return std::nullopt;
  }
  int result = 0;
  auto end = value.data() + value.size();
  auto parsed = std::from_chars(value.data(), end, result);
  if (parsed.ec != std::errc{} || parsed.ptr != end || result < min ||
      result > max) {
    return std::nullopt;
  }
  return result;
}

class MideaChannel : public Supla::ChannelElement {
 public:
  MideaChannel(std::string stateTopic, uint32_t expirationSec)
      : stateTopics{std::move(stateTopic)}, expirationMs(expirationSec * 1000) {
    channel.setStateOffline();
  }

  void iterateAlways() override {
    auto now = millis();
    if (now - lastPollMs >= kPollMs) {
      lastPollMs = now;
      refreshState();
    }
  }

 protected:
  bool refreshState() {
    auto &client = Supla::LinuxMqttClient::getInstance();
    const auto messages = client->getMessages(stateTopics);
    const auto &message = messages.front();
    const auto now = millis();
    if (!message.currentSession || message.retained ||
        (now == 0 ? 1 : now) - message.updatedMs >= expirationMs) {
      channel.setStateOffline();
      return false;
    }
    if (message.revision != lastRevision) {
      lastRevision = message.revision;
      if (applyState(message.content)) {
        channel.setStateOnline();
      } else {
        channel.setStateOffline();
      }
    }
    return channel.isStateOnline();
  }

  virtual bool applyState(std::string_view state) = 0;

 private:
  const std::vector<std::string> stateTopics;
  const uint32_t expirationMs;
  uint32_t lastPollMs = 0;
  uint32_t lastRevision = 0;
};

class MideaThermometer : public MideaChannel {
 public:
  MideaThermometer(std::string stateTopic, uint32_t expirationSec)
      : MideaChannel(std::move(stateTopic), expirationSec) {
    channel.setType(SUPLA_CHANNELTYPE_THERMOMETER);
    channel.setDefaultFunction(SUPLA_CHANNELFNC_THERMOMETER);
  }

 private:
  bool applyState(std::string_view state) override {
    if (state.substr(0, 2) != "1 ") {
      return false;
    }
    const auto temperature = parseTemperature(state.substr(2), kIndoorMin,
                                              kIndoorMax);
    if (!temperature) {
      return false;
    }
    channel.setNewValue(*temperature / 100.0);
    return true;
  }
};

class MideaThermostat : public MideaChannel {
 public:
  MideaThermostat(std::string stateTopic, std::string setTopic,
                  uint32_t expirationSec, int thermometerChannel)
      : MideaChannel(std::move(stateTopic), expirationSec),
        setTopic(std::move(setTopic)),
        thermometerChannel(thermometerChannel) {
    channel.setType(SUPLA_CHANNELTYPE_HVAC);
    channel.setFuncList(SUPLA_BIT_FUNC_HVAC_THERMOSTAT_HEAT_COOL);
    channel.setDefaultFunction(kHvacFunction);
    channel.setFlag(SUPLA_CHANNEL_FLAG_RUNTIME_CHANNEL_CONFIG_UPDATE);
    channel.setFlag(SUPLA_CHANNEL_FLAG_WEEKLY_SCHEDULE);
    usedConfigTypes.set(SUPLA_CONFIG_TYPE_DEFAULT);
    usedConfigTypes.set(SUPLA_CONFIG_TYPE_WEEKLY_SCHEDULE);
  }

  void onInit() override {
    auto ownNumber = getChannelNumber();
    auto element = getElementByChannelNumber(thermometerChannel);
    auto thermometer =
        element ? element->getChannelByChannelNumber(thermometerChannel) : nullptr;
    const bool thermometerAvailable =
        thermometer && thermometer->getChannelType() == SUPLA_CHANNELTYPE_THERMOMETER;
    hvacConfig.MainThermometerChannelNo =
        thermometerAvailable ? thermometerChannel : ownNumber;
    hvacConfig.AuxThermometerChannelNo = ownNumber;
    hvacConfig.BinarySensorChannelNo = ownNumber;
    // SUPLA Server odtwarza brak powiązania (null) jako numer własny.
    hvacConfig.MasterThermostatChannelNo = ownNumber;
    hvacConfig.HeatOrColdSourceSwitchChannelNo = ownNumber;
    hvacConfig.PumpSwitchChannelNo = ownNumber;
    hvacConfig.TemperatureSetpointChangeSwitchesToManualMode = 1;

    auto &flags = hvacConfig.ParameterFlags;
    flags.MainThermometerChannelNoReadonly = true;
    flags.MainThermometerChannelNoHidden = !thermometerAvailable;
    flags.AuxThermometerChannelNoHidden = true;
    flags.BinarySensorChannelNoHidden = true;
    flags.AuxThermometerTypeHidden = true;
    flags.AntiFreezeAndOverheatProtectionEnabledHidden = true;
    flags.UsedAlgorithmHidden = true;
    flags.MinOnTimeSHidden = true;
    flags.MinOffTimeSHidden = true;
    flags.OutputValueOnErrorHidden = true;
    flags.TemperatureSetpointChangeSwitchesToManualModeHidden = true;
    flags.AuxMinMaxSetpointEnabledHidden = true;
    flags.UseSeparateHeatCoolOutputsHidden = true;
    flags.TemperaturesFreezeProtectionHidden = true;
    flags.TemperaturesEcoHidden = true;
    flags.TemperaturesComfortHidden = true;
    flags.TemperaturesBoostHidden = true;
    flags.TemperaturesHeatProtectionHidden = true;
    flags.TemperaturesHisteresisHidden = true;
    flags.TemperaturesBelowAlarmHidden = true;
    flags.TemperaturesAboveAlarmHidden = true;
    flags.TemperaturesAuxMinSetpointHidden = true;
    flags.TemperaturesAuxMaxSetpointHidden = true;
    flags.MasterThermostatChannelNoHidden = true;
    flags.HeatOrColdSourceSwitchHidden = true;
    flags.PumpSwitchHidden = true;
    flags.TemperaturesAuxHisteresisHidden = true;

    auto *temperatures = &hvacConfig.Temperatures;
    HvacBase::setTemperatureInStruct(temperatures, TEMPERATURE_ROOM_MIN,
                                    kSetpointMin);
    HvacBase::setTemperatureInStruct(temperatures, TEMPERATURE_ROOM_MAX,
                                    kSetpointMax);
    HvacBase::setTemperatureInStruct(temperatures,
                                    TEMPERATURE_HEAT_COOL_OFFSET_MIN, 0);
    HvacBase::setTemperatureInStruct(temperatures,
                                    TEMPERATURE_HEAT_COOL_OFFSET_MAX,
                                    kSetpointMax - kSetpointMin);
    loadSchedule();
  }

  void iterateAlways() override {
    MideaChannel::iterateAlways();
    const auto now = millis();
    if (weekly && now - lastScheduleCheck >= (retryLater ? 30000u : 1000u)) {
      lastScheduleCheck = now;
      // Po nieudanej publikacji odczekaj. Zawsze wylicz aktualny program
      // ponownie, bez kolejkowania zaległych poleceń.
      retryLater = channel.getDefaultFunction() == kHvacFunction &&
                   refreshState() && !runSchedule(false);
    }
  }

  void onRegistered(Supla::Protocol::SuplaSrpc *srpc) override {
    configOffered = false;
    scheduleOffered = false;
    MideaChannel::onRegistered(srpc);
  }

  uint8_t handleChannelConfig(TSD_ChannelConfig *config, bool local) override {
    if (!config) {
      return SUPLA_CONFIG_RESULT_DATA_ERROR;
    }
    if (config->Func != 0 && config->Func != kHvacFunction) {
      return SUPLA_CONFIG_RESULT_FUNCTION_NOT_SUPPORTED;
    }
    return MideaChannel::handleChannelConfig(config, local);
  }

  int32_t handleNewValueFromServer(TSD_SuplaChannelNewValue *request) override {
    if (!request) {
      return 0;
    }
    if (request->DurationSec != 0 ||
        channel.getDefaultFunction() != kHvacFunction || !refreshState()) {
      SUPLA_LOG_WARNING("MideaThermostat[%d] command rejected: %s",
                        getChannelNumber(), request->DurationSec != 0
                        ? "timer" : "inactive or offline");
      return 0;
    }
    THVACValue value{};
    static_assert(sizeof(value) == sizeof(request->value));
    std::memcpy(&value, request->value, sizeof(value));
    // Temperatury w SRPC podawane są w setnych stopnia. Flagi mówią,
    // które pola zawierają nastawy. Nie loguj danych uwierzytelniających.
    SUPLA_LOG_INFO("MideaThermostat[%d] mode=%u flags=%u heat=%d cool=%d current=%u",
                   getChannelNumber(), static_cast<unsigned>(value.Mode),
                   static_cast<unsigned>(value.Flags),
                   static_cast<int>(value.SetpointTemperatureHeat),
                   static_cast<int>(value.SetpointTemperatureCool),
                   static_cast<unsigned>(confirmedMode));
    if (value.Mode == SUPLA_HVAC_MODE_CMD_WEEKLY_SCHEDULE) {
      if (!runSchedule(true)) {
        return 0;
      }
      retryLater = false;
      if (!weekly) {
        weekly = true;
        saveSchedule();
        reportConfirmed();
      }
      return 1;
    }
    const auto command = getCommand(value, /*scheduled=*/false);
    if (command.empty()) {
      SUPLA_LOG_WARNING("MideaThermostat[%d] unsupported mode or setpoint (mode %d, flags %u)",
                        getChannelNumber(), value.Mode, static_cast<unsigned>(value.Flags));
      return 0;
    }

    if (!publishCommand(command)) {
      return 0;
    }
    if (weekly) {
      weekly = false;
      lastScheduled.reset();
      saveSchedule();
      reportConfirmed();
    }
    return 1;
  }

 private:
  // Nie powtarzamy polecenia w każdym kwadransie tego samego programu.
  // W razie braku odczytu po powrocie urządzenia liczy się bieżący kwadrans.
  bool runSchedule(bool explicitRequest) {
    const auto quarter = MideaHvac::localQuarter(std::time(nullptr));
    if (!quarter) {
      return false;
    }
    const int id = MideaHvac::programId(schedule, *quarter);
    const auto value = MideaHvac::scheduleValue(schedule, id);
    if (!explicitRequest && lastScheduled &&
        std::memcmp(&*lastScheduled, &value, sizeof(value)) == 0) {
      return true;
    }
    const auto command = getCommand(value, /*scheduled=*/true);
    if (command.empty() || !publishCommand(command)) {
      return false;
    }
    lastScheduled = value;
    return true;
  }

  // Numer kanału i temat poleceń wiążą ustawienia z konkretną jednostką.
  // Samo odebranie lub zapisanie programu nigdy nie włącza sterowania.
  struct StoredSchedule {
    TChannelConfig_WeeklySchedule config;
    uint8_t active;
    uint8_t previousMode;
    int16_t previousTarget;
  };

  void loadSchedule() {
    auto cfg = Supla::Storage::ConfigInstance();
    if (!cfg) {
      return;
    }
    char key[SUPLA_CONFIG_MAX_KEY_SIZE] = {};
    generateKey(key, "m2s_ac_w1");
    const size_t size = sizeof(StoredSchedule) + setTopic.size();
    if (cfg->getBlobSize(key) != static_cast<int>(size)) {
      return;
    }
    std::string bytes(size, '\0');
    if (!cfg->getBlob(key, bytes.data(), bytes.size()) ||
        bytes.compare(sizeof(StoredSchedule), setTopic.size(), setTopic) != 0) {
      return;
    }
    StoredSchedule saved{};
    std::memcpy(&saved, bytes.data(), sizeof(saved));
    if (saved.active > 1 || !MideaHvac::validSchedule(saved.config)) {
      return;
    }
    schedule = saved.config;
    weekly = saved.active;
    manualMode = saved.previousMode;
    manualTarget = saved.previousTarget;
  }

  void saveSchedule() {
    auto cfg = Supla::Storage::ConfigInstance();
    char key[SUPLA_CONFIG_MAX_KEY_SIZE] = {};
    generateKey(key, "m2s_ac_w1");
    StoredSchedule saved{schedule, static_cast<uint8_t>(weekly), manualMode,
                         static_cast<int16_t>(manualTarget)};
    std::string bytes(reinterpret_cast<const char *>(&saved), sizeof(saved));
    bytes += setTopic;
    if (cfg && cfg->setBlob(key, bytes.data(), bytes.size())) {
      cfg->saveWithDelay(500);
    } else {
      SUPLA_LOG_WARNING("MideaThermostat[%d] weekly schedule not persisted",
                        getChannelNumber());
    }
  }

  bool publishCommand(const std::string &command) {
    auto &client = Supla::LinuxMqttClient::getInstance();
    // QoS 0 bez retain. Potwierdzeniem stanu jest osobna próbka z urządzenia.
    if (client->publish(setTopic, command, MQTT_PUBLISH_QOS_0) != MQTT_OK) {
      SUPLA_LOG_WARNING("MideaThermostat[%d] MQTT publish failed",
                        getChannelNumber());
      return false;
    }
    SUPLA_LOG_INFO("MideaThermostat[%d] MQTT command=%s",
                   getChannelNumber(), command.c_str());
    return true;
  }

  Supla::ApplyConfigResult applyChannelConfig(TSD_ChannelConfig *config,
                                            bool) override {
    if (config->ConfigType == SUPLA_CONFIG_TYPE_WEEKLY_SCHEDULE) {
      if (config->Func != kHvacFunction) {
        return Supla::ApplyConfigResult::NotSupported;
      }
      if (config->ConfigSize == 0) {
        return scheduleOffered ? Supla::ApplyConfigResult::Success :
                                 Supla::ApplyConfigResult::SetChannelConfigNeeded;
      }
      if (config->ConfigSize != sizeof(schedule)) {
        return Supla::ApplyConfigResult::DataError;
      }
      TChannelConfig_WeeklySchedule incoming{};
      std::memcpy(&incoming, config->Config, sizeof(incoming));
      if (!MideaHvac::validSchedule(incoming)) {
        return Supla::ApplyConfigResult::DataError;
      }
      if (std::memcmp(&schedule, &incoming, sizeof(schedule)) != 0) {
        schedule = incoming;
        saveSchedule();
      }
      return Supla::ApplyConfigResult::Success;
    }
    if (config->ConfigSize != 0 && config->ConfigSize != sizeof(hvacConfig)) {
      return Supla::ApplyConfigResult::DataError;
    }
    // Serwer przelicza konfigurację przez JSON. Nieużywane odwołania,
    // pola ukryte i zarezerwowane nie muszą wrócić bajt w bajt. Wysyłamy
    // korektę najwyżej raz na rejestrację, także przy pustym echu serwera.
    if (configOffered) {
      return Supla::ApplyConfigResult::Success;
    }
    if (config->ConfigSize == 0) {
      return Supla::ApplyConfigResult::SetChannelConfigNeeded;
    }
    TChannelConfig_HVAC remote{};
    std::memcpy(&remote, config->Config, sizeof(remote));
    if (remote.MainThermometerChannelNo != hvacConfig.MainThermometerChannelNo ||
        !remote.TemperatureSetpointChangeSwitchesToManualMode ||
        !remote.ParameterFlags.MainThermometerChannelNoReadonly ||
        remote.ParameterFlags.MainThermometerChannelNoHidden !=
            hvacConfig.ParameterFlags.MainThermometerChannelNoHidden) {
      return Supla::ApplyConfigResult::SetChannelConfigNeeded;
    }
    for (auto index : {TEMPERATURE_ROOM_MIN, TEMPERATURE_ROOM_MAX,
                       TEMPERATURE_HEAT_COOL_OFFSET_MIN,
                       TEMPERATURE_HEAT_COOL_OFFSET_MAX}) {
      if (!HvacBase::isTemperatureSetInStruct(&remote.Temperatures, index) ||
          HvacBase::getTemperatureFromStruct(&remote.Temperatures, index) !=
              HvacBase::getTemperatureFromStruct(&hvacConfig.Temperatures, index)) {
        return Supla::ApplyConfigResult::SetChannelConfigNeeded;
      }
    }
    return Supla::ApplyConfigResult::Success;
  }

  void fillChannelConfig(void *config, int *size, uint8_t type) override {
    if (type == SUPLA_CONFIG_TYPE_WEEKLY_SCHEDULE) {
      *size = sizeof(schedule);
      std::memcpy(config, &schedule, sizeof(schedule));
      scheduleOffered = true;
      return;
    }
    *size = type == SUPLA_CONFIG_TYPE_DEFAULT ? sizeof(hvacConfig) : 0;
    if (*size != 0) {
      std::memcpy(config, &hvacConfig, sizeof(hvacConfig));
      configOffered = true;
    }
  }

  bool applyState(std::string_view state) override {
    if (state.substr(0, 2) != "1 ") {
      return false;
    }
    state.remove_prefix(2);
    const auto separator = state.find(' ');
    if (separator == std::string_view::npos) {
      return false;
    }
    // Odczyt może pochodzić z pilota i zachowuje zakres oraz rozdzielczość
    // klimatyzatora. Ograniczenia nastawy SUPLA obowiązują przy poleceniach.
    const auto target = parseTemperature(state.substr(separator + 1),
                                         kReportedSetpointMin,
                                         kReportedSetpointMax);
    if (!target) {
      return false;
    }
    for (const auto &mode : kModes) {
      if (state.substr(0, separator) == mode.bridge) {
        reportState(mode.supla, *target);
        return true;
      }
    }
    return false;
  }

  void reportState(uint8_t mode, int target) {
    confirmedMode = mode;
    confirmedTarget = target;
    if (!weekly && mode != SUPLA_HVAC_MODE_OFF) {
      manualMode = mode;
      manualTarget = target;
    }
    reportConfirmed();
  }

  void reportConfirmed() {
    const uint8_t mode = confirmedMode;
    const int target = confirmedTarget;
    THVACValue value{};
    if (weekly) {
      value.Flags |= SUPLA_HVAC_VALUE_FLAG_WEEKLY_SCHEDULE;
    }
    value.IsOn = mode != SUPLA_HVAC_MODE_OFF;
    value.Mode = mode;
    if (mode == SUPLA_HVAC_MODE_OFF || mode == SUPLA_HVAC_MODE_HEAT ||
        mode == SUPLA_HVAC_MODE_HEAT_COOL) {
      Supla::Channel::setHvacSetpointTemperatureHeat(&value, target);
    }
    if (mode == SUPLA_HVAC_MODE_OFF || mode == SUPLA_HVAC_MODE_COOL ||
        mode == SUPLA_HVAC_MODE_HEAT_COOL) {
      Supla::Channel::setHvacSetpointTemperatureCool(&value, target);
    }
    if (mode == SUPLA_HVAC_MODE_FAN_ONLY) {
      value.Flags |= SUPLA_HVAC_VALUE_FLAG_FAN_ENABLED;
    }
    channel.setNewValue(reinterpret_cast<const char *>(&value));
  }

  std::string getCommand(const THVACValue &value, bool scheduled) const {
    if (value.Mode == SUPLA_HVAC_MODE_CMD_TURN_ON) {
      return "ON";
    }
    const bool temperatureOnly = value.Mode == SUPLA_HVAC_MODE_NOT_SET;
    const bool manual = value.Mode == SUPLA_HVAC_MODE_CMD_SWITCH_TO_MANUAL;
    const bool heat = Supla::Channel::isHvacFlagSetpointTemperatureHeatSet(&value);
    const bool cool = Supla::Channel::isHvacFlagSetpointTemperatureCoolSet(&value);
    uint8_t requestedMode = temperatureOnly ? confirmedMode : value.Mode;
    if (manual) {
      requestedMode = manualMode;
      if (requestedMode == SUPLA_HVAC_MODE_NOT_SET) {
        if (!heat && !cool) {
          return "ON";
        }
        requestedMode = heat && cool ? SUPLA_HVAC_MODE_HEAT_COOL :
                        heat ? SUPLA_HVAC_MODE_HEAT : SUPLA_HVAC_MODE_COOL;
      }
    }
    // Formularz Cloud potrafi oznaczyć oba pola i wysłać zero dla
    // niewypełnionego. Tylko ta para oznacza wybór drugiego trybu.
    // Sama nastawa nie może uruchomić wyłączonego klimatyzatora.
    if ((manual || (temperatureOnly && confirmedMode != SUPLA_HVAC_MODE_OFF)) &&
        heat && cool) {
      if (value.SetpointTemperatureHeat == 0 &&
          validTarget(value.SetpointTemperatureCool)) {
        requestedMode = SUPLA_HVAC_MODE_COOL;
      } else if (value.SetpointTemperatureCool == 0 &&
                 validTarget(value.SetpointTemperatureHeat)) {
        requestedMode = SUPLA_HVAC_MODE_HEAT;
      }
    }
    for (const auto &mode : kModes) {
      if (mode.supla != requestedMode) {
        continue;
      }
      auto target = getRequestedTemperature(value, requestedMode);
      if (manual && !heat && !cool && hasSetpoint(requestedMode) &&
          validTarget(manualTarget)) {
        target = manualTarget;
      }
      if (!target) {
        return temperatureOnly ? "" : std::string(mode.bridge);
      }
      if (!validTarget(*target)) {
        return "";
      }
      // SUPLA przesyła nastawę bez informacji o naciśnięciu + lub -.
      // W AUTO zmiana jednego z dwóch równych progów o 0,1°C
      // przesuwa średnią o 0,05°C.
      if (!scheduled && requestedMode == confirmedMode && (heat || cool) &&
          validTarget(confirmedTarget)) {
        const int delta = *target - confirmedTarget;
        const bool oneAutoThreshold = requestedMode == SUPLA_HVAC_MODE_HEAT_COOL &&
            heat && cool && (value.SetpointTemperatureHeat == confirmedTarget ||
                             value.SetpointTemperatureCool == confirmedTarget) &&
            (delta == 5 || delta == -5);
        if (delta == 10 || delta == -10 || oneAutoThreshold) {
          target = std::clamp(confirmedTarget + (delta > 0 ? 100 : -100),
                              kSetpointMin, kSetpointMax);
        }
      }
      const auto quantized = quantize(*target);
      const auto command = temperatureOnly && requestedMode == confirmedMode
                               ? "TEMP" : mode.bridge;
      return std::string(command) + " " + std::to_string(quantized);
    }
    return "";
  }

  static std::optional<int> getRequestedTemperature(const THVACValue &value,
                                                    uint8_t mode) {
    if (!hasSetpoint(mode)) {
      return std::nullopt;
    }
    const bool heat = mode != SUPLA_HVAC_MODE_COOL &&
        Supla::Channel::isHvacFlagSetpointTemperatureHeatSet(&value);
    const bool cool = mode != SUPLA_HVAC_MODE_HEAT &&
        Supla::Channel::isHvacFlagSetpointTemperatureCoolSet(&value);
    if (heat && cool) {
      const auto min = value.SetpointTemperatureHeat;
      const auto max = value.SetpointTemperatureCool;
      if (min < kSetpointMin || min > kSetpointMax ||
          max < kSetpointMin || max > kSetpointMax) {
        return SUPLA_TEMPERATURE_INVALID_INT16;
      }
      return (min + max + 1) / 2;
    }
    if (heat) {
      return value.SetpointTemperatureHeat;
    }
    if (cool) {
      return value.SetpointTemperatureCool;
    }
    return std::nullopt;
  }

  int quantize(int target) const {
    if (target > confirmedTarget) {
      return (target + kSetpointStep - 1) / kSetpointStep * kSetpointStep;
    }
    return target / kSetpointStep * kSetpointStep;
  }

  const std::string setTopic;
  const int thermometerChannel;
  TChannelConfig_HVAC hvacConfig{};
  bool configOffered = false;
  bool scheduleOffered = false;
  bool weekly = false;
  TChannelConfig_WeeklySchedule schedule = MideaHvac::defaultSchedule();
  std::optional<THVACValue> lastScheduled;
  uint32_t lastScheduleCheck = 0;
  bool retryLater = false;
  uint8_t manualMode = SUPLA_HVAC_MODE_NOT_SET;
  int manualTarget = 0;
  uint8_t confirmedMode = SUPLA_HVAC_MODE_OFF;
  int confirmedTarget = 0;
};

bool validTopic(const std::string &topic) {
  return !topic.empty() && topic.find_first_of("+#") == std::string::npos &&
         topic.find('\0') == std::string::npos;
}

template <bool thermostat>
bool AddMideaChannel(const Supla::Linux::ChannelFactoryContext &context) {
  const auto &ch = context.channel;
  auto &config = context.config;
  auto stateParameter = config.getAndMarkChannelParameter(ch, "state_topic");
  if (!stateParameter || !validTopic(stateParameter.as<std::string>())) {
    SUPLA_LOG_ERROR("Channel[%d] config: invalid Midea state_topic",
                    context.channelNumber);
    return false;
  }
  const auto stateTopic = stateParameter.as<std::string>();
  int expirationSec = kExpirationSec;
  if (auto parameter =
          config.getAndMarkChannelParameter(ch, "expiration_time_sec")) {
    expirationSec = parameter.as<int>();
    if (expirationSec < 1 || expirationSec > 86400) {
      SUPLA_LOG_ERROR("Channel[%d] config: Midea expiration outside 1..86400 s",
                      context.channelNumber);
      return false;
    }
  }
  try {
    Supla::LinuxMqttClient::getInstance(config)->subscribeTopic(stateTopic);
  } catch (const std::exception &) {
    SUPLA_LOG_ERROR("Channel[%d] config: Midea requires a valid mqtt section",
                    context.channelNumber);
    return false;
  }
  if constexpr (thermostat) {
    auto setParameter = config.getAndMarkChannelParameter(ch, "set_topic");
    if (!setParameter || !validTopic(setParameter.as<std::string>()) ||
        setParameter.as<std::string>() == stateTopic) {
      SUPLA_LOG_ERROR("Channel[%d] config: invalid Midea set_topic",
                      context.channelNumber);
      return false;
    }
    int thermometerChannel = -1;
    if (auto parameter =
            config.getAndMarkChannelParameter(ch, "thermometer_channel")) {
      thermometerChannel = parameter.as<int>();
      if (thermometerChannel < 0 || thermometerChannel >= SUPLA_CHANNELMAXCOUNT) {
        SUPLA_LOG_ERROR("Channel[%d] config: invalid Midea thermometer_channel",
                        context.channelNumber);
        return false;
      }
    }
    return config.addCommonChannelParameters(
        ch, new MideaThermostat(stateTopic, setParameter.as<std::string>(),
                                expirationSec, thermometerChannel));
  } else {
    return config.addCommonChannelParameters(
        ch, new MideaThermometer(stateTopic, expirationSec));
  }
}

}  // namespace

namespace Supla::Linux {

void initMideaAcExtension() {
  auto &registry = ChannelFactoryRegistry::instance();
  registry.registerFactory("midea_ac", "MideaThermostat", AddMideaChannel<true>);
  registry.registerFactory("midea_ac", "MideaThermometer", AddMideaChannel<false>);
}

}  // namespace Supla::Linux
