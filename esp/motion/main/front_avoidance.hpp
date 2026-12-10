#pragma once

#include "simple/protocol.hpp"
#include <array>

namespace motion {
struct UltrasonicRange {
    uint32_t mm{};
    uint64_t at_us{};
};
using UltrasonicRanges = std::array<UltrasonicRange, 3>; // U19, U20, U21.

constexpr uint64_t kRangeFreshUs = 250000;
// Explicit user policy: unavailable, failed and stale sensors are ignored.
// The fallback is a control sentinel, not a measurement or proof of clearance.
inline UltrasonicRange guard_sample(uint32_t mm, int64_t started_us, bool valid,
                                    uint16_t clearance, uint64_t now) {
    if (valid && mm && started_us > 0 && uint64_t(started_us) <= now &&
        now - uint64_t(started_us) <= kRangeFreshUs)
        return {mm, uint64_t(started_us)};
    return {uint32_t(clearance) + 50, now};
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
        case Action::Left: return Left | Right;
        case Action::Right: return Left | Right;
        case Action::PivotLeft: return Front | Left;
        case Action::PivotRight: return Front | Right;
        default: return 0;
    }
}

struct SearchSensors {
    UltrasonicRange rear;
    uint64_t gyro_at_us{};
    uint64_t prior_quiet_us{};
};

class FrontAvoidance {
public:
    enum class Phase {
        Idle, Forward, Waiting, Turning, Recheck, LeaseExpired, AckLost,
        SearchStep, SearchSettle, SearchTimeout, SearchBlocked, Guarded, GuardBlocked
    };

    static constexpr uint32_t kResumeMarginMm = 50;
    static constexpr uint64_t kAckTimeoutUs = 50000;
    // Tolerate a bounded missed 50 ms Web heartbeat; expiry still latches STOP.
    static constexpr uint64_t kLeaseUs = 250000;
    static constexpr uint64_t kFreshUs = kRangeFreshUs;
    // On an action change, a nearly-expired reading is refreshed while stopped.
    static constexpr uint64_t kGuardReuseUs = 100000;
    static constexpr uint64_t kGuardAcquireUs = 300000;
    static constexpr uint64_t kSettleUs = 250000;
    static constexpr uint64_t kTurnUs = 180000;
    static constexpr unsigned kMaxTurns = 3;
    static constexpr uint64_t kSearchUs = 2000000;
    // Software requests zero at 75 ms, leaving one nominal 5 ms loop tick.
    static constexpr uint64_t kSearchStepUs = 75000;

