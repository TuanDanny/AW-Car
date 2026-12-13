#include "front_avoidance.hpp"

namespace motion {
namespace {
using simple::Action;
using namespace reflex_timing;

bool measured(const UltrasonicRange& sample, uint64_t now, uint64_t since = 0) {
    return sample.quality == RangeQuality::Measured && sample.at_us >= since &&
           FrontAvoidance::fresh(sample, now);
}

// Trial policy: all unusable observations are ignored, not measured clearance.
// A usable pre-survey sample still cannot authorize a new recovery step.
bool front_released(const UltrasonicRange& sample, uint64_t now, uint64_t since,
                    uint16_t clearance) {
    return (measured(sample, now, since) && sample.mm >= clearance + kResumeMarginMm) ||
           !measured(sample, now);
}

bool can_spin(const UltrasonicRanges& observations, uint64_t now, uint16_t clearance) {
    // The front has a separate minimum; BOTH sides use the selected clearance
    // regardless of which side is being tried or whether the other is usable.
    const auto& front = observations[0];
    if (measured(front, now) && front.mm <= kMinSpinClearanceMm) return false;
    for (unsigned side = 1; side <= 2; ++side) {
        const auto& sample = observations[side];
        if (measured(sample, now) && sample.mm <= clearance) return false;
    }
    return true;
}

struct TurnChoice {
    unsigned side{};
    bool probe{};
};

TurnChoice choose_turn(const UltrasonicRanges& observations, uint8_t tried,
                       uint64_t now, uint64_t since, uint16_t clearance) {
    unsigned measured_side = 0, probe_side = 0;
    for (unsigned side = 1; side <= 2; ++side) {
        if (tried & (1U << side)) continue;
        const auto& sample = observations[side];
        if (measured(sample, now, since) && sample.mm > clearance) {
            if (!measured_side || sample.mm > observations[measured_side].mm) measured_side = side;
        } else if (!probe_side && !measured(sample, now)) {
            probe_side = side;
        }
    }
    return measured_side ? TurnChoice{measured_side, false} : TurnChoice{probe_side, probe_side != 0};
}

bool sampled_since(const UltrasonicRanges& observations, uint64_t since, uint64_t now) {
    for (const auto& sample : observations) {
        if (sample.at_us < since || sample.at_us > now || now - sample.at_us > kRangeFreshUs) return false;
    }
    return true;
}
}

simple::Action FrontAvoidance::update_search(uint64_t now, bool zero_ack, uint64_t ack_at_us,
                                             const SearchSensors& search, uint16_t clearance) {
    using namespace reflex_timing;
    const auto elapsed = now - search_started_us_;
    if (elapsed >= kSearchUs) {
        phase_ = Phase::SearchTimeout;
        return Action::Neutral;
    }

    const auto& observations = search.observations;
    const auto& front = observations[0];
    const auto& rear = search.rear_observation;
    const bool gyro_fresh = timestamp_fresh(search.gyro_at_us, now, kGyroFreshUs);
    const uint32_t reverse_clearance = clearance + kReverseMarginMm;

    if (phase_ == Phase::SearchReverse) {
        if (measured(rear, now) && rear.mm <= reverse_clearance) {
            blocked_ranges_ = Rear;
            phase_ = Phase::SearchBlocked;
            return Action::Neutral;
        }
        if (gyro_fresh && now - step_since_us_ < kReverseStepUs) return Action::Backward;
        begin_scan();
        return Action::Neutral;
    }
    if (phase_ == Phase::SearchStep || phase_ == Phase::SearchProbe) {
        // A transient clear/no-echo front reading while turning is not a
        // completed survey. Finish the bounded pulse unless a guard cuts it;
        // only decide to advance from the stopped, post-settle survey below.
        if (gyro_fresh && can_spin(observations, now, clearance) &&
            now - step_since_us_ < kSearchStepUs) return turn_;
        begin_scan();
        return Action::Neutral;
    }

    if (!zero_ack) {
        begin_scan();
        return Action::Neutral;
    }
    if (!zero_since_us_) zero_since_us_ = ack_at_us;
    if (!gyro_fresh || search.prior_quiet_us < zero_since_us_ ||
        search.prior_quiet_us >= search.gyro_at_us || now - zero_since_us_ < kSettleUs) {
        scan_since_us_ = 0;
        return Action::Neutral;
    }

    if (!scan_since_us_) scan_since_us_ = now;
    const bool scan_expired = now - scan_since_us_ >= kScanAcquireUs;
    if (!scan_expired && !sampled_since(observations, scan_since_us_, now)) return Action::Neutral;

    if (front_released(front, now, scan_since_us_, clearance)) {
        phase_ = Phase::Forward;
        return Action::Forward;
    }

    if (can_spin(observations, now, clearance)) {
        const auto choice = choose_turn(observations, tried_sides_, now, scan_since_us_, clearance);
        if (choice.side && kSearchUs - elapsed >= kSearchStepUs) {
            tried_sides_ |= uint8_t(1U << choice.side);
            turn_ = choice.side == 1 ? Action::Left : Action::Right;
            step_since_us_ = now;
            phase_ = choice.probe ? Phase::SearchProbe : Phase::SearchStep;
            return turn_;
        }
    }
    if (!reversed_ && kSearchUs - elapsed >= kReverseStepUs) {
        if (!measured(rear, now) || (measured(rear, now, scan_since_us_) && rear.mm > reverse_clearance)) {
            reversed_ = true;
            tried_sides_ = 0;
            step_since_us_ = now;
            phase_ = Phase::SearchReverse;
            return Action::Backward;
        }
    }
    // A direction can open while the driver is still holding Forward.
    // Keep sampling while stopped within the original recovery budget.
    return Action::Neutral;
}
} // namespace motion
