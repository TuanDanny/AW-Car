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
    if (phase_ == Phase::Guarded || phase_ == Phase::GuardBlocked)
        return update_guard(now, ranges, search.rear, clearance);
    if (searching(phase_)) return update_search(now, zero_ack, ack_at_us, search, clearance);
    const auto& front = ranges[0];
    if (fresh(front, now) && front.quality == RangeQuality::Measured &&
        front.mm >= clearance + kResumeMarginMm) {
        if (!clear_since_us_) clear_since_us_ = now;
        if (now - clear_since_us_ >= kEncounterClearUs) clear_attempts();
    } else clear_since_us_ = 0;
    if (!fresh(front, now) || front.quality != RangeQuality::Measured || front.mm > clearance)
        return Action::Forward;
    search_started_us_ = now;
    begin_scan();
    return Action::Neutral;
}

simple::Action FrontAvoidance::update_guard(uint64_t now, const UltrasonicRanges& ranges,
                            const UltrasonicRange& rear, uint16_t clearance) {
    blocked_ranges_ = 0;
    const auto inspect = [&](const UltrasonicRange& sample, uint8_t bit) {
        if (!(checked_ranges_ & bit)) return;
        if (sample.quality == RangeQuality::Measured && fresh(sample, now) && sample.mm <= clearance)
            blocked_ranges_ |= bit;
    };
    for (size_t i = 0; i < ranges.size(); ++i) inspect(ranges[i], uint8_t(1U << i));
    inspect(rear, Rear);
    if (blocked_ranges_) {
        phase_ = Phase::GuardBlocked;
        return simple::Action::Neutral;
    }
    phase_ = Phase::Guarded;
    return requested_;
}

} // namespace motion
