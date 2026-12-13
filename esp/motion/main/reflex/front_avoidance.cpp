#include "front_avoidance.hpp"

namespace motion {
using namespace reflex_timing;

simple::Action FrontAvoidance::update(uint64_t now, const UltrasonicRanges& ranges, bool zero_ack, uint64_t ack_at_us,
                      const SearchSensors& search, uint16_t clearance, uint64_t lease_now) {
    using simple::Action;
    if (!active()) return Action::Neutral;
    // Evaluate the lease against the mailbox snapshot boundary, not a later
    // sensor-read timestamp at which a newer heartbeat might already be queued.
    if (!lease_now) lease_now = now;
    if (last_input_us_ > lease_now || lease_now > now) {
        expire(LeaseFailure::InvalidTimestamp);
        return Action::Neutral;
    }
    if (lease_now - last_input_us_ >= kLeaseUs) {
        expire(LeaseFailure::ReceiveAge);
        return Action::Neutral;
    }
    const bool ack_fresh = ack_at_us && ack_at_us <= now && now - ack_at_us < kAckTimeoutUs;
    if (!ack_fresh) {
        phase_ = Phase::AckLost;
        duty_ = 0;
        return Action::Neutral;
    }
    // If the deadline was crossed during sensor reads, inhibit output for
    // this iteration. The next coherent snapshot decides whether to latch
    // expiration or accept a heartbeat already queued after the cutoff.
    if (now - last_input_us_ >= kLeaseUs) return Action::Neutral;
    if (phase_ == Phase::Guarded) return update_guard(now, ranges, search.rear, clearance);
    if (searching(phase_)) return update_search(now, zero_ack, ack_at_us, search, clearance);
    const auto& front = ranges[0];
    if (fresh(front, now) && front.mm > clearance) return Action::Forward;
    search_started_us_ = now;
    tried_sides_ = 0;
    reversed_ = false;
    begin_scan();
    return Action::Neutral;
}

simple::Action FrontAvoidance::update_guard(uint64_t now, const UltrasonicRanges& ranges,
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

} // namespace motion
