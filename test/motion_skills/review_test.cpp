#include "review_bridge.hpp"
#include <cstdio>
#include <cstdlib>
using namespace motion::skills;
static unsigned count=0;
#define CHECK(x) do { ++count; if(!(x)){std::fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x);std::abort();} }while(0)
// Three independent failure classes. Successful SPI with a bad response still
// transmitted the new command; a failed transfer cannot be acknowledged next.
enum class Gap { Response, Transfer, Sequence };
static Exchange broken(Exchange x, Gap gap) {
    switch(gap) {
        case Gap::Response: x.response_valid=false; break;
        case Gap::Transfer: x.transfer_ok=false; break;
        case Gap::Sequence: x.applied_seq=uint16_t(x.applied_seq-1); break;
    }
    return x;
}
static void test_ack_gap(Gap gap) {
    AckTracker ack;
    auto t=ack.observe({1,{},1000,true,true,0,true});
    CHECK(!t.ack_us&&!t.zero_us&&!t.epoch);
    t=ack.observe({2,{},2000,true,true,1,true});
    CHECK(t.ack_us==2000&&t.zero_us==2000&&t.zero_since_us==2000&&t.epoch==0);
    t=ack.observe(broken({3,{},3000,true,true,2,true},gap));
    CHECK(!t.ack_us&&!t.zero_us&&!t.zero_since_us&&t.epoch==1);
    t=ack.observe({4,{},4000,true,true,3,true});
    if(gap==Gap::Transfer) {
        CHECK(!t.ack_us&&!t.zero_us&&!t.zero_since_us&&t.epoch==1);
        t=ack.observe({5,{},5000,true,true,4,true});
        CHECK(t.ack_us==5000&&t.zero_us==5000&&t.zero_since_us==5000&&t.epoch==1);
        t=ack.observe({6,{},6000,true,true,5,true});
        CHECK(t.ack_us==6000&&t.zero_us==6000&&t.zero_since_us==5000&&t.epoch==1);
    } else {
        CHECK(t.ack_us==4000&&t.zero_us==4000&&t.zero_since_us==4000&&t.epoch==1);
        t=ack.observe({5,{},5000,true,true,4,true});
        CHECK(t.ack_us==5000&&t.zero_us==5000&&t.zero_since_us==4000&&t.epoch==1);
    }
}
// Synthetic calibration ONLY. Never used by the real ReviewBridge.
static Calibration simulated_calibration() {
    Calibration c{};
    c.verified=c.gyro_calibrated=c.signed_dual_encoders=true;
    c.geometry.layout_verified=c.geometry.swept_coverage_verified=true;
    c.geometry.half_width_m=.14;c.geometry.half_length_m=.18;
    c.track_m=.24;c.left_m_per_count=c.right_m_per_count=.001;
    c.gyro_limit_rad_s=4.3;c.max_yaw_rad_s=2;
    c.max_speed_mps=.3;c.speed_upper_mps=.35;c.max_duty=.5;
    c.accel_mps2=.8;c.brake_mps2=.5;c.margin_m=.1;
    c.front_clearance_m=.5;c.turn_clearance_m=.2;c.range_max_m=4;
    c.angle_tol_rad=.05;c.distance_tol_m=.02;c.quiet_rad_s=.05;c.rest_mps=.01;
    c.angle_kp=2;c.distance_kp=1;c.heading_kp=1;c.wall_kp=1;
    c.stall_speed_mps=.05;c.wall_max_m=2;c.scan_angle_rad=.5;
    c.recovery_min_yaw_rad=.8;c.segment_m=.5;c.wall_heading_limit_rad=.3;
    c.reaction_ms=300;c.settle_ms=10;c.stop_confirm_ms=500;
    c.stall_ms=500;c.max_task_ms=10000;c.wall_step_ms=1000;
    c.explore_no_progress_ms=2000;c.max_scan_steps=8;c.max_explore_avoids=3;
    c.explore_progress_m=.1;
    return c;
}
static RawSensors simulated_sensors(Micros now) {
    RawSensors raw{};
    for(auto& r:raw.range)r={2000,now,Quality::Valid};
    raw.gyro={0,now,Quality::Valid};
    raw.enc={0,0,now,Quality::Valid,true};
    return raw;
}
static void test_gap_between_ticks(Gap gap, bool stopping) {
    const auto c=simulated_calibration();
    CHECK(valid_config(c));
    RuntimeAdapter adapter(c,1350);
    const Authority owner{1,true,false,false};
    Micros now=100000;
    uint16_t seq=1;
    auto exchange=[&](PwmCommand pwm,Micros at) {
        Exchange x{seq,pwm,at,true,true,uint16_t(seq-1),!pwm.left&&!pwm.right};
        ++seq;return x;
    };
    adapter.observe_exchange(exchange({},now-5000));
    adapter.observe_exchange(exchange({},now));
    Request r{};r.kind=Kind::MoveDistance;r.id=1;r.generation=1;
    r.timeout_ms=2000;r.speed_mps=.2;r.distance_m=.5;
    CHECK(adapter.start(now,r,simulated_sensors(now),owner));
    PwmCommand pwm{};
    // Acquire a fresh stopped survey, then obtain a real nonzero kernel output.
    for(unsigned i=0;i<30;++i) {
        now+=5000;
        adapter.observe_exchange(exchange(pwm,now));
        const auto result=adapter.tick(now,simulated_sensors(now),owner);
        CHECK(result.skill.status==Status::Running);
        pwm=result.requested_pwm;
        if(pwm.left&&pwm.right)break;
    }
    CHECK(pwm.left>0&&pwm.right>0);
    if(stopping) {
        CHECK(adapter.cancel(now).status==Status::Stopping);
        pwm={};
    }
    // Neither the bad exchange nor the recovery is followed by an intermediate
    // tick. The final ACK is fresh; only the epoch can expose this gap.
    adapter.observe_exchange(broken(exchange(pwm,now+1000),gap));
    adapter.observe_exchange(exchange(pwm,now+2000));
    adapter.observe_exchange(exchange(pwm,now+3000));
    now+=5000;
    const auto result=adapter.tick(now,simulated_sensors(now),owner);
    CHECK(result.skill.status==Status::Fault&&result.skill.reason==Reason::AckLost);
    CHECK(!result.skill.stop_confirmed&&!result.requested_pwm.left&&!result.requested_pwm.right);
    adapter.observe_exchange(exchange({},now+5000));
    const auto later=adapter.tick(now+5000,simulated_sensors(now+5000),owner);
    CHECK(later.skill.status==Status::Fault&&!later.requested_pwm.left&&!later.requested_pwm.right);
}
int main() {
    for(const auto gap:{Gap::Response,Gap::Transfer,Gap::Sequence}) {
        test_ack_gap(gap);
        test_gap_between_ticks(gap,false);
        test_gap_between_ticks(gap,true);
    }
    ReviewBridge bridge(1350);
    RawSensors raw{};
    auto s=bridge.sample(100000,raw,1,false,false);
    CHECK(!s.calibration_ready&&s.self_test_ok&&s.status==Status::Idle&&s.reason==Reason::Calibration);
    CHECK(!s.ack_fresh&&!s.zero_ack_fresh);
    CHECK(s.axis_deg[0]==0&&std::abs(s.axis_deg[1]-45)<1e-12&&std::abs(s.axis_deg[2]+45)<1e-12);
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
    CHECK(std::abs(wall-.5/std::sqrt(2.0))<1e-12);
    CHECK(std::abs(wall_projection(c.geometry.pose[Right],.5,0,false)-wall)<1e-12);
    std::printf("PASS review bridge: %u checks\n",count);
}