    static const char* phase_name(Phase phase) {
        switch (phase) {
            case Phase::Forward: return "forward";
            case Phase::Waiting: return "waiting";
            case Phase::Turning: return "turning";
            case Phase::Recheck: return "recheck";
            case Phase::LeaseExpired: return "lease_expired";
            case Phase::AckLost: return "ack_lost";
            case Phase::SearchStep: return "search_step";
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
    static bool searching(Phase phase) { return phase == Phase::SearchStep || phase == Phase::SearchSettle; }
    void cancel() { *this = {}; }
    uint8_t blocked_ranges() const { return blocked_ranges_; }
    bool boost_allowed() const { return phase_ != Phase::SearchStep; }
    bool prioritizes_sides() const {
        return phase_ == Phase::SearchStep ||
            (phase_ == Phase::Guarded && (requested_ == simple::Action::Left || requested_ == simple::Action::Right));
    }

    bool renew(uint64_t received_us, uint8_t duty, simple::Action action = simple::Action::Forward) {
        if (needs_release()) return false;
        if (active() && received_us - last_input_us_ >= kLeaseUs) {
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
                          const SearchSensors& search = {}, uint16_t clearance = kDefaultClearanceMm) {
        using simple::Action;
        if (!active()) return Action::Neutral;
        if (now - last_input_us_ >= kLeaseUs) {
            phase_ = Phase::LeaseExpired;
            duty_ = 0;
            return Action::Neutral;
        }
        const bool ack_fresh = ack_at_us && ack_at_us <= now && now - ack_at_us < kAckTimeoutUs;
        if (!ack_fresh && (phase_ == Phase::Forward || phase_ == Phase::Turning || phase_ == Phase::Guarded || searching(phase_))) {
            phase_ = Phase::AckLost;
            duty_ = 0;
            return Action::Neutral;
        }
        if (phase_ == Phase::Guarded) return update_guard(now, ranges, search.rear, clearance);
        if (searching(phase_)) return update_search(now, ranges, zero_ack, ack_at_us, search, clearance);
        const auto& front = ranges[0];
        const bool front_valid = fresh(front, now);
        const bool front_clear = front_valid && front.mm > clearance;
        if (phase_ == Phase::Forward) {
            if (front_clear) return Action::Forward;
            hold(Phase::Waiting, now);
            return Action::Neutral;
        }
        if (phase_ == Phase::Turning) {
            const auto& side = ranges[turn_ == Action::PivotLeft ? 1 : 2];
            if (front_valid && front.mm > kMinTurnFrontMm &&
                clear_since(side, hold_since_us_, now, clearance) && now - turn_since_us_ < kTurnUs) return turn_;
            hold(Phase::Recheck, now);
            return Action::Neutral;
        }
        if (!ack_fresh || !zero_ack || now - hold_since_us_ < kSettleUs ||
            !front_valid || front.at_us < hold_since_us_)
            return Action::Neutral;
        if (front.mm >= clearance + kResumeMarginMm) {
            phase_ = Phase::Forward;
            turns_ = 0;
            return Action::Forward;
        }
        if (front_clear || front.mm <= kMinTurnFrontMm) return Action::Neutral;
        const auto& left = ranges[1];
        const auto& right = ranges[2];
        const bool left_clear = clear_since(left, hold_since_us_, now, clearance);
        const bool right_clear = clear_since(right, hold_since_us_, now, clearance);
        if (turns_ >= kMaxTurns) {
            // A search spin may begin only when both sides meet the same
            // selected clearance; a rear reading does not gate a spin.
            if (!search_started_us_ && left_clear && right_clear &&
                surveyed_since(ranges, hold_since_us_, now) &&
                room_to_rotate(ranges, search, now, clearance)) {
                search_started_us_ = now;
                begin_scan(ack_at_us);
            }
            return Action::Neutral;
        }
        if (!left_clear && !right_clear) return Action::Neutral;
        if (left_clear && right_clear && left.mm == right.mm) return Action::Neutral;
        turn_ = left_clear && (!right_clear || left.mm >= right.mm) ? Action::PivotLeft : Action::PivotRight;
        turn_since_us_ = now;
        phase_ = Phase::Turning;
        ++turns_;
        return turn_;
    }

    static bool fresh(const UltrasonicRange& range, uint64_t now) {
        return range.mm && range.at_us && range.at_us <= now && now - range.at_us <= kFreshUs;
    }

private:
    static constexpr uint64_t kGyroFreshUs = 150000;
    simple::Action update_guard(uint64_t now, const UltrasonicRanges& ranges,
                                const UltrasonicRange& rear, uint16_t clearance) {
        uint8_t unavailable = 0, not_new = 0;
        const auto inspect = [&](const UltrasonicRange& sample, uint8_t bit) {
            if (!(checked_ranges_ & bit)) return;
            if (sample.at_us > now) { blocked_ranges_ |= bit; return; }
            if (sample.at_us && now - sample.at_us <= kFreshUs) {
                if (!sample.mm || sample.mm <= clearance) { blocked_ranges_ |= bit; return; }
                if (!guard_started_ && now - sample.at_us > kGuardReuseUs) guard_acquiring_ = true;
            } else {
                unavailable |= bit;
                if (!guard_started_) guard_acquiring_ = true;
            }
            if (sample.at_us < guard_since_us_) not_new |= bit;
        };
        for (size_t i = 0; i < ranges.size(); ++i) inspect(ranges[i], uint8_t(1U << i));
        inspect(rear, Rear);
        if (blocked_ranges_ || (guard_started_ && unavailable)) {
            blocked_ranges_ |= unavailable;
            phase_ = Phase::GuardBlocked;
            return simple::Action::Neutral;
        }
        if (guard_acquiring_ && (unavailable || not_new)) {
            if (now - guard_since_us_ >= kGuardAcquireUs) {
                blocked_ranges_ |= unavailable | not_new;
                phase_ = Phase::GuardBlocked;
            }
            return simple::Action::Neutral;
        }
        guard_acquiring_ = false;
        guard_started_ = true;
        return requested_;
    }
    static bool timestamp_fresh(uint64_t at, uint64_t now, uint64_t max_age) {
        return at && at <= now && now - at <= max_age;
    }
    static bool room_to_rotate(const UltrasonicRanges& ranges, const SearchSensors& search, uint64_t now,
                               uint16_t clearance) {
        return fresh(ranges[1], now) && ranges[1].mm > clearance &&
            fresh(ranges[2], now) && ranges[2].mm > clearance &&
            timestamp_fresh(search.gyro_at_us, now, kGyroFreshUs);
    }
    static bool surveyed_since(const UltrasonicRanges& ranges, uint64_t since, uint64_t now) {
        for (const auto& range : ranges)
            if (!fresh(range, now) || range.at_us < since) return false;
        return true;
    }
    void begin_scan(uint64_t zero_at) {
        phase_ = Phase::SearchSettle;
        scan_since_us_ = 0;
        zero_since_us_ = zero_at;
    }
    simple::Action update_search(uint64_t now, const UltrasonicRanges& ranges, bool zero_ack, uint64_t ack_at_us,
                                 const SearchSensors& search, uint16_t clearance) {
        using simple::Action;
        const auto elapsed = now - search_started_us_;
        if (elapsed >= kSearchUs) {
            phase_ = Phase::SearchTimeout;
            return Action::Neutral;
        }
        const auto& front = ranges[0];
        if (phase_ == Phase::SearchStep) {
            if (!room_to_rotate(ranges, search, now, clearance)) {
                phase_ = Phase::SearchBlocked;
                return Action::Neutral;
            }
            if (now - turn_since_us_ < kSearchStepUs &&
                !(front.at_us >= turn_since_us_ && front.mm >= clearance + kResumeMarginMm)) return Action::Right;
            begin_scan(0);
            return Action::Neutral;
        }
        if (!zero_ack) {
            begin_scan(0);
            return Action::Neutral;
        }
        if (!zero_since_us_) zero_since_us_ = ack_at_us;
        if (search.prior_quiet_us < zero_since_us_ || search.prior_quiet_us >= search.gyro_at_us ||
            !timestamp_fresh(search.gyro_at_us, now, kGyroFreshUs) ||
            now - zero_since_us_ < kSettleUs) {
            scan_since_us_ = 0;
            return Action::Neutral;
        }
        if (!scan_since_us_) scan_since_us_ = now;
        if (!surveyed_since(ranges, scan_since_us_, now) || !room_to_rotate(ranges, search, now, clearance))
            return Action::Neutral;
        if (front.mm >= clearance + kResumeMarginMm) {
            phase_ = Phase::Forward;
            turns_ = 0;
            return Action::Forward;
        }
        // Search starts only after the preceding three pivot attempts.
        if (front.mm > clearance || kSearchUs - elapsed < kSearchStepUs) return Action::Neutral;
        phase_ = Phase::SearchStep;
        turn_since_us_ = now;
        return Action::Right;
    }

    // A very close obstacle can clip the nose while pivoting. Trial margin.
    static constexpr uint32_t kMinTurnFrontMm = 200;

    static bool clear_since(const UltrasonicRange& range, uint64_t since, uint64_t now, uint16_t clearance) {
        return fresh(range, now) && range.at_us >= since && range.mm > clearance;
    }
    void hold(Phase phase, uint64_t now) {
        phase_ = phase;
        hold_since_us_ = now;
    }

    Phase phase_{Phase::Idle};
    simple::Action turn_{simple::Action::Neutral};
    uint64_t last_input_us_{}, hold_since_us_{}, turn_since_us_{};
    uint64_t search_started_us_{}, scan_since_us_{}, zero_since_us_{}, guard_since_us_{};
    bool guard_started_{}, guard_acquiring_{};
    simple::Action requested_{simple::Action::Neutral};
    uint8_t duty_{}, checked_ranges_{}, blocked_ranges_{};
    unsigned turns_{};
};
} // namespace motion
