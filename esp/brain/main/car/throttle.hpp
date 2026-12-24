#pragma once

namespace brain {
// AW-Car main 8b581ed, throttle alignment introduced by 99deabb.
// The deployed Motion version and this calibration must still be verified on CAR.
inline constexpr int kDefaultThrottlePercent = 15;
inline constexpr int kPttMoveDurationMs = 3000;

// Accepts a 0–100% MCP input. Match the Web dashboard throttle scale.
constexpr int ThrottleToDutyPercent(int throttle) {
    if (throttle == 0) return 0;
    return 64 + ((throttle - 1) * 36 + 49) / 99;
}
} // namespace brain
