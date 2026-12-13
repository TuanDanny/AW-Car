#pragma once
#include <cstdint>

namespace motion {
// Latest intent can be coalesced, but actual receive continuity cannot.
struct HoldBatch {
    uint64_t first_us{}, last_us{}, max_gap_us{};
    uint32_t count{};
    bool invalid{};

    void append(uint64_t at) {
        if (!at || (count && at < last_us)) { invalid = true; return; }
        if (!count) first_us = at;
        else if (at - last_us > max_gap_us) max_gap_us = at - last_us;
        last_us = at;
        if (count != UINT32_MAX) ++count;
    }
};
} // namespace motion
