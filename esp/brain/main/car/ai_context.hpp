#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include "simple/protocol.hpp"

namespace brain {
// Copied at cloud ingress, before McpServer queues a callback. No execution-time rebinding.
struct DriveContext {
    uint32_t generation{};
    uint64_t conversation{}, revision{};
    bool valid{};
};

// Caller serializes access. Header-only so host tests execute the firmware policy.
class AiContext {
public:
    static constexpr uint64_t kMotionTimeoutMs = 500;
    static constexpr uint64_t kVoiceIntentTtlMs = 15000;
    void UpdateMotion(const simple::MotionState& state, uint64_t now) {
        if (have_motion_ && (!MotionFresh(now) || state.generation != motion_.generation || state.mode != motion_.mode))
            Invalidate();
        motion_ = state;
        motion_at_ = now;
        have_motion_ = true;
        if (state.mode != simple::Mode::Ai) Invalidate();
    }
    bool MotionFresh(uint64_t now) const {
        return have_motion_ && now >= motion_at_ && now - motion_at_ <= kMotionTimeoutMs;
    }
    const simple::MotionState& motion() const { return motion_; }
    void ClearPending() { pending_.reset(); }
    void Invalidate() { ClearBinding(); ClearPending(); }
    DriveContext BeginExplicit(uint64_t now) {
        if (pending_ && (!pending_->presented || now < pending_->confirm_after ||
                         now - pending_->created >= kVoiceIntentTtlMs)) ClearPending();
        ClearBinding();
        ++conversation_;
        return {motion_.generation, conversation_, revision_,
                MotionFresh(now) && motion_.mode == simple::Mode::Ai};
    }
    bool Bind(const DriveContext& start, const std::string& actual_session, uint64_t now) {
        if (!Current(start, now) || actual_session.empty() || actual_session.size() > 128 ||
            actual_session == previous_session_) return false;
        session_ = actual_session;
        previous_session_ = actual_session;
        bound_ = start;
        return true;
    }
    DriveContext Capture(const std::string& actual_session, uint64_t now) const {
        if (actual_session.empty() || actual_session != session_ || !Current(bound_, now)) return {};
        return bound_;
    }
    bool CanMove(const DriveContext& context, uint64_t now) const {
        return !session_.empty() && Current(bound_, now) && Current(context, now);
    }
    bool ArmVoiceIntent(const DriveContext& context, const simple::AiMove& move, uint64_t now) {
        ClearPending();
        if (!CanMove(context, now) || move.generation != context.generation ||
            !simple::valid_action(move.action) || move.action == simple::Action::Neutral ||
            move.speed < 1 || move.speed > 100 || move.duration_ms < 100 || move.duration_ms > simple::kAiMaxDurationMs) return false;
        pending_ = PendingVoiceIntent{move, context.conversation, now};
        return true;
    }
    bool MarkVoiceIntentPresented(const DriveContext& context, uint64_t now, uint64_t dma_tail_ms) {
        if (!pending_ || pending_->presented || !CanMove(context, now) ||
            context.conversation != pending_->origin || context.generation != pending_->move.generation ||
            now < pending_->created || now - pending_->created >= kVoiceIntentTtlMs) return false;
        pending_->presented = true;
        pending_->confirm_after = now + dma_tail_ms;
        return true;
    }
    std::optional<simple::AiMove> ConsumeVoiceIntent(const DriveContext& context, uint64_t now) {
        const auto pending = pending_;
        ClearPending();
        if (!pending || !pending->presented || now < pending->confirm_after ||
            !CanMove(context, now) || context.generation != pending->move.generation ||
            context.conversation != pending->origin + 1 || now < pending->created ||
            now - pending->created >= kVoiceIntentTtlMs) return std::nullopt;
        return pending->move;
    }
    void AudioClosed() {
        // A fresh request clears session_ before closing the previous transport.
        if (!session_.empty()) Invalidate();
        else ClearPending();
    }
private:
    struct PendingVoiceIntent {
        simple::AiMove move{};
        uint64_t origin{}, created{};
        uint64_t confirm_after{};
        bool presented{};
    };
    void ClearBinding() { ++revision_; bound_ = {}; session_.clear(); }
    bool Current(const DriveContext& context, uint64_t now) const {
        return context.valid && context.revision == revision_ &&
            context.conversation == conversation_ && MotionFresh(now) &&
            motion_.mode == simple::Mode::Ai && context.generation == motion_.generation;
    }
    simple::MotionState motion_{};
    uint64_t motion_at_{}, revision_{}, conversation_{};
    bool have_motion_{};
    DriveContext bound_{};
    std::string session_, previous_session_;
    std::optional<PendingVoiceIntent> pending_;
};
} // namespace brain
