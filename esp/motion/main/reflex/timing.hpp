#pragma once

#include <cstdint>

namespace motion::reflex_timing {
constexpr uint64_t kRangeFreshUs = 250000;
constexpr uint32_t kResumeMarginMm = 50;
constexpr uint64_t kAckTimeoutUs = 50000;
// Tolerate a bounded missed 50 ms Web heartbeat; expiry still latches STOP.
constexpr uint64_t kLeaseUs = 250000;
// On an action change, a nearly-expired reading is refreshed while stopped.
constexpr uint64_t kGuardReuseUs = 100000;
constexpr uint64_t kGuardAcquireUs = 300000;
constexpr uint64_t kSettleUs = 250000;
constexpr uint64_t kSearchUs = 3000000;
constexpr uint64_t kScanAcquireUs = 250000;
// Absolute phase-entry deadlines (not PWM/ACK-relative). Allow one nominal
// 5 ms loop tick to observe expiry; safety conditions can stop earlier.
// Trial turn pulse: allow breakaway and useful rotation before a stopped survey.
// Time-based only; no calibrated angular displacement or minimum angle claim.
constexpr uint64_t kSearchStepUs = 200000;
// Trial: give the existing startup envelope a longer bounded reverse pulse.
// Not calibrated on loaded motors; never extend for wake/reversal/ACK.
constexpr uint64_t kReverseStepUs = 150000;
constexpr uint64_t kGyroFreshUs = 150000;
constexpr uint32_t kMinSpinClearanceMm = 200; // Front-only minimum; both sides use selected clearance.
constexpr uint32_t kReverseMarginMm = 100; // Added to the selected clearance.
} // namespace motion::reflex_timing
