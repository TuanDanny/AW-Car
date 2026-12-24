#include "car/mode_turn_guard.hpp"
#include "simple/control.hpp"
#include <cassert>
#include <iostream>
using namespace simple;
int main() {
    Control motion(42); BrainState brain{}; brain.flags=kWifiReady|kCloudReady;
    motion.brain(brain,10);motion.fpga({},10);
    brain::ModeTurnGuard guard;guard.update(motion.state(),10);
    auto token=guard.begin(10);assert(guard.permits(token,11));
    Frame request=make_mode_request(1,{token.generation,Mode::Ai,765});
    uint8_t bytes[kMaxFrame]{};auto n=encode_uart(request,bytes,sizeof(bytes));
    UartParser parser;Frame decoded{};bool received=false;
    for(size_t i=0;i<n;i++) received=parser.push(bytes[i],decoded)||received;
    ModeRequest parsed{};assert(received && parse_mode_request(decoded,parsed) && parsed.id==765);
    assert(motion.request_mode(parsed,11));auto state=motion.state();
    assert(state.mode==Mode::Ai && state.reason==Reason::ModeChanged && !motion.driver_enabled() && !state.left && !state.right);
    guard.update(state,12);assert(!guard.permits(token,12));
    assert(!motion.request_mode(parsed,12)); // duplicate
    auto next=guard.begin(12);auto stale=make_mode_request(2,{next.generation,Mode::Manual,766});
    motion.stop();guard.update(motion.state(),13);assert(!guard.permits(next,13));
    assert(parse_mode_request(stale,parsed) && !motion.request_mode(parsed,13));
    auto disconnected=guard.begin(14);guard.invalidate();assert(!guard.permits(disconnected,14));
    motion.brain({},15);assert(!motion.request_mode({motion.state().generation,Mode::Ai,767},15));
    std::cout << "PASS mode frame, stop, duplicate, stale and disconnect\n";
}
