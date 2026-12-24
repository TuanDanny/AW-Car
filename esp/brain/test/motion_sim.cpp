#include <array>
#include <cassert>
#include <iostream>
#include <string>

#include "car/ai_context.hpp"
#include "car/throttle.hpp"
#include "simple/control.hpp"

using namespace simple;

Frame wire(const Frame& frame) {
    std::array<uint8_t, kMaxFrame> bytes{};
    const auto size = encode_uart(frame, bytes.data(), bytes.size());
    assert(size > 0);
    UartParser parser;
    Frame result{};
    for (size_t i = 0; i < size; ++i)
        assert(parser.push(bytes[i], result) == (i + 1 == size));
    assert(result.type == frame.type && result.seq == frame.seq);
    return result;
}

int check_api_commands() {
    std::string command, speedMode, scenario, expected;
    int requestedThrottle, requestedDuration;
    int cases = 0;
    while (std::cin >> command >> speedMode >> scenario >> expected >> requestedThrottle >> requestedDuration) {
        Control motion(42);
        brain::AiContext brainContext;
        constexpr uint64_t start = 100;
        if (scenario != "manual") motion.set_mode(Mode::Ai);
        motion.brain({kCloudReady | kWifiReady}, start);
        motion.fpga({}, start);
        MotionState state{};
        assert(parse_motion_state(wire(make_motion_state(99, motion.state())), state));
        if (scenario != "missing") brainContext.UpdateMotion(state, start);
        const auto context = brainContext.BeginExplicit(start);
        brainContext.Bind(context, "turn", start);
        if (scenario == "late") brainContext.BeginExplicit(start + 1);
        const uint64_t now = scenario == "stale" ? start + 501 : start + 1;
        std::string actual = "none";
        if (command == "stop") {
            const auto frame = wire(Frame{Type::Stop, 1, 0, {}});
            assert(frame.type == Type::Stop);
            motion.stop();
            assert(motion.state().mode == Mode::Manual && motion.state().reason == Reason::Stop);
            actual = "stop";
        } else {
            Action action{};
            if (parse_action(command.c_str(), action) && action != Action::Neutral &&
                brainContext.CanMove(brainContext.Capture("turn", now), now)) {
                const int throttle = requestedThrottle > 0 ? requestedThrottle :
                    speedMode == "max" ? 100 : brain::kDefaultThrottlePercent;
                const auto duration = static_cast<uint16_t>(requestedDuration > 0 ?
                    requestedDuration : brain::kPttMoveDurationMs);
                const auto duty = static_cast<uint8_t>(brain::ThrottleToDutyPercent(throttle));
                AiMove move{};
                assert(parse_ai_move(wire(make_ai_move(1, {state.generation, action, duty,
                                                         duration})), move));
                assert(move.speed == duty && move.duration_ms == duration);
                assert(motion.ai(move, now));
                actual = action_name(motion.state().action);
            }
        }
        assert(actual == expected);
        ++cases;
    }
    assert(cases > 0 && std::cin.eof());
    std::cout << "PASS " << cases << " API-to-UART scenarios\n";
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 2 && std::string(argv[1]) == "--api") return check_api_commands();
    const char* commands[] = {"forward", "backward", "left", "right", "forward_left",
        "forward_right", "backward_left", "backward_right", "pivot_left", "pivot_right"};
    assert(brain::kPttMoveDurationMs == 3000);
    const auto duty = brain::ThrottleToDutyPercent(brain::kDefaultThrottlePercent);
    assert(duty == 69 && brain::ThrottleToDutyPercent(0) == 0 &&
           brain::ThrottleToDutyPercent(20) == 71 &&
           brain::ThrottleToDutyPercent(100) == 100);
    // UART speed is already duty: Motion converts it to ticks, not throttle again.
    for (int throttle = 1; throttle <= 100; ++throttle) {
        const auto wireDuty = brain::ThrottleToDutyPercent(throttle);
        assert(wireDuty == 64 + ((throttle - 1) * 36 + 49) / 99);
        AiMove decoded{};
        assert(parse_ai_move(wire(make_ai_move(5, {1, Action::Forward,
                                                   uint8_t(wireDuty), 800})), decoded));
        const auto effort = primitive_effort(decoded.action, decoded.speed);
        assert(effort.left == (wireDuty * 1350 + 50) / 100 && effort.right == effort.left);
    }
    Control motion(42);
    brain::AiContext brainContext;
    assert(!brainContext.BeginExplicit(100).valid);
    brainContext.UpdateMotion(motion.state(), 100);
    assert(!brainContext.BeginExplicit(100).valid);
    motion.set_mode(Mode::Ai);
    motion.brain({kCloudReady | kWifiReady}, 100);
    SpiStatus fpga{};
    fpga.applied_seq = 31;
    motion.fpga(fpga, 100);
    motion.tick(100);
    MotionState state{};
    assert(parse_motion_state(wire(make_motion_state(23, motion.state())), state));
    assert(state.applied_seq == 31 && state.fpga_link);
    brainContext.UpdateMotion(state, 100);
    const auto context = brainContext.BeginExplicit(100);
    assert(brainContext.Bind(context, "turn-one", 100));
    assert(brainContext.CanMove(brainContext.Capture("turn-one", 100), 100));
    assert(!brainContext.Capture("other", 100).valid);
    for (uint16_t i = 0; i < std::size(commands); ++i) {
        Action action;
        assert(parse_action(commands[i], action));
        assert(static_cast<uint8_t>(action) == i + 1);
        AiMove move{};
        assert(parse_ai_move(wire(make_ai_move(i + 1, {state.generation, action, uint8_t(duty), 800})), move));
        assert(move.action == action && move.speed == duty && move.duration_ms == 800);
        assert(motion.ai(move, 100));
        assert(motion.state().action == action);
    }
    assert(!motion.ai({state.generation, Action::Forward, 56, 99}, 100));
    assert(!motion.ai({state.generation, Action::Forward, 56, 10001}, 100));
    assert(!motion.ai({state.generation, Action::Forward, 101, 800}, 100));
    assert(brainContext.CanMove(context, 600));
    assert(!brainContext.CanMove(context, 601));
    assert(!motion.ai({state.generation, Action::Forward, 56, 800}, 601));
    motion.brain({kCloudReady | kWifiReady}, 800);
    motion.fpga(fpga, 800);
    motion.tick(900);
    assert(motion.state().reason == Reason::AiComplete);
    brainContext.UpdateMotion(motion.state(), 900);
    assert(!brainContext.CanMove(context, 900));
    const auto newContext = brainContext.BeginExplicit(900);
    assert(!brainContext.Bind(newContext, "turn-one", 900));
    assert(brainContext.Bind(newContext, "turn-two", 900));
    assert(!brainContext.CanMove(context, 900));
    const uint32_t oldGeneration = state.generation;
    const Frame stop = wire(Frame{Type::Stop, 50, 0, {}});
    assert(stop.type == Type::Stop && stop.size == 0);
    motion.stop();
    brainContext.UpdateMotion(motion.state(), 901);
    assert(motion.state().reason == Reason::Stop && motion.state().mode == Mode::Manual);
    assert(!brainContext.CanMove(newContext, 901));
    motion.set_mode(Mode::Ai);
    assert(!motion.ai({oldGeneration, Action::Forward, 56, 800}, 901));

    std::array<uint8_t, kMaxFrame> bytes{};
    const auto size = encode_uart(make_ai_move(5, {state.generation, Action::Forward, 56, 800}),
                                  bytes.data(), bytes.size());
    bytes[size - 1] ^= 0x01;
    UartParser parser;
    Frame discarded;
    for (size_t i = 0; i < size; ++i) assert(!parser.push(bytes[i], discarded));
    assert(parser.errors() != 0);
    std::cout << "PASS 10 command IDs, throttle, duration, UART CRC, status, session, stale/missing, STOP and old generation\n";
}
