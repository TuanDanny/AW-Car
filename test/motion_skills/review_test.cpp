#include "review_bridge.hpp"
#include <cstdio>
#include <cstdlib>
using namespace motion::skills;
static unsigned count=0;
#define CHECK(x) do { ++count; if(!(x)){std::fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x);std::abort();} }while(0)
int main() {
    ReviewBridge bridge(1350);
    RawSensors raw{};
    auto s=bridge.sample(100000,raw,1,false,false);
    CHECK(!s.calibration_ready&&s.self_test_ok&&s.status==Status::Idle&&s.reason==Reason::Calibration);
    CHECK(!s.ack_fresh&&!s.zero_ack_fresh);
    CHECK(s.axis_deg[0]==0&&std::abs(s.axis_deg[1]-40)<1e-12&&std::abs(s.axis_deg[2]+40)<1e-12);
    for(bool v:s.range_valid) CHECK(!v);
    raw.range[0]={500,101000,Quality::Valid};
    raw.range[1]={600,101000,Quality::Valid};
    raw.range[2]={0,101000,Quality::Invalid};
    raw.range[3]={900,101000,Quality::Valid};
    bridge.observe_exchange({65535,{},102000,true,true,65534,true});
    bridge.observe_exchange({0,{},107000,true,true,65535,true});
    s=bridge.sample(108000,raw,1,false,false);
    CHECK(s.ack_fresh&&s.zero_ack_fresh&&s.self_test_ok);
    CHECK(s.range_valid[0]&&s.range_valid[1]&&!s.range_valid[2]&&s.range_valid[3]);
    CHECK(s.range_m[0]==.5&&s.range_m[1]==.6&&s.range_m[2]==0&&s.range_m[3]==.9);
    bridge.observe_exchange({1,{405,405},112000,true,true,0,false});
    s=bridge.sample(113000,raw,1,false,false);
    CHECK(s.ack_fresh&&!s.zero_ack_fresh&&s.self_test_ok);
    bridge.observe_exchange({2,{},117000,true,true,1,true});
    s=bridge.sample(118000,raw,2,true,true);
    CHECK(!s.calibration_ready&&s.self_test_ok&&!s.zero_ack_fresh&&s.status==Status::Idle);
    bridge.observe_exchange({3,{},122000,true,true,2,true});
    s=bridge.sample(123000,raw,2,true,true);
    CHECK(s.zero_ack_fresh&&s.self_test_ok);
    bridge.observe_exchange({3,{},127000,true,true,2,true});
    s=bridge.sample(128000,raw,2,true,true);
    CHECK(!s.ack_fresh&&!s.zero_ack_fresh&&s.self_test_ok);
    raw.range[0].started_us=500000;
    s=bridge.sample(400000,raw,2,false,false);
    for(bool v:s.range_valid) CHECK(!v);
    // Even an intentionally permissive simulated authority cannot start this
    // uncalibrated actual-hardware configuration.
    Calibration c{};
    c.permit_open_loop=true;
    RuntimeAdapter adapter(c,1350);
    Authority a{1,true,false,false};
    for(unsigned i=0;i<6;++i) {
        Request r{};r.kind=static_cast<Kind>(i);r.generation=1;r.id=i+1;
        CHECK(!adapter.start(500000,r,raw,a));
        CHECK(adapter.last_rejection()==Reason::Calibration);
        const auto out=adapter.tick(500000,raw,a);
        CHECK(!out.requested_pwm.left&&!out.requested_pwm.right);
    }
    const double wall=wall_projection(c.geometry.pose[Left],.5,0,true);
    CHECK(std::abs(wall-.5*std::sin(radians(40)))<1e-12);
    CHECK(std::abs(wall_projection(c.geometry.pose[Right],.5,0,false)-wall)<1e-12);
    std::printf("PASS review bridge: %u checks\n",count);
}
