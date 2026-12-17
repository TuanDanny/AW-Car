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

bool FrontAvoidance::RetryEvidence::eligible(const UltrasonicRange& s, uint64_t now,
                                             uint64_t since, uint32_t threshold, bool allow_no_echo) {
    if (stage == Stage::Untried) return true; // Existing fail-open first step.
    // A previously measured side may receive one additional probe when fresh,
    // independent no-echo samples persist. Probe consumption changes the
    // stage, so a disconnected sensor cannot trigger repeated turns.
    const bool no_echo = allow_no_echo && stage == Stage::InitialChange &&
        s.quality == RangeQuality::NoEcho && s.at_us >= since &&
        timestamp_fresh(s.at_us, now, kRangeFreshUs);
    if (no_echo && s.at_us >= last_us) {
        if (trend != 2 || (last_us && s.at_us - last_us > kRangeFreshUs)) reset_confirmation();
        if (s.at_us > last_us) {
            last_us = s.at_us;
            if (!first_us) { first_us = s.at_us; trend = 2; }
        }
        return first_us && last_us - first_us >= kRetryStableUs;
    }
    if (!measured(s, now, since) || s.at_us < last_us) {
        reset_confirmation();
        if (s.at_us <= now && s.at_us > last_us) last_us = s.at_us;
        return false;
    }
    // After consuming a step, only a confirmed closure can rearm a new
    // opening. Keep the original one-time measured improvement opportunity
    // for the first measured turn, but not for a probe or reverse.
    const bool closed = s.mm <= threshold;
    const bool open = s.mm >= threshold + kRetryChangeMm;
    const bool improved = stage == Stage::InitialChange && open &&
                          s.mm > anchor_mm && s.mm - anchor_mm >= kRetryChangeMm;
    const int8_t next = (stage == Stage::AwaitOpen ? open : improved) ? 1 :
                        (stage != Stage::AwaitOpen && closed) ? -1 : 0;
    if (!next || next != trend) reset_confirmation();
    if (s.at_us > last_us) {
        if (last_us && s.at_us - last_us > kRangeFreshUs) reset_confirmation();
        last_us = s.at_us;
        if (next && !first_us) { first_us = s.at_us; trend = next; }
    }
    // Elapsed wall time on a cached acquisition cannot finish confirmation.
    if (!first_us || next != trend || last_us - first_us < kRetryStableUs) return false;
    if (trend < 0) {
        stage = Stage::AwaitOpen;
        reset_confirmation();
        return false;
    }
    return true;
}

void FrontAvoidance::RetryEvidence::consume(const UltrasonicRange& sample, bool allow_initial_change) {
    stage = stage == Stage::Untried && allow_initial_change ? Stage::InitialChange : Stage::AwaitClose;
    anchor_mm = allow_initial_change ? sample.mm : 0;
    if (sample.at_us > last_us) last_us = sample.at_us;
    reset_confirmation();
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
        if (gyro_fresh && now - step_since_us_ < reverse_duration_us_) return Action::Backward;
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
    uint8_t eligible = 0;
    for (unsigned side = 1; side <= 2; ++side)
        if (retry_[side-1].eligible(observations[side], now, scan_since_us_, clearance, true))
            eligible |= uint8_t(1U << side);
    const bool rear_eligible = retry_[2].eligible(rear, now, scan_since_us_, reverse_clearance);
    if (eligible) {
        const auto choice = choose_turn(observations, eligible, now, scan_since_us_, clearance);
        if (choice.side) {
            // Prefer the available turn over a shorter reverse. If this
            // burst has insufficient time, stay stopped until it parks.
            if (!parked && kSearchUs - elapsed < kSearchStepUs) return Action::Neutral;
            if (parked) search_started_us_ = now;
            blocked_ranges_ = 0;
            retry_[choice.side-1].consume(observations[choice.side], !choice.probe);
            turn_ = choice.side == 1 ? Action::Left : Action::Right;
            step_since_us_ = now;
            phase_ = choice.probe ? Phase::SearchProbe : Phase::SearchStep;
            return turn_;
        }
    }
    if (rear_eligible && (parked || kSearchUs - elapsed >= kReverseMaxUs)) {
        if (!measured(rear, now) || (measured(rear, now, scan_since_us_) && rear.mm > reverse_clearance)) {
            uint32_t nearest = clearance;
            for (const auto& sample : observations)
                if (measured(sample, now) && sample.mm < nearest) nearest = sample.mm;
            reverse_duration_us_ = reverse_duration_us(nearest, clearance);
            retry_[2].consume(rear, false);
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
