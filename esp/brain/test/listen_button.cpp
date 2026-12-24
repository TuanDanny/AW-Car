#include "car/listen_button.hpp"
#include "car/throttle.hpp"
#include <cassert>
#include <cstdio>
#include <initializer_list>

int main() {
    using brain::ListenButtonAction;
    using brain::ListenUartAction;
    using brain::listen_button_action;
    using brain::listen_uart_action;
    assert(listen_uart_action(true, true) == ListenUartAction::Toggle);
    assert(listen_uart_action(false, true) == ListenUartAction::Stop);
    assert(listen_uart_action(true, false) == ListenUartAction::Start);
    assert(listen_uart_action(false, false) == ListenUartAction::Stop);
    assert(listen_button_action(kDeviceStateIdle) == ListenButtonAction::Start);
    assert(listen_button_action(kDeviceStateListening) == ListenButtonAction::Stop);
    assert(listen_button_action(kDeviceStateSpeaking) == ListenButtonAction::Start);
    assert(listen_button_action(kDeviceStateNotifying) == ListenButtonAction::Start);
    for (auto state : {kDeviceStateUnknown, kDeviceStateStarting, kDeviceStateWifiConfiguring,
                       kDeviceStateConnecting, kDeviceStateUpgrading, kDeviceStateActivating,
                       kDeviceStateAudioTesting, kDeviceStateFatalError})
        assert(listen_button_action(state) == ListenButtonAction::Ignore);
    assert(brain::kDefaultThrottlePercent == 15);
    assert(brain::ThrottleToDutyPercent(15) == 69);
    assert(brain::ThrottleToDutyPercent(0) == 0);
    assert(brain::ThrottleToDutyPercent(100) == 100);

    brain::ListenGate gate;
    assert(!gate.accept(true, 65534, 10)); // No MotionState yet.
    assert(gate.accept(false, 0, 10)); // Explicit stop remains available.
    gate.observe_motion(65534, 100);
    assert(gate.accept(true, 65535, 110));
    assert(!gate.accept(true, 65535, 111)); // Duplicate frame.
    assert(!gate.accept(true, 0, 200)); // New seq, inside 300 ms guard.
    gate.observe_motion(1, 250); // The sequence wraps normally.
    assert(!gate.accept(true, 65535, 450)); // Old frame after wrap.
    assert(gate.accept(true, 2, 450)); // A separate press ends listening.
    gate.observe_motion(3, 600);
    assert(!gate.accept(true, 2, 900)); // Old frame remains old over time.
    assert(!gate.accept(true, 4, 1601)); // Stale MotionState cannot toggle.
    assert(gate.accept(false, 4, 1601)); // Stop is not blocked by freshness.
    gate.observe_motion(5, 1602); // New MotionState re-establishes sync.
    assert(gate.accept(true, 6, 1603));
    gate.observe_motion(7, 1800);
    gate.observe_motion(1, 2000); // Motion restarts: older seq before timeout.
    assert(!gate.accept(true, 2, 2001));
    gate.observe_motion(4, 2801); // Re-sync after the 1-second gap.
    assert(gate.accept(true, 5, 2802));
    // A retransmission assigned a new sequence after the guard is
    // indistinguishable from a deliberate press without a wire request ID.
    brain::ListenGate indistinguishable;
    indistinguishable.observe_motion(100, 1000);
    assert(indistinguishable.accept(true, 101, 1001));
    indistinguishable.observe_motion(102, 1400);
    assert(indistinguishable.accept(true, 103, 1401));
    std::puts("PASS listen sequence/repeat guards, restart, stop and throttle");
}
