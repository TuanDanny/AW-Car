#pragma once

#include "simple/protocol.hpp"
#include <array>

namespace motion {
struct UltrasonicRange {
    uint32_t mm{};
    uint64_t at_us{};
};
using UltrasonicRanges = std::array<UltrasonicRange, 3>; // U19, U20, U21.

class FrontAvoidance {
public:
    enum class Phase { Idle, Forward, Waiting, Turning, Recheck };

    static constexpr uint32_t kClearanceMm = 500;
    static constexpr uint64_t kLeaseUs = 150000;
    static constexpr uint64_t kFreshUs = 250000;
    static constexpr uint64_t kSettleUs = 250000;
    static constexpr uint64_t kTurnUs = 180000;
    static constexpr unsigned kMaxTurns = 3;
    // Trial target duty. Physical speed and coast must be measured on the car.
    static constexpr uint8_t kMaxTargetDuty = 45;

    static const char* phase_name(Phase phase) {
        switch (phase) {
            case Phase::Forward: return "forward";
            case Phase::Waiting: return "waiting";
            case Phase::Turning: return "turning";
            case Phase::Recheck: return "recheck";
            case Phase::Idle: return "idle";
        }
        return "idle";
    }

    Phase phase() const { return phase_; }
    bool active() const { return phase_ != Phase::Idle; }
    void cancel() { *this = {}; }

    bool renew(uint64_t received_us, uint8_t duty) {
        if (lease_expired_) return false;
        if (active() && received_us - last_input_us_ >= kLeaseUs) {
            cancel();
            lease_expired_ = true;
            return false;
        }
        if (!active()) phase_ = Phase::Forward;
        last_input_us_ = received_us;
        duty_ = duty > kMaxTargetDuty ? kMaxTargetDuty : duty;
        return true;
    }

    uint8_t duty() const { return duty_; }

    simple::Action update(uint64_t now, const UltrasonicRanges& ranges, bool zero_ack) {
        using simple::Action;
        if (!active()) return Action::Neutral;
        if (now - last_input_us_ >= kLeaseUs) {
            cancel();
            lease_expired_ = true;
            return Action::Neutral;
        }
        const auto& front = ranges[0];
        const bool front_valid = fresh(front, now);
        const bool front_clear = front_valid && front.mm > kClearanceMm;
        if (phase_ == Phase::Forward) {
            if (front_clear) return Action::Forward;
            hold(Phase::Waiting, now);
            return Action::Neutral;
        }
        if (phase_ == Phase::Turning) {
            const auto& side = ranges[turn_ == Action::PivotLeft ? 1 : 2];
            if (front_valid && front.mm > kMinTurnFrontMm &&
                clear_since(side, hold_since_us_, now) && now - turn_since_us_ < kTurnUs) return turn_;
            hold(Phase::Recheck, now);
            return Action::Neutral;
        }
        if (!zero_ack || now - hold_since_us_ < kSettleUs || !front_valid || front.at_us < hold_since_us_)
            return Action::Neutral;
        if (front_clear) {
            phase_ = Phase::Forward;
            turns_ = 0;
            return Action::Forward;
        }
        if (front.mm <= kMinTurnFrontMm || turns_ >= kMaxTurns) return Action::Neutral;
        const auto& left = ranges[1];
        const auto& right = ranges[2];
        const bool left_clear = clear_since(left, hold_since_us_, now);
        const bool right_clear = clear_since(right, hold_since_us_, now);
        if (!left_clear && !right_clear) return Action::Neutral;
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
    // A very close obstacle can clip the nose while pivoting. Trial margin.
    static constexpr uint32_t kMinTurnFrontMm = 200;

    static bool clear_since(const UltrasonicRange& range, uint64_t since, uint64_t now) {
        return fresh(range, now) && range.at_us >= since && range.mm > kClearanceMm;
    }
    void hold(Phase phase, uint64_t now) {
        phase_ = phase;
        hold_since_us_ = now;
    }

    Phase phase_{Phase::Idle};
    simple::Action turn_{simple::Action::Neutral};
    uint64_t last_input_us_{}, hold_since_us_{}, turn_since_us_{};
    bool lease_expired_{};
    uint8_t duty_{};
    unsigned turns_{};
};
} // namespace motion
