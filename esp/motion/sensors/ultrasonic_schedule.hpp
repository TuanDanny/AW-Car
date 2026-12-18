#pragma once

#include <cstddef>
#include <cstdint>

namespace motion {
enum class EchoDistance { TooClose, InRange, TooFar };
inline constexpr EchoDistance ultrasonic_distance_class(uint64_t mm) {
    return mm < 20 ? EchoDistance::TooClose : mm > 4000 ? EchoDistance::TooFar : EchoDistance::InRange;
}
// Some HC-SR04 modules keep ECHO high beyond the receive window when no
// target is in range. Only a completed invalid pulse remains an error.
inline constexpr const char* ultrasonic_timeout_status(bool invalid_pulse) {
    return invalid_pulse ? "out_of_range" : "no_echo";
}
class UltrasonicSchedule {
public:
    enum class Priority : uint8_t { Normal, Front, Sides };
    // Alternating channels keeps consecutive triggers of a module at least
    // 66 ms apart. Crosstalk still needs measurement on the assembled car.
    static constexpr uint32_t kSlotUs = 33000;
    static constexpr uint32_t kEchoTimeoutUs = 30000;

    size_t index() const { return index_; }
    void advance(Priority priority) {
        // Remember the last side actually triggered, including across mode
        // changes, so the other (older) side is serviced first.
        if (index_ == 1 || index_ == 2) next_side_ = index_ == 1 ? 2 : 1;
        if (priority == Priority::Normal) {
            index_ = (index_ + 1) % 3;
        } else if (priority == Priority::Sides) {
            index_ = next_side_;
        } else if (index_ == 0) {
            index_ = next_side_;
        } else {
            index_ = 0;
        }
    }

private:
    size_t index_{};
    size_t next_side_{1};
};
} // namespace motion
