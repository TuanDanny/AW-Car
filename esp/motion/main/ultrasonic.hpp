#pragma once

#include "cJSON.h"
#include "front_avoidance.hpp"
#include "ultrasonic_schedule.hpp"

namespace motion {
constexpr int64_t kUltrasonicDisplayMaxAgeUs = 750000;
void start_ultrasonic_telemetry();
UltrasonicRanges ultrasonic_ranges();
void prioritize_ultrasonic(UltrasonicSchedule::Priority priority);
void add_ultrasonic_status(cJSON* sensors);
}
