#pragma once

#include "cJSON.h"

namespace motion {
void start_ultrasonic_telemetry();
void add_ultrasonic_status(cJSON* sensors);
}
