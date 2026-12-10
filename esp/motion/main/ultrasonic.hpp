#pragma once

#include "cJSON.h"
#include "front_avoidance.hpp"
#include "ultrasonic_schedule.hpp"

namespace motion {
constexpr int64_t kUltrasonicDisplayMaxAgeUs = 750000;
struct UltrasonicDiagnostic {
    UltrasonicRange range;
    const char* status;
};
void start_ultrasonic_telemetry();
UltrasonicRanges ultrasonic_ranges();
std::array<UltrasonicDiagnostic, 3> ultrasonic_diagnostics();
UltrasonicRanges ultrasonic_guard_ranges(uint16_t clearance);
void prioritize_ultrasonic(UltrasonicSchedule::Priority priority);
void add_ultrasonic_status(cJSON* sensors);
}
