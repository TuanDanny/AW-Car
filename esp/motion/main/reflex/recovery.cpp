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

bool can_spin(const UltrasonicRanges& observations, unsigned side, uint64_t now, uint16_t clearance) {
    // Retain the independent front minimum; only the intended turn side
    // uses the selected clearance. The opposite side never vetoes this turn.
    const auto& front = observations[0];
    if (measured(front, now) && front.mm <= kMinSpinClearanceMm) return false;
    const auto& sample = observations[side];
    return !measured(sample, now) || sample.mm > clearance;
}

struct TurnChoice {
    unsigned side{};
    bool probe{};
};

TurnChoice choose_turn(const UltrasonicRanges& observations, uint8_t eligible,
                       uint64_t now, uint64_t since, uint16_t clearance) {
    unsigned measured_side = 0, probe_side = 0;
    for (unsigned side = 1; side <= 2; ++side) {
        if (!(eligible & (1U << side)) || !can_spin(observations, side, now, clearance)) continue;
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

// Opportunity bits are not distance measurements. Track each turn direction
// independently, including while parked waiting for an untried opening.
uint8_t opportunities(const SearchSensors& search, uint64_t now, uint16_t clearance) {
    if (!search.gyro_at_us || search.gyro_at_us > now || now-search.gyro_at_us > kGyroFreshUs) return 0;
    uint8_t result = 0;
    for (unsigned side = 1; side <= 2; ++side)
        if (can_spin(search.observations, side, now, clearance)) result |= uint8_t(1U << side);
    if (!measured(search.rear_observation, now) || search.rear_observation.mm > clearance+kReverseMarginMm)
        result |= Rear;
    return result;
}
}

simple::Action FrontAvoidance::update_search(uint64_t now, bool zero_ack, uint64_t ack_at_us,
                                             const SearchSensors& search, uint16_t clearance) {
    using namespace reflex_timing;
    const auto elapsed = now - search_started_us_;
    const auto& observations = search.observations;
    const auto& front = observations[0];
    const auto& rear = search.rear_observation;
    const bool gyro_fresh = timestamp_fresh(search.gyro_at_us, now, kGyroFreshUs);
    const uint32_t reverse_clearance = clearance + kReverseMarginMm;
    const auto open = opportunities(search, now, clearance);
    const auto park = [&](Phase phase) {
        if (recovery_step(phase_)) begin_scan();
        phase_ = phase;
        parked_open_ = open;
        // A reverse interrupted by the rear guard must still be able to
        // survey the unused turn options after the confirmed stop.
        parked_new_ = phase == Phase::SearchBlocked ? open & (Left|Right) : 0;
    };
    if (elapsed >= kSearchUs && phase_ != Phase::SearchTimeout && phase_ != Phase::SearchBlocked) {
        park(Phase::SearchTimeout);
        return Action::Neutral;
    }

    if (phase_ == Phase::SearchReverse) {
        if (measured(rear, now) && rear.mm <= reverse_clearance) {
            blocked_ranges_ = Rear;
            park(Phase::SearchBlocked);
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
        const unsigned side = turn_ == Action::Left ? 1 : 2;
        if (gyro_fresh && can_spin(observations, side, now, clearance) &&
            now - step_since_us_ < kSearchStepUs) return turn_;
        begin_scan();
        return Action::Neutral;
    }

    const bool parked = phase_ == Phase::SearchTimeout || phase_ == Phase::SearchBlocked;
    if (parked) {
        // A new opportunity may re-enable an unused step; time alone never
        // resets the attempt history. Keep observing even while gyro is lost.
        parked_new_ = (parked_new_ | (open & ~parked_open_)) & open;
        parked_open_ = open;
    }
    if (!zero_ack) {
        scan_since_us_ = zero_since_us_ = 0;
        return Action::Neutral;
    }
    if (!zero_since_us_) zero_since_us_ = ack_at_us;
    if (!gyro_fresh || search.prior_quiet_us < zero_since_us_ ||
        search.prior_quiet_us >= search.gyro_at_us || now - zero_since_us_ < kSettleUs) {
        scan_since_us_ = 0;
        return Action::Neutral;
    }

    if (!scan_since_us_) scan_since_us_ = now;
    // The front alone can authorize Forward after a settled stop. No reason
    // to wait for unrelated side samples once the new front reading is clear.
    if (measured(front, now, scan_since_us_) && front.mm >= clearance+kResumeMarginMm) {
        blocked_ranges_ = 0;
        phase_ = Phase::Forward;
        return Action::Forward;
    }
    const bool scan_expired = now - scan_since_us_ >= kScanAcquireUs;
    if (!scan_expired && !sampled_since(observations, scan_since_us_, now)) return Action::Neutral;

    if (front_released(front, now, scan_since_us_, clearance)) {
        blocked_ranges_ = 0;
        phase_ = Phase::Forward;
        return Action::Forward;
    }

    const uint8_t eligible = (parked ? parked_new_ : open) & (Left|Right) & ~tried_sides_;
    if (eligible) {
        const auto choice = choose_turn(observations, eligible, now, scan_since_us_, clearance);
        if (choice.side && (parked || kSearchUs - elapsed >= kSearchStepUs)) {
            if (parked) search_started_us_ = now;
            blocked_ranges_ = 0;
            tried_sides_ |= uint8_t(1U << choice.side);
            turn_ = choice.side == 1 ? Action::Left : Action::Right;
            step_since_us_ = now;
            phase_ = choice.probe ? Phase::SearchProbe : Phase::SearchStep;
            return turn_;
        }
    }
    if (!reversed_ && (parked ? (parked_new_ & Rear) != 0 : kSearchUs - elapsed >= kReverseStepUs)) {
        if (!measured(rear, now) || (measured(rear, now, scan_since_us_) && rear.mm > reverse_clearance)) {
            reversed_ = true;
            tried_sides_ = 0;
            if (parked) search_started_us_ = now;
            blocked_ranges_ = 0;
            step_since_us_ = now;
            phase_ = Phase::SearchReverse;
            return Action::Backward;
        }
    }
    // Wait indefinitely with a valid hold. A fixed scene cannot keep
    // resetting the turn/reverse attempts; only a new opportunity or a
    // released front changes the output. Lease/ACK checks still run above.
    return Action::Neutral;
}
} // namespace motion
