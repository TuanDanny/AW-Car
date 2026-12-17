#pragma once

#include "simple/protocol.hpp"
#include "timing.hpp"
#include <array>

namespace motion {
enum class RangeQuality : uint8_t { Measured, NoEcho, WeakSignal, Unavailable };

struct UltrasonicRange {
    uint32_t mm{};
    uint64_t at_us{};
    RangeQuality quality{RangeQuality::Measured};
};
using UltrasonicRanges = std::array<UltrasonicRange, 3>; // U19, U20, U21.

// Explicit user policy: unavailable, failed and stale sensors are ignored
// by movement guards, but cannot be evidence of measured clearance.
// Keep raw observations separately for recovery; do not synthesize distance
// or a fresh acquisition timestamp for an unusable guard sample.
inline UltrasonicRange guard_sample(uint32_t mm, int64_t started_us, bool valid,
                                     uint64_t now) {
    if (valid && mm && started_us > 0 && uint64_t(started_us) <= now &&
        now - uint64_t(started_us) <= reflex_timing::kRangeFreshUs)
        return {mm, uint64_t(started_us)};
    return {0, 0, RangeQuality::Unavailable};
}

constexpr uint16_t kDefaultClearanceMm = 500;
constexpr bool valid_clearance_mm(uint32_t mm) {
    return mm >= 300 && mm <= 700 && mm % 100 == 0;
}

enum RangeDirection : uint8_t { Front = 1, Left = 2, Right = 4, Rear = 8 };

constexpr uint8_t required_ranges(simple::Action action) {
    using simple::Action;
    switch (action) {
        case Action::Forward: return Front;
        case Action::Backward: return Rear;
        case Action::ForwardLeft: return Front | Left;
        case Action::ForwardRight: return Front | Right;
        // The action names describe the nose. The tail swings toward the opposite side.
        case Action::BackwardLeft: return Rear | Right;
        case Action::BackwardRight: return Rear | Left;
        case Action::Left: return Left;
        case Action::Right: return Right;
        case Action::PivotLeft: return Front | Left;
        case Action::PivotRight: return Front | Right;
        default: return 0;
    }
}
} // namespace motion
