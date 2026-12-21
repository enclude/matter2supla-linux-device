// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include <supla/log_wrapper.h>
#include <supla/parser/json.h>
#include <supla/sensor/electricity_meter_parsed.h>
#include <supla/source/mqtt_src.h>
#include <supla/time.h>

#include <cmath>
#include <string>
#include <utility>
#include <vector>

#include "linux_channel_factory.h"
#include "linux_mqtt_client.h"
#include "linux_yaml_config.h"

namespace {

constexpr uint32_t kPollMs = 100;
constexpr int kDefaultExpirationSec = 15;
constexpr int kTotalPhase = 2;  // Obie sumy na L3, jak w starszej konfiguracji DTSU.
constexpr int kTicksPerKwh = 100000;

struct Measurement {
  const char *key;
  double min;
  double max;

  bool validIn(const nlohmann::json &sample) const {
    const auto field = sample.find(key);
    if (field == sample.end() || !field->is_number()) {
      return false;
    }
    const double value = field->get<double>();
    return std::isfinite(value) && value >= min && value <= max;
  }
};

// Skrócona wartość kanału przechowuje pobór w uint32 w setnych kWh.
constexpr Measurement kImport{"import_kwh", 0, 42949672.95999};
constexpr Measurement kExport{"export_kwh", 0, 1e12};

using namespace Supla::Parser;
constexpr Measurement kMeasurements[] = {
    {Frequency, 0, 655.35},
    {Voltage1, 0, 655.35}, {Voltage2, 0, 655.35}, {Voltage3, 0, 655.35},
    {Current1, 0, 655.35}, {Current2, 0, 655.35}, {Current3, 0, 655.35},
    {PowerActive1, -21474836, 21474836},
    {PowerActive2, -21474836, 21474836},
    {PowerActive3, -21474836, 21474836},
    {PowerFactor1, -1, 1}, {PowerFactor2, -1, 1}, {PowerFactor3, -1, 1},
};

class DtsuParser : public Json {
 public:
  explicit DtsuParser(Supla::Source::Source *source) : Json(source) {}

  bool load(const std::string &payload) {
    // Cała ramka musi pochodzić z tej samej próbki i pasować do zakresów
    // protokołu SUPLA po przeskalowaniu przez ElectricityMeterParsed.
    auto sample = nlohmann::json::parse(payload, nullptr, false);
    sourceValid = false;
    if (!sample.is_object()) {
      return false;
    }
    const auto online = sample.find("online");
    if (online != sample.end() && (!online->is_boolean() || !online->get<bool>())) {
      return false;
    }
    for (const auto &measurement : kMeasurements) {
      if (!measurement.validIn(sample)) {
        return false;
      }
    }
    if ((sample.contains(kImport.key) || sample.contains(kExport.key)) &&
        (!kImport.validIn(sample) || !kExport.validIn(sample))) {
      return false;
    }
    json = std::move(sample);
    sourceValid = true;
    return true;
  }

  bool refreshSource() override { return sourceValid; }
  bool hasEnergy() const { return json.contains(kImport.key); }
};

class DtsuMeter : public Supla::Sensor::ElectricityMeterParsed {
 public:
  DtsuMeter(Supla::Source::Mqtt *source, std::string stateTopic,
            uint32_t expirationSec)
      : ElectricityMeterParsed(nullptr),
        dtsuParser(source),
        stateTopics{std::move(stateTopic)},
        expirationMs(expirationSec * 1000) {
    parser = &dtsuParser;
    for (const auto &measurement : kMeasurements) {
      setMapping(measurement.key, measurement.key);
    }
    extChannel.setStateOffline();
    extChannel.unsetFlag(SUPLA_CHANNEL_FLAG_CALCFG_RESET_COUNTERS);
  }

  void iterateAlways() override {
    const auto now = millis();
    if (now - lastReadTime >= kPollMs) {
      lastReadTime = now;
      readValuesFromDevice();
      updateChannelValues();
    }
  }

