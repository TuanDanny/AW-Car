#pragma once

#include "ranges.hpp"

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
        return phase_ == Phase::LeaseExpired || phase_ == Phase::AckLost ||
               phase_ == Phase::SearchTimeout || phase_ == Phase::SearchBlocked || phase_ == Phase::GuardBlocked;
    }
    static bool searching(Phase phase) {
        return phase == Phase::SearchSettle || recovery_step(phase);
    }
    void cancel() { *this = {}; }
    uint8_t blocked_ranges() const { return blocked_ranges_; }
    // Reverse starts from a settled stop and needs breakaway effort. Keep the
    // existing user-duty envelope, but do not boost the short turning probes.
    bool boost_allowed() const { return phase_ == Phase::SearchReverse || !recovery_step(phase_); }
    bool prioritizes_sides() const {
        return phase_ == Phase::Guarded && (requested_ == simple::Action::Left || requested_ == simple::Action::Right);
    }

    bool renew(uint64_t received_us, uint8_t duty, simple::Action action = simple::Action::Forward) {
        if (needs_release()) return false;
        if (active() && received_us - last_input_us_ >= reflex_timing::kLeaseUs) {
            phase_ = Phase::LeaseExpired;
            duty_ = 0;
            return false;
        }
        if (!active() || requested_ != action) {
            cancel();
            phase_ = action == simple::Action::Forward ? Phase::Forward : Phase::Guarded;
            requested_ = action;
            checked_ranges_ = required_ranges(action);
            guard_since_us_ = received_us;
        }
        last_input_us_ = received_us;
        duty_ = duty > 100 ? 100 : duty;
        return true;
    }

    uint8_t duty() const { return duty_; }

    simple::Action update(uint64_t now, const UltrasonicRanges& ranges, bool zero_ack, uint64_t ack_at_us,
                          const SearchSensors& search = {}, uint16_t clearance = kDefaultClearanceMm);

    static bool fresh(const UltrasonicRange& range, uint64_t now) {
        return range.mm && range.at_us && range.at_us <= now && now - range.at_us <= kFreshUs;
    }

private:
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
    }
    simple::Action update_search(uint64_t now, bool zero_ack, uint64_t ack_at_us,
                                 const SearchSensors& search, uint16_t clearance);

    Phase phase_{Phase::Idle};
    simple::Action turn_{simple::Action::Neutral};
    uint64_t last_input_us_{}, step_since_us_{};
    uint64_t search_started_us_{}, scan_since_us_{}, zero_since_us_{}, guard_since_us_{};
    bool guard_started_{}, guard_acquiring_{};
    simple::Action requested_{simple::Action::Neutral};
    uint8_t duty_{}, checked_ranges_{}, blocked_ranges_{};
    uint8_t tried_sides_{};
    bool reversed_{};
};
} // namespace motion
