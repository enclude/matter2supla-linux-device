// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <supla-common/proto.h>

#include <cstdint>
#include <ctime>
#include <optional>

namespace MideaHvac {

constexpr int kSetpointMin = 1600;
constexpr int kSetpointMax = 3000;

inline bool validTarget(int target) {
  return target >= kSetpointMin && target <= kSetpointMax;
}

inline TChannelConfig_WeeklySchedule defaultSchedule() {
  // Presety do edycji w aplikacji. We wszystkich kwadransach urządzenie
  // pozostaje wyłączone, dopóki użytkownik nie przypisze programu.
  TChannelConfig_WeeklySchedule config{};
  config.Program[0].Mode = SUPLA_HVAC_MODE_HEAT;
  config.Program[0].SetpointTemperatureHeat = 2100;
  config.Program[1].Mode = SUPLA_HVAC_MODE_COOL;
  config.Program[1].SetpointTemperatureCool = 2400;
  config.Program[2].Mode = SUPLA_HVAC_MODE_HEAT_COOL;
  config.Program[2].SetpointTemperatureHeat = 2000;
  config.Program[2].SetpointTemperatureCool = 2400;
  config.Program[3].Mode = SUPLA_HVAC_MODE_HEAT;
  config.Program[3].SetpointTemperatureHeat = 1800;
  return config;
}

inline bool validProgram(const TWeeklyScheduleProgram &program) {
  const auto heat = program.SetpointTemperatureHeat;
  const auto cool = program.SetpointTemperatureCool;
  switch (program.Mode) {
    case SUPLA_HVAC_MODE_NOT_SET:
      return true;
    case SUPLA_HVAC_MODE_HEAT:
      return validTarget(heat);
    case SUPLA_HVAC_MODE_COOL:
      return validTarget(cool);
    case SUPLA_HVAC_MODE_HEAT_COOL:
      return validTarget(heat) && validTarget(cool) && heat <= cool;
    default:
      return false;
  }
}

// Numer zero oznacza wyłączenie. Niedziela jest pierwszym dniem tygodnia,
// wcześniejszy kwadrans zajmuje młodsze cztery bity.
inline int programId(const TChannelConfig_WeeklySchedule &config, int quarter) {
  return (config.Quarters[quarter / 2] >> ((quarter % 2) * 4)) & 0x0F;
}

inline bool validSchedule(const TChannelConfig_WeeklySchedule &config) {
  for (const auto &program : config.Program) {
    if (!validProgram(program)) {
      return false;
    }
  }
  for (int q = 0; q < SUPLA_WEEKLY_SCHEDULE_VALUES_SIZE; ++q) {
    const auto id = programId(config, q);
    if (id > SUPLA_WEEKLY_SCHEDULE_PROGRAMS_MAX_SIZE ||
        (id && config.Program[id - 1].Mode == SUPLA_HVAC_MODE_NOT_SET)) {
      return false;
    }
  }
  return true;
}

inline std::optional<int> localQuarter(std::time_t now) {
  std::tm local{};
  if (!localtime_r(&now, &local) || local.tm_year < 120) {
    return std::nullopt;
  }
  return (local.tm_wday * 24 + local.tm_hour) * 4 + local.tm_min / 15;
}

inline THVACValue scheduleValue(const TChannelConfig_WeeklySchedule &config, int id) {
  THVACValue value{};
  if (id == 0) {
    value.Mode = SUPLA_HVAC_MODE_OFF;
    return value;
  }
  const auto &program = config.Program[id - 1];
  value.Mode = program.Mode;
  if (value.Mode != SUPLA_HVAC_MODE_COOL) {
    value.SetpointTemperatureHeat = program.SetpointTemperatureHeat;
    value.Flags |= SUPLA_HVAC_VALUE_FLAG_SETPOINT_TEMP_HEAT_SET;
  }
  if (value.Mode != SUPLA_HVAC_MODE_HEAT) {
    value.SetpointTemperatureCool = program.SetpointTemperatureCool;
    value.Flags |= SUPLA_HVAC_VALUE_FLAG_SETPOINT_TEMP_COOL_SET;
  }
  return value;
}

}  // namespace MideaHvac
