// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "../extensions/midea_ac/weekly_schedule.h"

#include <cassert>
#include <cstdlib>

int main() {
  using namespace MideaHvac;
  auto plan = defaultSchedule();
  assert(validSchedule(plan));
  for (int q = 0; q < SUPLA_WEEKLY_SCHEDULE_VALUES_SIZE; ++q) {
    assert(programId(plan, q) == 0);
  }
  plan.Quarters[0] = 0x21;
  plan.Quarters[335] = 0x43;
  assert(validSchedule(plan));
  assert(programId(plan, 0) == 1 && programId(plan, 1) == 2);
  assert(programId(plan, 670) == 3 && programId(plan, 671) == 4);
  assert(scheduleValue(plan, 0).Mode == SUPLA_HVAC_MODE_OFF);
  assert(scheduleValue(plan, 1).SetpointTemperatureHeat == 2100);
  assert(scheduleValue(plan, 2).SetpointTemperatureCool == 2400);
  assert(scheduleValue(plan, 3).Flags ==
         (SUPLA_HVAC_VALUE_FLAG_SETPOINT_TEMP_HEAT_SET |
          SUPLA_HVAC_VALUE_FLAG_SETPOINT_TEMP_COOL_SET));
  plan.Quarters[335] = 0x50;
  assert(!validSchedule(plan));
  plan.Quarters[335] = 0x00;
  plan.Program[2].SetpointTemperatureCool = 1900;
  assert(!validSchedule(plan));
  plan.Program[2] = {};
  assert(validSchedule(plan));
  plan.Quarters[40] = 0x31;
  assert(!validSchedule(plan));
  plan.Program[2].Mode = SUPLA_HVAC_MODE_CMD_WEEKLY_SCHEDULE;
  assert(!validSchedule(plan));

  setenv("TZ", "Europe/Warsaw", 1);
  tzset();
  assert(!localQuarter(0));
  const auto utc = [](int month, int day, int hour, int minute) {
    std::tm t{};
    t.tm_year = 126;
    t.tm_mon = month - 1;
    t.tm_mday = day;
    t.tm_hour = hour;
    t.tm_min = minute;
    return timegm(&t);
  };
  // Niedziela 4 stycznia, zmiana kwadransa i następnego dnia.
  assert(localQuarter(utc(1, 3, 22, 59)) == 671);
  assert(localQuarter(utc(1, 3, 23, 0)) == 0);
  assert(localQuarter(utc(1, 3, 23, 14)) == 0);
  assert(localQuarter(utc(1, 3, 23, 15)) == 1);
  assert(localQuarter(utc(1, 4, 23, 0)) == 96);
  // Zmiana czasu wiosną i jesienią w Polsce.
  assert(localQuarter(utc(3, 29, 0, 59)) == 7);
  assert(localQuarter(utc(3, 29, 1, 0)) == 12);
  assert(localQuarter(utc(10, 25, 0, 59)) == 11);
  assert(localQuarter(utc(10, 25, 1, 0)) == 8);
}
