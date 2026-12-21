#include <array>
#include <cassert>
#include <iostream>
#include <string>

#include "car/ai_context.hpp"
#include "protocols/conversation_memory.hpp"
#include "simple/protocol.hpp"

using brain::AiContext;
using simple::Action;
using simple::AiMove;
using simple::Mode;
using simple::MotionState;

enum class Change { None, Cancel, Stop, NetworkLoss, Manual, Generation, Stale, Expired,
                    MissedTurn, WrongSession, SameTurn, NoAudio, Interrupted, DmaTail, JustBeforeExpiry };

void exercise(Action action, Change change) {
    AiContext brain;
    MotionState motion{};
    motion.mode = Mode::Ai;
    motion.generation = 3;
    constexpr uint64_t start = 100;
    brain.UpdateMotion(motion, start);
    const auto origin = brain.BeginExplicit(start);
    assert(brain.Bind(origin, "first-listen", start));
    const AiMove expected{motion.generation, action, 62, 1500};
    assert(brain.ArmVoiceIntent(origin, expected, start));
    const bool not_played = change == Change::NoAudio || change == Change::Interrupted;
    if (!not_played) assert(brain.MarkVoiceIntentPresented(origin, 160, 31));
    switch (change) {
        case Change::Cancel: brain.ClearPending(); break;
        case Change::Stop: brain.Invalidate(); break;
        case Change::NetworkLoss: brain.AudioClosed(); break;
        case Change::Manual: motion.mode = Mode::Manual; break;
        case Change::Generation: ++motion.generation; break;
        case Change::MissedTurn: brain.BeginExplicit(200); break;
        case Change::SameTurn:
            assert(!brain.ConsumeVoiceIntent(origin, 200));
            return;
        default: break;
    }
    uint64_t now = change == Change::Stale ? 601 : change == Change::DmaTail ? 190 : 200;
    if (change == Change::Expired || change == Change::JustBeforeExpiry) {
        for (now = 300; now < 15100; now += 200) brain.UpdateMotion(motion, now);
        if (change == Change::JustBeforeExpiry) --now;
    }
    brain.UpdateMotion(motion, now);
    const auto next = brain.BeginExplicit(now);
    if (change != Change::Manual) assert(brain.Bind(next, "next-listen", now));
    if (change == Change::Interrupted) assert(!brain.MarkVoiceIntentPresented(origin, now, 31));
    const auto captured = brain.Capture(change == Change::WrongSession ? "first-listen" : "next-listen", now);
    auto found = brain.ConsumeVoiceIntent(captured, now);
    assert(found.has_value() == (change == Change::None || change == Change::JustBeforeExpiry));
    assert(!brain.ConsumeVoiceIntent(captured, now));
    if (!found) return;
    std::array<uint8_t, simple::kMaxFrame> bytes{};
    const auto size = simple::encode_uart(simple::make_ai_move(1, *found), bytes.data(), bytes.size());
    simple::UartParser parser;
    simple::Frame frame;
    for (size_t i = 0; i < size; ++i) assert(parser.push(bytes[i], frame) == (i + 1 == size));
    AiMove decoded{};
    assert(simple::parse_ai_move(frame, decoded));
    assert(decoded.generation == expected.generation && decoded.action == action &&
           decoded.speed == 62 && decoded.duration_ms == 1500);
}

int main() {
    int scenarios = 0;
    for (uint8_t id = 1; id <= 10; ++id) {
        for (uint8_t state = 0; state <= static_cast<uint8_t>(Change::JustBeforeExpiry); ++state) {
            exercise(static_cast<Action>(id), static_cast<Change>(state));
            ++scenarios;
        }
    }
    AiContext other;
    assert(!other.ConsumeVoiceIntent({}, 100));
    voice::ConversationMemory memory, secondDevice;
    for (int i = 0; i < 8; ++i) memory.Add("câu " + std::to_string(i), "trả lời", 100 + i);
    const auto& window = memory.Read(108);
    assert(window.size() == 5 && window.front().first == "câu 3" && window.back().first == "câu 7");
    assert(secondDevice.Read(108).empty());
    memory.Add(std::string(199, 'a') + "ế", "tiếng Việt", 110);
    assert(memory.Read(110).back().first == std::string(199, 'a'));
    assert(!memory.Read(300109).empty());
    assert(memory.Read(300110).empty());
    memory.Add("câu khác", "trả lời khác", 300111);
    memory.Clear();
    assert(memory.Read(300112).empty());
    std::cout << "PASS " << scenarios << " pending-intent policies, plus memory isolation, size, TTL and reset\n";
}
