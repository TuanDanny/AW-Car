#pragma once

#include <cstdint>

namespace motion::reflex_timing {
constexpr uint64_t kRangeFreshUs = 250000;
constexpr uint32_t kResumeMarginMm = 50;
constexpr uint64_t kAckTimeoutUs = 50000;
// Tolerate a bounded missed 50 ms Web heartbeat; expiry still latches STOP.
constexpr uint64_t kLeaseUs = 250000;
constexpr uint64_t kSettleUs = 250000;
// Bound an active search burst, not the driver's hold. Parked search keeps
// its attempt history and may use an eligible untried or confirmed retry.
constexpr uint64_t kSearchUs = 3000000;
constexpr uint64_t kScanAcquireUs = 250000;
// Trial evidence, not pose estimation: independent fresh acquisitions
// spanning a stable interval, with hysteresis between closed and open.
constexpr uint32_t kRetryChangeMm = 150;
constexpr uint64_t kRetryStableUs = 100000;
constexpr uint64_t kEncounterClearUs = 1000000;
// Absolute phase-entry deadlines (not PWM/ACK-relative). Allow one nominal
// 5 ms loop tick to observe expiry; safety conditions can stop earlier.
// Trial turn pulse: allow breakaway and useful rotation before a stopped survey.
// Time-based only; no calibrated angular displacement or minimum angle claim.
constexpr uint64_t kSearchStepUs = 200000;
// Trial: give the existing startup envelope a longer bounded reverse pulse.
// Not calibrated on loaded motors; never extend for wake/reversal/ACK.
constexpr uint64_t kReverseMinUs = 120000;
constexpr uint64_t kReverseMaxUs = 250000;
constexpr uint32_t kReverseNearMm = 200;
constexpr uint64_t reverse_duration_us(uint32_t nearest_mm, uint32_t clearance_mm) {
    if (clearance_mm <= kReverseNearMm || nearest_mm <= kReverseNearMm) return kReverseMaxUs;
    if (nearest_mm >= clearance_mm) return kReverseMinUs;
    return kReverseMinUs + (kReverseMaxUs - kReverseMinUs) *
        (clearance_mm - nearest_mm) / (clearance_mm - kReverseNearMm);
}
constexpr uint64_t kGyroFreshUs = 150000;
constexpr uint32_t kReverseMarginMm = 100; // Added to the selected clearance.
} // namespace motion::reflex_timing
