#include "car/listen_button.hpp"
#include "simple/protocol.hpp"
#include <array>
#include <cassert>
#include <cstdio>

// Host integration fixture: exercise the real UART codec and V2 gate without
// ESP hardware. State changes model completion of the application-task event.
struct Fixture {
    simple::UartParser parser;
    brain::ListenGate gate;
    DeviceState state = kDeviceStateIdle;
    unsigned toggles = 0, stops = 0;

    void send(const simple::Frame& input, uint64_t now, bool corrupt = false) {
        std::array<uint8_t, simple::kMaxFrame> bytes{};
        const auto size = simple::encode_uart(input, bytes.data(), bytes.size());
        assert(size);
        if (corrupt) bytes[size - 1] ^= 1;
        for (size_t i = 0; i < size; ++i) {
            simple::Frame frame;
            if (!parser.push(bytes[i], frame)) continue;
            if (frame.type == simple::Type::MotionState) {
                simple::MotionState status;
                if (simple::parse_motion_state(frame, status)) gate.observe_motion(frame.seq, now);
            } else if (frame.type == simple::Type::Listen && frame.size == 1 && frame.payload[0] <= 1) {
                const bool enabled = frame.payload[0];
                if (!gate.accept(enabled, frame.seq, now)) continue;
                if (!enabled) { ++stops; state = kDeviceStateIdle; continue; }
                ++toggles;
                const auto action = brain::listen_button_action(state);
                if (action == brain::ListenButtonAction::Start) state = kDeviceStateListening;
                if (action == brain::ListenButtonAction::Stop) state = kDeviceStateIdle;
            }
        }
    }
};

int main() {
    Fixture f;
    const auto listen = [](uint16_t seq, bool on) {
        simple::Frame frame{simple::Type::Listen, seq, 1, {}};
        frame.payload[0] = on;
        return frame;
    };
    simple::MotionState motion;
    f.send(simple::make_motion_state(65000, motion), 100);
    f.send(listen(65001, true), 110);
    assert(f.state == kDeviceStateListening && f.toggles == 1);
    f.send(listen(65001, true), 500); // Replayed same packet after debounce.
    f.send(listen(65000, true), 501); // Older packet.
    f.send(listen(65002, true), 502, true); // Corrupted CRC.
    assert(f.state == kDeviceStateListening && f.toggles == 1);
    f.send(simple::make_motion_state(65003, motion), 510);
    f.send(listen(65004, true), 520);
    assert(f.state == kDeviceStateIdle && f.toggles == 2);
    f.send(listen(65005, true), 530); // Distinct sequence, too soon.
    assert(f.state == kDeviceStateIdle && f.toggles == 2);
    f.send(simple::make_motion_state(65006, motion), 900);
    f.send(listen(65007, true), 901);
    assert(f.state == kDeviceStateListening && f.toggles == 3);
    f.send(listen(65007, false), 902); // Explicit stop always takes effect.
    assert(f.state == kDeviceStateIdle && f.stops == 1);
    f.send(listen(65008, true), 2101); // No fresh MotionState.
    assert(f.toggles == 3);
    f.send(simple::make_motion_state(1, motion), 2102); // Restart/reconnect.
    f.send(listen(2, true), 2103);
    assert(f.state == kDeviceStateListening && f.toggles == 4);
    f.send(listen(2, true), 2600);
    assert(f.toggles == 4);
    std::puts("PASS UART codec: toggle, duplicate, old, CRC, stop and reconnect");
}