  void readValuesFromDevice() override {
    const auto &client = Supla::LinuxMqttClient::getInstance();
    const auto messages = client->getMessages(stateTopics);
    const auto &message = messages.front();
    const auto now = millis();
    const bool fresh = message.currentSession && !message.retained &&
                       (now ? now : 1) - message.updatedMs < expirationMs;
    if (!fresh) {
      lastRevision = message.revision;
      goOffline();
      return;
    }
    if (message.revision == lastRevision) {
      return;
    }

    lastRevision = message.revision;
    if (!dtsuParser.load(message.content)) {
      goOffline();
      return;
    }

    ElectricityMeterParsed::readValuesFromDevice();
    if (isDataErrorLogged) {
      goOffline();
    } else {
      if (dtsuParser.hasEnergy()) {
        setFwdActEnergy(kTotalPhase,
                        std::llround(dtsuParser.getValue(kImport.key) * kTicksPerKwh));
        setRvrActEnergy(kTotalPhase,
                        std::llround(dtsuParser.getValue(kExport.key) * kTicksPerKwh));
      } else {
        clearEnergy();
      }
      // Potrzebne także wtedy, gdy zmienił się tylko pomiar rozszerzony.
      lastChannelUpdateTime = 0;
    }
  }

 private:
  void clearEnergy() {
    // resetReadParameters zachowuje liczniki. Krótka wartość kanału sumuje
    // je nawet po wycofaniu flag energii, więc wyczyść także oba pola.
    emValue.total_forward_active_energy[kTotalPhase] = 0;
    emValue.total_reverse_active_energy[kTotalPhase] = 0;
    emValue.measured_values &=
        ~(EM_VAR_FORWARD_ACTIVE_ENERGY | EM_VAR_REVERSE_ACTIVE_ENERGY);
  }

  void goOffline() {
    if (extChannel.isStateOnline() || emValue.measured_values != 0) {
      extChannel.setStateOffline();
      resetReadParameters();
      clearEnergy();
      emValue.measured_values = 0;
      lastChannelUpdateTime = 0;
    }
  }

  DtsuParser dtsuParser;
  const std::vector<std::string> stateTopics;
  const uint32_t expirationMs;
  uint32_t lastRevision = 0;
};

bool AddDtsuMeter(const Supla::Linux::ChannelFactoryContext &context) {
  const auto source = context.channel["source"];
  auto mqttSource = dynamic_cast<Supla::Source::Mqtt *>(context.source);
  if (!mqttSource || !source.IsMap() || !source["state_topic"] ||
      mqttSource->getDocumentIds().size() != 1 ||
      (source["sub_topics"] && source["sub_topics"].size() != 0) ||
      context.parser) {
    SUPLA_LOG_ERROR("Channel[%d] config: DtsuMeter requires one MQTT topic",
                    context.channelNumber);
    return false;
  }
  const auto topic = source["state_topic"].as<std::string>();
  const int expirationSec =
      source["expiration_time_sec"].as<int>(kDefaultExpirationSec);
  if (topic.empty() || topic.find_first_of("+#") != std::string::npos ||
      topic.find('\0') != std::string::npos ||
      expirationSec < 1 ||
      expirationSec > static_cast<int>(Supla::Source::Mqtt::MaximumExpirationTimeSec)) {
    SUPLA_LOG_ERROR("Channel[%d] config: invalid DtsuMeter MQTT source",
                    context.channelNumber);
    return false;
  }
  return context.config.addCommonChannelParameters(
      context.channel, new DtsuMeter(mqttSource, topic, expirationSec));
}

}  // namespace

namespace Supla::Linux {

void initDtsuMeterExtension() {
  ChannelFactoryRegistry::instance().registerFactory(
      "dtsu_meter", "DtsuMeter", AddDtsuMeter);
}

}  // namespace Supla::Linux
