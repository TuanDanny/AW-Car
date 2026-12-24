#pragma once

#include "device_state.h"
#include <cstdint>

namespace brain {
enum class ListenButtonAction { Ignore, Start, Stop };
enum class ListenUartAction { Start, Stop, Toggle };

constexpr ListenUartAction listen_uart_action(bool enabled, bool voice_v2) {
    if (!enabled) return ListenUartAction::Stop;
    return voice_v2 ? ListenUartAction::Toggle : ListenUartAction::Start;
}

// Used on the application task for both BOOT and the V2 Web Nghe command.
constexpr ListenButtonAction listen_button_action(DeviceState state) {
    if (state == kDeviceStateListening) return ListenButtonAction::Stop;
    if (state == kDeviceStateIdle || state == kDeviceStateSpeaking || state == kDeviceStateNotifying)
        return ListenButtonAction::Start;
    return ListenButtonAction::Ignore;
}

// Motion assigns a single 16-bit sequence to its UART frames. A recent,
// advancing MotionState anchors the window; old/repeated Listen(1) frames
// cannot toggle it again. Stop is always allowed, even during a link fault.
class ListenGate {
public:
    static constexpr uint64_t kSyncTimeoutMs = 1000;
    static constexpr uint64_t kPressGuardMs = 300;

    void observe_motion(uint16_t seq, uint64_t now) {
        if (!synced_ || now < motion_ms_ || now - motion_ms_ > kSyncTimeoutMs) {
            last_seq_ = seq;
            motion_ms_ = now;
            synced_ = true;
        } else if (newer(seq, last_seq_)) {
            last_seq_ = seq;
            motion_ms_ = now;
        }
    }

    bool accept(bool enabled, uint16_t seq, uint64_t now) {
        if (!enabled) {
            if (synced_ && newer(seq, last_seq_)) last_seq_ = seq;
            return true;
        }
        if (!synced_ || now < motion_ms_ || now - motion_ms_ > kSyncTimeoutMs ||
            !newer(seq, last_seq_)) return false;
        last_seq_ = seq;
        if (have_press_ && now >= press_ms_ && now - press_ms_ < kPressGuardMs) return false;
        press_ms_ = now;
        have_press_ = true;
        return true;
    }

private:
    static constexpr bool newer(uint16_t seq, uint16_t previous) {
        const uint16_t distance = uint16_t(seq - previous);
        return distance != 0 && distance < 0x8000;
    }
    uint16_t last_seq_{};
    uint64_t motion_ms_{}, press_ms_{};
    bool synced_{}, have_press_{};
};
} // namespace brain
