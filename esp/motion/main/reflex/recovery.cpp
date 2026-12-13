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

bool can_spin(const UltrasonicRange& sample, uint64_t now, uint16_t clearance) {
    // Only the intended side is supplied: neither front nor opposite nor rear
    // range can veto a spin. Unusable samples are permission, not distance.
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
        const auto& sample = observations[side];
        if (!(eligible & (1U << side)) || !can_spin(sample, now, clearance)) continue;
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

uint8_t FrontAvoidance::confirmed_retries(const UltrasonicRanges& observations, uint64_t now,
                                         uint16_t clearance) {
    uint8_t result = 0;
    for (unsigned side = 1; side <= 2; ++side) {
        const auto bit = uint8_t(1U << side);
        if (!(tried_sides_ & bit) || (retried_sides_ & bit)) continue;
        auto& e = retry_[side-1];
        const auto& s = observations[side];
        // Invalid/old readings still allow an untried probe, but never prove
        // a scene change. Do not count one acquisition on repeated ticks.
        if (!measured(s, now, scan_since_us_)) {
            e.count = 0; e.trend = 0;
            continue;
        }
        const int8_t trend = !e.anchor_mm ? -1 :
            s.mm + kRetryChangeMm <= e.anchor_mm ? -1 :
            s.mm >= e.anchor_mm + kRetryChangeMm && s.mm >= clearance+kResumeMarginMm ? 1 : 0;
        if (s.at_us < e.last_us) { e.count = 0; e.trend = 0; continue; }
        if (s.at_us > e.last_us) {
            e.last_us = s.at_us;
            if (!trend) { e.count = 0; e.trend = 0; }
            else if (trend != e.trend) { e.trend = trend; e.count = 1; e.candidate_mm = s.mm; }
            else if (e.count < 2) {
                ++e.count;
                // For a lower reference use the larger of the two readings.
                if (s.mm > e.candidate_mm) e.candidate_mm = s.mm;
            }
            if (e.count >= 2 && trend < 0) {
                e.anchor_mm = e.candidate_mm;
                e.count = 0; e.trend = 0;
            }
        }
        if (trend > 0 && e.trend == 1 && e.count >= 2) result |= bit;
    }
    return result;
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
    const auto park = [&](Phase phase) {
        if (recovery_step(phase_)) begin_scan();
        phase_ = phase;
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
        // Any front reading while turning is not a completed survey.
        // Finish the bounded pulse unless the intended side or safety cuts it;
        // only decide to advance from the stopped, post-settle survey below.
        const unsigned side = turn_ == Action::Left ? 1 : 2;
        if (gyro_fresh && can_spin(observations[side], now, clearance) &&
            now - step_since_us_ < kSearchStepUs) return turn_;
        begin_scan();
        return Action::Neutral;
    }

    const bool parked = phase_ == Phase::SearchTimeout || phase_ == Phase::SearchBlocked;
    if (!zero_ack) {
        scan_since_us_ = zero_since_us_ = 0;
        reset_retry_confirmation();
        return Action::Neutral;
    }
    if (!zero_since_us_) zero_since_us_ = ack_at_us;
    if (!gyro_fresh || search.prior_quiet_us < zero_since_us_ ||
        search.prior_quiet_us >= search.gyro_at_us || now - zero_since_us_ < kSettleUs) {
        scan_since_us_ = 0;
        reset_retry_confirmation();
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

    // Re-evaluate unused directions every settled survey, even if a burst
    // expired while waiting for gyro. No need for a synthetic open edge.
    const auto retry = confirmed_retries(observations, now, clearance);
    const uint8_t eligible = (Left|Right) & (~tried_sides_ | retry);
    if (eligible) {
        const auto choice = choose_turn(observations, eligible, now, scan_since_us_, clearance);
        if (choice.side) {
            // Prefer the available turn over a shorter reverse. If this
            // burst has insufficient time, stay stopped until it parks.
            if (!parked && kSearchUs - elapsed < kSearchStepUs) return Action::Neutral;
            if (parked) search_started_us_ = now;
            blocked_ranges_ = 0;
            const auto bit = uint8_t(1U << choice.side);
            if (tried_sides_ & bit) retried_sides_ |= bit;
            tried_sides_ |= bit;
            retry_[choice.side-1] = {};
            if (!choice.probe) retry_[choice.side-1].anchor_mm = observations[choice.side].mm;
            turn_ = choice.side == 1 ? Action::Left : Action::Right;
            step_since_us_ = now;
            phase_ = choice.probe ? Phase::SearchProbe : Phase::SearchStep;
            return turn_;
        }
    }
    if (!reversed_ && (parked || kSearchUs - elapsed >= kReverseStepUs)) {
        if (!measured(rear, now) || (measured(rear, now, scan_since_us_) && rear.mm > reverse_clearance)) {
            reversed_ = true;
            // A reverse request (including an interrupted pulse) does not
            // establish a pose change. Keep the attempt history; the next
            // stopped survey can unlock a tried side with measured evidence.
            if (parked) search_started_us_ = now;
            blocked_ranges_ = 0;
            step_since_us_ = now;
            phase_ = Phase::SearchReverse;
            return Action::Backward;
        }
    }
    // Wait indefinitely with a valid hold. A fixed scene cannot keep
    // resetting the turn/reverse attempts. Only a remaining eligible step,
    // confirmed range improvement or released front changes the output.
    return Action::Neutral;
}
} // namespace motion
