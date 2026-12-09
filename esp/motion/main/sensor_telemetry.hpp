#pragma once
#include "cJSON.h"
#include <cstdint>

namespace motion {
void start_edge_inputs();
void start_mpu_telemetry();
struct MpuDiagnostic {
    int identity;
    bool fresh;
    int accel_z_mg;
    int address;
};
MpuDiagnostic mpu_diagnostic();

struct MpuStillness {
    uint64_t sampled_us{};
    uint64_t prior_quiet_us{};
};
MpuStillness mpu_stillness();
void add_sensor_status(cJSON* status);
}
