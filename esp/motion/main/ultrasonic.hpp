#pragma once

#include "cJSON.h"
#include "front_avoidance.hpp"

namespace motion {
void start_ultrasonic_telemetry();
UltrasonicRanges ultrasonic_ranges();
void prioritize_front_ultrasonic(bool enabled);
void add_ultrasonic_status(cJSON* sensors);
}
