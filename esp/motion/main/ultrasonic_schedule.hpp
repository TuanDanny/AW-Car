#pragma once

#include <cstddef>
#include <cstdint>

namespace motion {
class UltrasonicSchedule {
public:
    enum class Priority : uint8_t { Normal, Front, Sides };
    static constexpr uint32_t kSlotUs = 65000;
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
