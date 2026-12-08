#pragma once

#include <cstddef>
#include <cstdint>

namespace motion {
class UltrasonicSchedule {
public:
    static constexpr uint32_t kSlotUs = 65000;
    static constexpr uint32_t kEchoTimeoutUs = 30000;

    size_t index() const { return index_; }
    void advance(bool prioritize_front) {
        if (!prioritize_front) {
            index_ = (index_ + 1) % 3;
        } else if (index_ == 0) {
            index_ = next_side_;
            next_side_ = next_side_ == 1 ? 2 : 1;
        } else {
            index_ = 0;
        }
    }

private:
    size_t index_{};
    size_t next_side_{1};
};
} // namespace motion
