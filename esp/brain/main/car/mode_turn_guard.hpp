#pragma once
#include <cstdint>
#include "simple/protocol.hpp"

namespace brain {
// A mode request must retain the generation observed at the start of the
// listening turn. It must never bind to a later Motion status.
class ModeTurnGuard {
public:
    struct Token { uint32_t generation{}; uint64_t turn{}, revision{}; bool valid{}; };
    void update(const simple::MotionState& state, uint64_t now) {
        if (seen_ && (!fresh(now) || state.generation != state_.generation || state.mode != state_.mode)) invalidate();
        state_ = state; at_ = now; seen_ = true;
    }
    void invalidate() { ++revision_; }
    Token begin(uint64_t now) {
        ++revision_; ++turn_;
        return {state_.generation, turn_, revision_, fresh(now)};
    }
    bool permits(const Token& token, uint64_t now) const {
        return token.valid && token.turn == turn_ && token.revision == revision_ &&
               fresh(now) && token.generation == state_.generation;
    }
private:
    bool fresh(uint64_t now) const { return seen_ && now >= at_ && now-at_ <= 500; }
    simple::MotionState state_{};
    uint64_t at_{}, turn_{}, revision_{};
    bool seen_{};
};
}
