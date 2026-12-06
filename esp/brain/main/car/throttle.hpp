#pragma once

namespace brain {
inline constexpr int kDefaultThrottlePercent = 1;

// Accepts a 0–100% MCP input. Match the Web dashboard throttle scale.
constexpr int ThrottleToDutyPercent(int throttle) {
    if (throttle == 0) return 0;
    return 64 + ((throttle - 1) * 36 + 49) / 99;
}
} // namespace brain
