#pragma once

#include "ranges.hpp"
#include "hold_batch.hpp"

namespace motion {
struct SearchSensors {
    UltrasonicRange rear;
    uint64_t gyro_at_us{};
    uint64_t prior_quiet_us{};
    UltrasonicRanges observations{};
    UltrasonicRange rear_observation{};
};

class FrontAvoidance {
public:
    enum class Phase {
        Idle, Forward, Waiting, Turning, Recheck, LeaseExpired, AckLost,
        SearchStep, SearchSettle, SearchTimeout, SearchBlocked, Guarded, GuardBlocked,
        SearchProbe, SearchReverse
    };
    enum class LeaseFailure { None, ReceiveGap, ReceiveAge, InvalidTimestamp };
    LeaseFailure lease_failure() const { return lease_failure_; }
    uint64_t last_input_us() const { return last_input_us_; }

    static constexpr uint32_t kResumeMarginMm = reflex_timing::kResumeMarginMm;
    static constexpr uint64_t kFreshUs = reflex_timing::kRangeFreshUs;

    static const char* phase_name(Phase phase) {
        switch (phase) {
            case Phase::Forward: return "forward";
            case Phase::Waiting: return "waiting";
            case Phase::Turning: return "turning";
            case Phase::Recheck: return "recheck";
            case Phase::LeaseExpired: return "lease_expired";
            case Phase::AckLost: return "ack_lost";
            case Phase::SearchStep: return "search_step";
            case Phase::SearchProbe: return "search_probe";
            case Phase::SearchReverse: return "search_reverse";
            case Phase::SearchSettle: return "search_settle";
            case Phase::SearchTimeout: return "search_timeout";
            case Phase::SearchBlocked: return "search_blocked";
            case Phase::Guarded: return "guarded";
            case Phase::GuardBlocked: return "guard_blocked";
            case Phase::Idle: return "idle";
        }
        return "idle";
    }

    Phase phase() const { return phase_; }
    bool active() const { return phase_ != Phase::Idle && !needs_release(); }
    bool needs_release() const {
        return phase_ == Phase::LeaseExpired || phase_ == Phase::AckLost;
    }
    static bool searching(Phase phase) {
        return phase == Phase::SearchSettle || phase == Phase::SearchTimeout ||
               phase == Phase::SearchBlocked || recovery_step(phase);
    }
    void cancel() { *this = {}; }
    uint8_t blocked_ranges() const { return blocked_ranges_; }
    // All moving recovery steps start from a settled stop. Reuse the configured
    // throttle-relative envelope; Control still owns wake/reversal and reset.
    bool boost_allowed() const { return true; }
    bool prioritizes_sides() const {
        return (phase_ == Phase::Guarded || phase_ == Phase::GuardBlocked) &&
               (requested_ == simple::Action::Left || requested_ == simple::Action::Right);
    }

    bool renew(uint64_t received_us, uint8_t duty, simple::Action action = simple::Action::Forward) {
        HoldBatch batch;
        batch.append(received_us);
        return renew(batch, duty, action);
    }
    bool renew(const HoldBatch& batch, uint8_t duty, simple::Action action = simple::Action::Forward) {
        if (needs_release()) return false;
        if (batch.invalid || !batch.count || !batch.first_us || batch.last_us < batch.first_us ||
            (active() && batch.first_us < last_input_us_))
            return expire(LeaseFailure::InvalidTimestamp);
        if (batch.max_gap_us >= reflex_timing::kLeaseUs ||
            (active() && batch.first_us - last_input_us_ >= reflex_timing::kLeaseUs))
            return expire(LeaseFailure::ReceiveGap);
        if (!active() || requested_ != action) {
            cancel();
            phase_ = action == simple::Action::Forward ? Phase::Forward : Phase::Guarded;
            requested_ = action;
            checked_ranges_ = required_ranges(action);
        }
        last_input_us_ = batch.last_us;
        duty_ = duty > 100 ? 100 : duty;
        return true;
    }

    uint8_t duty() const { return duty_; }

    simple::Action update(uint64_t now, const UltrasonicRanges& ranges, bool zero_ack, uint64_t ack_at_us,
                          const SearchSensors& search = {}, uint16_t clearance = kDefaultClearanceMm,
                          uint64_t lease_now = 0);

    static bool fresh(const UltrasonicRange& range, uint64_t now) {
        return range.mm && range.at_us && range.at_us <= now && now - range.at_us <= kFreshUs;
    }

private:
    bool expire(LeaseFailure why) {
        lease_failure_ = why;
        phase_ = Phase::LeaseExpired;
        duty_ = 0;
        return false;
    }
    static bool recovery_step(Phase phase) {
        return phase == Phase::SearchStep || phase == Phase::SearchProbe || phase == Phase::SearchReverse;
    }
    simple::Action update_guard(uint64_t now, const UltrasonicRanges& ranges,
                                const UltrasonicRange& rear, uint16_t clearance);
    static bool timestamp_fresh(uint64_t at, uint64_t now, uint64_t max_age) {
        return at && at <= now && now - at <= max_age;
    }
    void begin_scan() {
        phase_ = Phase::SearchSettle;
        scan_since_us_ = 0;
        zero_since_us_ = 0;
        reset_retry_confirmation();
    }
    simple::Action update_search(uint64_t now, bool zero_ack, uint64_t ack_at_us,
                                 const SearchSensors& search, uint16_t clearance);
    struct RetryEvidence {
        enum class Stage : uint8_t { Untried, InitialChange, AwaitClose, AwaitOpen };
        Stage stage{Stage::Untried};
        uint32_t anchor_mm{};
        uint64_t last_us{};
        uint64_t first_us{};
        int8_t trend{};
        void reset_confirmation() { first_us = 0; trend = 0; }
        bool eligible(const UltrasonicRange& sample, uint64_t now, uint64_t since,
                      uint32_t threshold, bool allow_no_echo = false);
        void consume(const UltrasonicRange& sample, bool allow_initial_change);
    };
    void reset_retry_confirmation() {
        for (auto& e : retry_) e.reset_confirmation();
    }
    void clear_attempts() {
        retry_ = {};
    }

    Phase phase_{Phase::Idle};
    LeaseFailure lease_failure_{LeaseFailure::None};
    simple::Action turn_{simple::Action::Neutral};
    uint64_t last_input_us_{}, step_since_us_{}, reverse_duration_us_{};
    uint64_t search_started_us_{}, scan_since_us_{}, zero_since_us_{};
    simple::Action requested_{simple::Action::Neutral};
    uint8_t duty_{}, checked_ranges_{}, blocked_ranges_{};
    std::array<RetryEvidence, 3> retry_{}; // Left, Right, Rear.
    uint64_t clear_since_us_{};
};
} // namespace motion
