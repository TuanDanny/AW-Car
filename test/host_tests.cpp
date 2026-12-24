#include "../esp/motion/main/reflex/front_avoidance.hpp"
#include "../esp/motion/sensors/ultrasonic_schedule.hpp"
#include "simple/control.hpp"
#include "simple/pid.hpp"
#include "simple/network_policy.hpp"
#include "simple/log_ring.hpp"
#include "../esp/motion/main/network_activity.hpp"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>

namespace {
unsigned assertions=0;
void check(bool value,const char* condition,int line) {
    ++assertions;if(!value) { std::fprintf(stderr,"FAIL line=%d %s\n",line,condition);std::exit(1); }
}
#define CHECK(x) check(bool(x),#x,__LINE__)
void links(simple::Control& c,uint64_t now) {
    c.fpga({},now);simple::BrainState brain{};brain.flags=3;c.brain(brain,now);
}
void codec() {
    simple::ModeRequest mode{};
    auto mode_frame=simple::make_mode_request(8,{123,simple::Mode::Ai,1});
    CHECK(simple::parse_mode_request(mode_frame,mode));CHECK(mode.generation==123 && mode.mode==simple::Mode::Ai);
    mode_frame.payload[4]=2;CHECK(!simple::parse_mode_request(mode_frame,mode));
    mode_frame.size=4;CHECK(!simple::parse_mode_request(mode_frame,mode));
    mode_frame=simple::make_mode_request(9,{123,simple::Mode::Ai,0});CHECK(!simple::parse_mode_request(mode_frame,mode));
    simple::Control mode_control(123);
    CHECK(!mode_control.request_mode({123,simple::Mode::Ai},1));
    links(mode_control,1);CHECK(mode_control.manual(simple::Action::Forward,30,1));
    mode_control.tick(1);mode_control.tick(2);
    CHECK(mode_control.request_mode({123,simple::Mode::Ai},2));
    CHECK(mode_control.state().mode==simple::Mode::Ai && !mode_control.driver_enabled() && mode_control.state().left==0);
    CHECK(!mode_control.request_mode({123,simple::Mode::Manual},2));
    CHECK(!mode_control.request_mode({mode_control.state().generation,simple::Mode::Manual},1000)); // stale links
    const auto epoch=mode_control.state().generation;mode_control.stop();
    CHECK(!mode_control.request_mode({epoch,simple::Mode::Ai},3));
    CHECK(mode_control.state().mode==simple::Mode::Manual && !mode_control.driver_enabled());
    const auto* sample=reinterpret_cast<const uint8_t*>("123456789");
    CHECK(simple::crc16(sample,9)==0x29b1);
    std::mt19937 random(731);
    for(unsigned i=0;i<12000;++i) {
        const simple::SpiCommand sent{uint16_t(random()),int16_t(int(random()%2701)-1350),int16_t(int(random()%2701)-1350)};
        auto bytes=simple::encode_spi_command(sent);simple::SpiCommand got{};
        CHECK(simple::decode_spi_command(bytes,got));CHECK(got.seq==sent.seq && got.left==sent.left && got.right==sent.right);
        bytes[random()%32]^=uint8_t(1U<<(random()%8));CHECK(!simple::decode_spi_command(bytes,got));
    }
    simple::SpiStatus s{7,65535,0xffffffff,12345,1350,2700,42,0xffffffff},decoded{};
    auto bytes=simple::encode_spi_status(s);CHECK(simple::decode_spi_status(bytes,decoded));
    CHECK(decoded.right_age_ticks==0xffffffff && decoded.left_count==0xffffffff && decoded.left_period_ticks==1350);
    bytes[3]|=0x80;simple::write16(bytes.data()+30,simple::crc16(bytes.data(),30));CHECK(!simple::decode_spi_status(bytes,decoded));
    simple::SpiCommand invalid{};
    for(int duty:{-1351,1351,-32768,32767}) CHECK(!simple::decode_spi_command(simple::encode_spi_command({4,int16_t(duty),0}),invalid));
    std::array<uint8_t,simple::kMaxFrame> out{};simple::UartParser parser;simple::Frame received{};
    for(unsigned i=0;i<1024;++i) {
        simple::Frame f{simple::Type::WifiConfig,uint16_t(i),uint8_t(random()%129),{}};
        for(auto& b:f.payload) b=uint8_t(random());
        const auto length=simple::encode_uart(f,out.data(),out.size());CHECK(length==size_t(f.size)+9);
        unsigned messages=0;
        for(size_t j=0;j<length;++j) if(parser.push(out[j],received)) ++messages;
        CHECK(messages==1 && received.seq==f.seq && received.size==f.size);
        CHECK(std::memcmp(received.payload.data(),f.payload.data(),f.size)==0);
    }
    auto f=simple::make_ai_move(65535,{0x12345678,simple::Action::Left,30,3000});
    const auto n=simple::encode_uart(f,out.data(),out.size());
    out[n-1]^=1;for(size_t j=0;j<n;++j) CHECK(!parser.push(out[j],received));
    out[n-1]^=1;unsigned accepted=0;
    for(size_t j=0;j<n;++j) accepted+=parser.push(out[j],received)?1:0;
    CHECK(accepted==1 && parser.errors()>0);simple::AiMove ai{};CHECK(simple::parse_ai_move(received,ai));
    CHECK(ai.duration_ms==3000 && ai.generation==0x12345678);
    // Truncated big frame followed by good frames: bounded memory and recovery.
    parser.reset();const uint8_t fragment[]={0x53,0x31,1,0x01,128,0,0,9};
    for(auto b:fragment) parser.push(b,received);
    accepted=0;for(unsigned repeat=0;repeat<24;++repeat) for(size_t j=0;j<n;++j) accepted+=parser.push(out[j],received)?1:0;
    CHECK(accepted>10);
    f=simple::make_ai_move(1,{1,simple::Action::Forward,101,1000});CHECK(!simple::parse_ai_move(f,ai));
    for(auto duration:{1,99,10001,65535}) { f=simple::make_ai_move(1,{1,simple::Action::Forward,30,uint16_t(duration)});CHECK(!simple::parse_ai_move(f,ai)); }
    simple::BrainState b{};b.flags=15;b.ssid[31]='X';b.ipv4={192,168,100,2};b.rssi=-45;
    simple::BrainState b2{};CHECK(simple::parse_brain_state(simple::make_brain_state(3,b),b2));CHECK(b2.rssi==-45 && b2.ssid[31]=='X');
    simple::MotionState m{44,simple::Mode::Ai,simple::Action::Right,100,simple::Reason::Active,1350,-1350,true,9,10,65535},m2{};
    CHECK(simple::parse_motion_state(simple::make_motion_state(1,m),m2));CHECK(m2.right==-1350 && m2.generation==44 && m2.mode==simple::Mode::Ai);
}
void control() {
    using namespace simple;
    Control c(91);CHECK(c.state().mode==Mode::Manual && c.state().left==0 && !c.driver_enabled());
    CHECK(!c.manual(Action::Forward,30,0));links(c,100);
    CHECK(c.manual(Action::Forward,30,100));c.tick(100);CHECK(c.driver_enabled() && c.state().left==0);
    c.tick(101);CHECK(c.state().left==405 && c.state().right==405);
    links(c,599);c.tick(599);CHECK(c.state().left==405);c.tick(600);CHECK(c.state().left==0 && c.state().reason==Reason::ManualTimeout);
    CHECK(c.manual(Action::Backward,100,601));c.tick(601);CHECK(c.state().left==0);
    c.tick(638);CHECK(c.state().left==0);c.tick(639);CHECK(c.state().left==0);c.tick(640);CHECK(c.state().left==-1350);
    CHECK(c.manual(Action::Left,30,650));c.tick(650);CHECK(c.state().left==0 && c.state().right==0);
    links(c,700);c.tick(700);c.tick(701);CHECK(c.state().left==-405 && c.state().right==405);
    const auto old=c.state().generation;c.stop();CHECK(c.state().generation!=old && c.state().mode==Mode::Manual && c.state().left==0);
    c.set_mode(Mode::Ai);links(c,800);const auto epoch=c.state().generation;
    CHECK(!c.manual(Action::Forward,30,800));CHECK(!c.ai({old,Action::Forward,30,1000},800));
    CHECK(c.ai({epoch,Action::Forward,30,1000},800));c.tick(800);c.tick(801);CHECK(c.state().left==405);
    links(c,1290);c.tick(1290);links(c,1780);c.tick(1799);CHECK(c.state().left==405);
    c.tick(1800);CHECK(c.state().left==0 && c.state().mode==Mode::Ai && c.state().reason==Reason::AiComplete);
    links(c,1900);CHECK(c.ai({epoch,Action::Forward,50,3000},1900));c.tick(1900);c.tick(1901);
    CHECK(c.ai({epoch,Action::Right,30,100},1950));c.tick(1950);links(c,2000);c.tick(2000);c.tick(2001);
    CHECK(c.state().left==405 && c.state().right==-405);c.tick(2050);CHECK(c.state().left==0);
    CHECK(c.ai({epoch,Action::Forward,30,1000},2100));c.disconnect();CHECK(c.state().mode==Mode::Ai); // Web loss independent of AI.
    links(c,2100);c.tick(2100);c.tick(2101);CHECK(c.state().left==405);
    c.fpga({},2602);c.tick(2602);CHECK(c.state().reason==Reason::BrainLost && c.state().mode==Mode::Manual && !c.driver_enabled());
    links(c,2700);CHECK(c.manual(Action::Forward,30,2700));c.tick(2700);c.tick(2701);c.disconnect();CHECK(c.state().left==0 && c.state().mode==Mode::Manual);
    CHECK(c.manual(Action::Forward,30,2800));c.tick(2800);c.tick(2801);c.tick(3301);CHECK(c.state().reason==Reason::FpgaLost);
    links(c,3400);c.tick(3400);CHECK(c.state().left==0); // no replay after SPI recovery
    CHECK(c.manual(Action::Right,0,3401));c.tick(3401);CHECK(c.state().left==0 && !c.driver_enabled());
    c.set_mode(Mode::Ai);links(c,3500);CHECK(c.ai({c.state().generation,Action::Forward,30,1000},3500));
    BrainState offline{};c.brain(offline,3501);c.tick(3501);CHECK(c.state().reason==Reason::InternetLost && c.state().mode==Mode::Manual);
    c.takeover();CHECK(c.state().reason==Reason::Takeover && c.state().left==0);
    CHECK(!c.manual(Action(99),30,3502));CHECK(!c.manual(Action::Forward,101,3502));
    // Manual remains independent of absent Brain/Internet.
    c.fpga({},10000);CHECK(c.manual(Action::Forward,30,10000));c.tick(10000);c.tick(10001);CHECK(c.state().left==405);
    for(auto a:{Action::Forward,Action::Backward,Action::Left,Action::Right}) for(auto speed:{0,30,100}) {
        Control isolated(1);links(isolated,1);CHECK(isolated.manual(a,uint8_t(speed),1));isolated.tick(1);isolated.tick(2);
        const int magnitude=(speed*1350+50)/100;CHECK(std::abs(isolated.state().left)==magnitude && std::abs(isolated.state().right)==magnitude);
    }
}
void primitive_codec() {
    using namespace simple;
    CHECK(unsigned(Action::Forward)==1 && unsigned(Action::Backward)==2 &&
          unsigned(Action::Left)==3 && unsigned(Action::Right)==4);
    for(unsigned id=0;id<=unsigned(Action::PivotRight);++id) {
        Action parsed=Action::Neutral;
        CHECK(parse_action(action_name(Action(id)),parsed) && unsigned(parsed)==id);
        for(auto speed:{0,30,100}) {
            AiMove move{123,Action(id),uint8_t(speed),3000},decoded{};
            CHECK(parse_ai_move(make_ai_move(3,move),decoded) && decoded.action==Action(id));
            MotionState state{},received{};state.action=Action(id);
            CHECK(parse_motion_state(make_motion_state(4,state),received) && received.action==Action(id));
        }
    }
    Action parsed=Action::Forward;
    CHECK(!parse_action(nullptr,parsed) && !parse_action("forward_left_extra",parsed));
    for(unsigned id=11;id<=255;++id) {
        AiMove move{123,Action(id),30,3000},decoded{};
        CHECK(!valid_action(Action(id)) && !parse_ai_move(make_ai_move(2,move),decoded));
        MotionState state{},received{};state.action=Action(id);
        CHECK(!parse_motion_state(make_motion_state(4,state),received));
    }
    StartupEnvelope bad({true,500,0});CHECK(!bad.config().enabled);
    CHECK(StartupConfig{}.enabled==false && StartupConfig{}.gain_percent==100);
}
void pid() {
    simple::Pid p;p.kp=2;p.ki=3;p.kd=.1f;p.high=100;p.integral_high=20;
    for(unsigned i=0;i<10000;++i) { const float out=p.update(1000,0);CHECK(std::isfinite(out) && out>=0 && out<=100 && p.integral<=20); }
    p.reset();CHECK(p.integral==0 && p.previous_error==0 && p.derivative==0);
    p.dt=0;CHECK(p.update(10,0)==0);
}
void ai_default_duration() {
    using namespace simple;
    CHECK(AiMove{}.duration_ms==3000);
    for(auto duration:{uint16_t(0),kAiDefaultDurationMs,uint16_t(1000),uint16_t(10000)}) {
        Control c(42);c.set_mode(Mode::Ai);links(c,100);
        CHECK(c.ai({c.state().generation,Action::Forward,30,duration},100));
        const uint64_t deadline=100+(duration?duration:kAiDefaultDurationMs);
        for(uint64_t now=100;now<deadline;now+=100) { links(c,now);c.tick(now); }
        links(c,deadline-1);c.tick(deadline-1);CHECK(c.state().left==405);
        c.tick(deadline);CHECK(c.state().left==0 && c.state().reason==Reason::AiComplete);
    }
}
void ai_long_duration_safety() {
    using namespace simple;
    for (unsigned id = unsigned(Action::Forward); id <= unsigned(Action::PivotRight); ++id) {
        for (uint16_t duration : {uint16_t(100), uint16_t(3000), uint16_t(5000), kAiMaxDurationMs}) {
            AiMove sent{42, Action(id), 69, duration}, decoded{};
            CHECK(parse_ai_move(make_ai_move(1, sent), decoded));
            CHECK(decoded.action == sent.action && decoded.speed == 69 && decoded.duration_ms == duration);
            Control c(41); c.set_mode(Mode::Ai); links(c, 100);
            const auto generation = c.state().generation;
            CHECK(c.ai({generation, Action(id), 69, duration}, 100));
            for (uint64_t now=100; now<100+duration; now+=100) { links(c,now); c.tick(now); }
            links(c,100+duration-1); c.tick(100+duration-1);
            CHECK(c.state().action == Action(id));
            c.tick(100+duration); CHECK(c.state().action == Action::Neutral && c.state().reason == Reason::AiComplete);
        }
    }
    for (int cause=0; cause<4; ++cause) {
        Control c(99); c.set_mode(Mode::Ai); links(c,100);
        const auto generation=c.state().generation;
        CHECK(c.ai({generation,Action::Forward,69,10000},100)); c.tick(100); c.tick(101);
        links(c,1000);
        if (cause==0) c.stop();
        else if (cause==1) { c.fpga({},1601); c.tick(1601); }
        else if (cause==2) { c.brain({kWifiReady|kCloudReady},1601); c.tick(1601); }
        else { c.brain({},1001); c.tick(1001); }
        CHECK(c.state().action == Action::Neutral && c.state().mode == Mode::Manual && !c.driver_enabled());
        links(c,1700); c.tick(1700); CHECK(c.state().action == Action::Neutral);
        CHECK(!c.ai({generation,Action::Forward,69,10000},1700));
    }
}
void maintenance() {
    using namespace simple;
    Control c(20);links(c,1);CHECK(c.manual(Action::Forward,100,1));c.tick(1);c.tick(2);
    CHECK(c.driver_enabled() && c.state().left==1350);
    c.set_mode(Mode::Ai);const auto old=c.state().generation;
    CHECK(c.ai({old,Action::Forward,100,3000},3));c.tick(3);c.tick(4);
    c.maintenance(true);CHECK(c.maintaining() && !c.driver_enabled() && c.state().left==0);
    CHECK(c.state().mode==Mode::Manual && c.state().reason==Reason::Maintenance);
    const auto entered=c.state().generation;c.maintenance(true);CHECK(c.state().generation==entered);
    for(unsigned n=0;n<1000;++n) {
        links(c,5+n);c.set_mode(Mode::Ai);
        CHECK(!c.manual(Action::Forward,100,5+n));
        CHECK(!c.ai({c.state().generation,Action::Backward,100,3000},5+n));
        c.tick(5+n);CHECK(!c.driver_enabled() && !c.state().left && !c.state().right);
    }
    c.stop();CHECK(c.maintaining() && c.state().reason==Reason::Maintenance);
    c.maintenance(false);c.tick(1005);
    CHECK(!c.maintaining() && !c.driver_enabled() && !c.state().left && c.state().mode==Mode::Manual);
    CHECK(!c.ai({old,Action::Forward,100,1000},1005)); // Old AI cannot survive update/failure.
    c.set_mode(Mode::Ai);CHECK(!c.ai({old,Action::Forward,100,1000},1005));
    c.set_mode(Mode::Manual);CHECK(c.manual(Action::Forward,30,1005));c.tick(1005);c.tick(1006);
    CHECK(c.state().left==405); // Only a fresh explicit command may move again.
}
void network_policy() {
    using P=simple::NetworkPolicy;using A=P::Action;
    P p;CHECK(p.step(0,false)==A::None);
    p.configure(0);CHECK(p.step(499,false)==A::None);CHECK(p.step(500,false)==A::Connect);
    CHECK(p.step(1000,false)==A::None); // Do not restart a DHCP/connection attempt.
    CHECK(p.step(15500,false)==A::Cancel);CHECK(p.failures()==1);
    p.disconnected(15501);CHECK(p.failures()==1); // Duplicate event does not postpone forever.
    CHECK(p.step(16499,false)==A::None);CHECK(p.step(16500,false)==A::Connect);
    p.got_ip();CHECK(p.online() && p.failures()==0);CHECK(p.step(50000,true)==A::None);
    p.disconnected(50000);CHECK(p.step(51000,true)==A::None);
    CHECK(p.step(52999,false)==A::None);CHECK(p.step(53000,false)==A::Connect);
    CHECK(p.step(53001,true)==A::Cancel); // Cancel off-channel attempts if driving starts.
    CHECK(p.step(55000,false)==A::None);CHECK(p.step(55001,false)==A::Connect);
    p.configure(60000);uint64_t now=60500;
    for(unsigned n=0;n<12;++n) {
        CHECK(p.step(now,false)==A::Connect);p.disconnected(now);
        const auto wait=p.retry_ms(now);CHECK(wait>=1000 && wait<=60000);
        if(n>=5) CHECK(wait==60000);
        CHECK(p.step(now+wait-1,false)==A::None);now+=wait;
    }
    CHECK(simple::on_interface(0x0104a8c0,0x0104a8c0));
    CHECK(!simple::on_interface(0,0));CHECK(!simple::on_interface(0x6401a8c0,0x0104a8c0));
    uint8_t ap[4]={192,168,4,1},sta[4]={192,168,0,10};uint32_t a{},s{},got{};
    CHECK(simple::ipv4_destination(ap,4,a));CHECK(simple::ipv4_destination(sta,4,s));
    uint8_t mapped[16]={0};mapped[10]=mapped[11]=0xff;std::memcpy(mapped+12,ap,4);
    CHECK(simple::ipv4_destination(mapped,16,got) && simple::on_interface(got,a));
    std::memcpy(mapped+12,sta,4);
    CHECK(simple::ipv4_destination(mapped,16,got) && !simple::on_interface(got,a));
    mapped[0]=0x20;CHECK(!simple::ipv4_destination(mapped,16,got)); // Real IPv6 is not an AP IPv4 match.
    mapped[0]=0;mapped[10]=0;CHECK(!simple::ipv4_destination(mapped,16,got));
    for(size_t size:{0U,1U,3U,5U,15U}) CHECK(!simple::ipv4_destination(mapped,size,got));

    // Use the same predicate as Runtime, with actual zero-output transition states.
    simple::Control c(400);links(c,500);
    CHECK(c.manual(simple::Action::Forward,30,500));c.tick(500);
    CHECK(c.state().reason==simple::Reason::Waking && !c.state().left && !c.state().right);
    CHECK(motion::network_motion_busy(c.state(),false,false));
    P waking;waking.configure(0);
    CHECK(waking.step(500,motion::network_motion_busy(c.state(),false,false))==A::None);
    P connecting;connecting.configure(0);CHECK(connecting.step(500,false)==A::Connect);
    CHECK(connecting.step(501,motion::network_motion_busy(c.state(),false,false))==A::Cancel);
    c.tick(501);CHECK(c.state().left==405);
    CHECK(c.manual(simple::Action::Backward,30,502));c.tick(502);
    CHECK(c.state().reason==simple::Reason::Reversing && !c.state().left && !c.state().right);
    P reversing;reversing.configure(0);
    CHECK(reversing.step(502,motion::network_motion_busy(c.state(),false,false))==A::None);
    P online;online.configure(0);CHECK(online.step(500,false)==A::Connect);online.got_ip();
    CHECK(online.step(502,motion::network_motion_busy(c.state(),false,false))==A::None && online.online());
    c.stop();CHECK(!motion::network_motion_busy(c.state(),false,false));
    CHECK(motion::network_motion_busy(c.state(),true,false));
    CHECK(motion::network_motion_busy(c.state(),false,true));
    c.maintenance(true);CHECK(motion::network_motion_busy(c.state(),false,true));
    P idle;idle.configure(0);CHECK(idle.step(500,motion::network_motion_busy(c.state(),false,false))==A::Connect);
    auto inconsistent=c.state();inconsistent.left=1;
    CHECK(motion::network_motion_busy(inconsistent,false,false));
}
void front_avoidance() {
    using motion::FrontAvoidance;
    using motion::UltrasonicRanges;
    using simple::Action;
    FrontAvoidance avoid;
    simple::Control control(17);
    auto update = [&](uint64_t ms, UltrasonicRanges ranges, bool zero_ack = true) {
        CHECK(avoid.renew(ms * 1000, 100));
        links(control, ms);
        auto action = avoid.update(ms * 1000, ranges, zero_ack, ms * 1000);
        CHECK(control.manual(action, avoid.duty(), ms));
        control.tick(ms);
        return action;
    };
    const auto range = [](uint32_t mm, uint64_t ms) { return motion::UltrasonicRange{mm, ms * 1000}; };
    // AI mode uses the same reflex output, renewed locally while the Brain link is live.
    {
        simple::Control autonomous(99);motion::FrontAvoidance reflex;
        autonomous.set_mode(simple::Mode::Ai);
        const auto generation=autonomous.state().generation;
        for(uint64_t ms=100;ms<=12100;ms+=10) {
            links(autonomous,ms);CHECK(reflex.renew(ms*1000,69));
            const auto action=reflex.update(ms*1000,{range(900,ms),{},{}},true,ms*1000);
            CHECK(action==Action::Forward && autonomous.ai({generation,action,reflex.duty(),100},ms));
            autonomous.tick(ms);
        }
        CHECK(autonomous.state().left>0);
        const uint64_t ms=12110;links(autonomous,ms);CHECK(reflex.renew(ms*1000,69));
        const auto blocked=reflex.update(ms*1000,{range(250,ms),range(200,ms),range(900,ms)},false,ms*1000);
        CHECK(blocked==Action::Neutral && autonomous.ai({generation,blocked,69,100},ms));
        autonomous.tick(ms);CHECK(!autonomous.driver_enabled());
        autonomous.stop();reflex.cancel();CHECK(!autonomous.ai({generation,Action::Forward,69,100},ms+1));
        CHECK(!autonomous.driver_enabled());
        autonomous.set_mode(simple::Mode::Ai);
        const auto fresh=autonomous.state().generation;
        links(autonomous,ms+2);CHECK(autonomous.ai({fresh,Action::Forward,69,100},ms+2));
        autonomous.tick(ms+2);autonomous.tick(ms+3);CHECK(autonomous.driver_enabled());
        autonomous.brain({},ms+4);CHECK(!autonomous.ai({fresh,Action::Forward,69,100},ms+4));
        autonomous.tick(ms+4);CHECK(!autonomous.driver_enabled() && autonomous.state().mode==simple::Mode::Manual);
        links(autonomous,ms+5);CHECK(!autonomous.ai({fresh,Action::Forward,69,100},ms+5));
    }
    CHECK(update(100, {range(700, 100), {}, {}}) == Action::Forward);
    CHECK(update(101, {range(700, 100), {}, {}}) == Action::Forward && control.state().left > 0);
    CHECK(control.state().speed==100);
    CHECK(update(120, {range(500, 120), range(900, 110), {}}) == Action::Neutral);
    CHECK(!control.driver_enabled() && !control.state().left && !control.state().right);
    CHECK(avoid.phase() == FrontAvoidance::Phase::SearchSettle);
    CHECK(update(220, {range(700, 220), {}, {}}) == Action::Neutral);
    CHECK(avoid.update(270000, {range(700, 269), {}, {}}, false, 220000) == Action::Neutral);
    CHECK(avoid.phase() == FrontAvoidance::Phase::AckLost && !avoid.renew(280000, 45));
    avoid.cancel();
    CHECK(update(1000, {range(590, 999), {}, {}}) == Action::Forward);
    CHECK(avoid.update(1250000, {range(590, 1240), {}, {}}, false, 1250000) == Action::Neutral);
    CHECK(avoid.phase() == FrontAvoidance::Phase::LeaseExpired && !avoid.renew(1251000, 45));
    avoid.cancel(); // release or STOP
    CHECK(update(1300, {range(590, 900), {}, {}}) == Action::Forward); // stale range is ignored
    CHECK(!avoid.renew(1550000, 45)); // late packet even if the loop missed the deadline
    CHECK(!avoid.active());
    avoid.cancel();
    CHECK(avoid.renew(2000000, 64, Action::Backward));
    CHECK(avoid.duty() == 64 && avoid.boost_allowed());
    CHECK(avoid.renew(2199000, 64, Action::Backward)); // a delayed heartbeat is tolerated
    CHECK(!avoid.renew(2449000, 64, Action::Backward)); // exactly at deadline latches stop
    CHECK(!avoid.renew(2450000, 64, Action::Backward));
    avoid.cancel();
    CHECK(avoid.renew(2460000, 64, Action::Backward)); // explicit release permits a new hold
    // Reproduce the old mailbox loss of continuity: actual receives every
    // 50 ms, but only the final timestamp is passed to the scalar renew.
    avoid.cancel();
    CHECK(avoid.renew(100000, 64));
    CHECK(!avoid.renew(350000, 64));
    CHECK(avoid.phase() == FrontAvoidance::Phase::LeaseExpired);
    // The identical arrival sequence must survive coalescing, even though
    // the overall span is >= lease. Only actual gaps and final age matter.
    avoid.cancel();
    CHECK(avoid.renew(100000, 64));
    motion::HoldBatch batch;
    for (uint64_t t=150000;t<=350000;t+=50000) batch.append(t);
    CHECK(batch.count==5 && batch.first_us==150000 && batch.last_us==350000 && batch.max_gap_us==50000);
    CHECK(avoid.renew(batch,64));
    CHECK(avoid.last_input_us()==350000 && avoid.active());
    CHECK(avoid.update(350001,{range(900,350),{},{}},false,350000)==Action::Forward);
    // Late observation after the snapshot must neither drive on stale input
    // nor latch before a queued heartbeat has had a chance to be consumed.
    CHECK(avoid.update(600000,{range(900,600),{},{}},false,600000,{},motion::kDefaultClearanceMm,599999)==Action::Neutral);
    CHECK(avoid.active());
    CHECK(avoid.update(600000,{range(900,600),{},{}},false,600000)==Action::Neutral);
    CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::ReceiveAge);
    CHECK(!avoid.renew(600001,64));
    avoid.cancel();
    CHECK(avoid.renew(100000,64));
    batch={};batch.append(349999);batch.append(400000);
    CHECK(avoid.renew(batch,64)); // 249999 us: tolerated
    batch={};batch.append(650000);batch.append(700000);
    CHECK(!avoid.renew(batch,64)); // boundary gap exactly 250000 us
    CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::ReceiveGap);
    avoid.cancel();
    CHECK(avoid.renew(100000,64));
    batch={};batch.append(150000);batch.append(400000);batch.append(450000);
    CHECK(!avoid.renew(batch,64)); // real gap within coalesced batch
    CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::ReceiveGap);
    avoid.cancel();
    CHECK(avoid.renew(100000,64));
    batch={};batch.append(150000);batch.append(140000);
    CHECK(!avoid.renew(batch,64));
    CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::InvalidTimestamp);
    avoid.cancel();
    CHECK(avoid.renew(100000,64));
    CHECK(!avoid.renew(99999,64));
    CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::InvalidTimestamp);
    avoid.cancel();
    CHECK(avoid.renew(100000,64));
    CHECK(avoid.update(99999,{},false,99999)==Action::Neutral);
    CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::InvalidTimestamp);
    // Continuous receives are not permission to ignore independent SPI loss.
    avoid.cancel();
    CHECK(avoid.renew(100000,64));
    batch={};for(uint64_t t=150000;t<=350000;t+=50000) batch.append(t);
    CHECK(avoid.renew(batch,64));
    CHECK(avoid.update(350000,{range(900,350),{},{}},false,100000)==Action::Neutral);
    CHECK(avoid.phase()==FrontAvoidance::Phase::AckLost);

    // Independent replay of the reported 253439 us receive gap in
    // SearchSettle. This is a synthetic schedule, not a recovered wire trace.
    for (bool queued_continuously : {false,true}) {
        avoid.cancel();
        constexpr uint64_t first=1000000, last=first+253439;
        CHECK(avoid.renew(first,64));
        CHECK(avoid.update(first,{range(400,1000),{},{}},true,first)==Action::Neutral);
        CHECK(avoid.phase()==FrontAvoidance::Phase::SearchSettle);
        batch={};
        if (queued_continuously)
            for (uint64_t at=first+50000;at<last;at+=50000) batch.append(at);
        batch.append(last);
        CHECK(avoid.renew(batch,64)==queued_continuously);
        CHECK(avoid.update(last,{range(400,1253),{},{}},true,last)==Action::Neutral);
        if (queued_continuously) {
            CHECK(avoid.phase()==FrontAvoidance::Phase::SearchSettle);
            CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::None);
        } else {
            CHECK(avoid.phase()==FrontAvoidance::Phase::LeaseExpired);
            CHECK(avoid.lease_failure()==FrontAvoidance::LeaseFailure::ReceiveGap);
            CHECK(!avoid.renew(last+50000,64)); // delayed repeat cannot revive
            avoid.cancel();
            CHECK(avoid.renew(last+100000,64)); // fresh explicit hold after release
        }
    }
}

void search_requires_fresh_acquisition() {
    using motion::FrontAvoidance;
    using motion::RangeQuality;
    using motion::SearchSensors;
    using motion::UltrasonicRange;
    using motion::UltrasonicRanges;
    using simple::Action;
    FrontAvoidance avoid;
    const auto range = [](uint32_t mm, uint64_t ms) { return UltrasonicRange{mm, ms * 1000}; };
    const auto tick = [&](uint64_t ms, UltrasonicRanges ranges, UltrasonicRange rear = {}) {
        CHECK(avoid.renew(ms * 1000, 100));
        return avoid.update(ms * 1000, ranges, true, ms * 1000,
                            SearchSensors{{}, ms * 1000, (ms > 100 ? ms - 100 : 0) * 1000, ranges, rear});
    };
    const auto scan = [&](uint64_t at) {
        return UltrasonicRanges{range(350, at), range(750, at), range(850, at)};
    };
    CHECK(tick(100, scan(100)) == Action::Neutral);
    CHECK(tick(110, scan(110)) == Action::Neutral);
    CHECK(tick(210, scan(210)) == Action::Neutral);
    CHECK(tick(360, scan(359)) == Action::Neutral);
    CHECK(tick(370, scan(370)) == Action::Right);
    CHECK(avoid.phase() == FrontAvoidance::Phase::SearchStep && avoid.boost_allowed());
    auto near_corner = scan(375);
    near_corner[1] = range(200, 375);
    CHECK(tick(375, near_corner) == Action::Right); // opposite near does not cut
    near_corner[2] = range(500, 376);
    CHECK(tick(376, near_corner) == Action::Neutral);
    CHECK(tick(380, scan(380)) == Action::Neutral);
    CHECK(tick(480, scan(480)) == Action::Neutral);
    CHECK(tick(630, scan(629)) == Action::Neutral);
    auto weak = scan(640);
    weak[1] = {0, 640000, RangeQuality::WeakSignal};
    CHECK(tick(640, weak) == Action::Left);
    CHECK(avoid.phase() == FrontAvoidance::Phase::SearchProbe && avoid.boost_allowed());

    avoid.cancel();
    const auto tight = [&](uint64_t at) {
        return UltrasonicRanges{range(150, at), range(300, at), range(300, at)};
    };
    CHECK(tick(100, tight(100), range(900, 100)) == Action::Neutral);
    CHECK(tick(110, tight(110), range(900, 110)) == Action::Neutral);
    CHECK(tick(210, tight(210), range(900, 210)) == Action::Neutral);
    CHECK(tick(360, tight(360), range(900, 359)) == Action::Neutral); // Pre-scan rear sample.
    CHECK(tick(365, tight(365), range(600, 365)) == Action::Neutral); // Exactly the reverse limit.
    CHECK(tick(370, tight(370), range(900, 370)) == Action::Backward);
    CHECK(avoid.phase() == FrontAvoidance::Phase::SearchReverse && avoid.boost_allowed());
    CHECK(tick(375, tight(375), {900, 375000, RangeQuality::WeakSignal}) == Action::Backward);
    CHECK(tick(380, tight(380), range(600, 380)) == Action::Neutral);
    CHECK(avoid.phase() == FrontAvoidance::Phase::SearchBlocked && avoid.blocked_ranges() == motion::Rear);

    // All unusable front observations permit travel after the stopped survey.
    for (auto quality : {RangeQuality::NoEcho, RangeQuality::WeakSignal, RangeQuality::Unavailable}) {
        avoid.cancel();
        CHECK(tick(100, tight(100)) == Action::Neutral);
        auto missing = tight(110);
        missing[0] = {0, 110000, quality};
        CHECK(tick(110, missing) == Action::Neutral);
        CHECK(tick(210, missing) == Action::Neutral);
        CHECK(tick(360, missing) == Action::Neutral);
        missing = tight(370);
        missing[0] = {0, 359000, quality};
        CHECK(tick(370, missing) == Action::Neutral); // acquired before scan
        missing[0].at_us = 375000;
        CHECK(tick(375, missing) == Action::Forward);
    }

    // Missing/stale publication waits for the bounded survey, not forever.
    for (auto fault : {UltrasonicRange{}, range(150, 110)}) {
        for (unsigned sensor = 0; sensor < 4; ++sensor) {
            avoid.cancel();
            const auto poll = [&](uint64_t at) {
                auto readings = tight(at);
                auto rear = range(600, at);
                if (sensor < 3) readings[sensor] = fault;
                else rear = fault;
                // Front must first trigger a stopped recovery.
                if (sensor == 1 || sensor == 2) {
                    readings[0] = range(350, at);
                    readings[3-sensor] = range(900, at);
                }
                return tick(at, readings, rear);
            };
            CHECK(tick(100, tight(100), range(600, 100)) == Action::Neutral);
            for (auto at : {110, 210}) CHECK(poll(at) == Action::Neutral);
            if (sensor == 3) {
                if (fault.at_us) {
                    CHECK(poll(360) == Action::Neutral); // exactly 250 ms is usable
                    CHECK(poll(361) == Action::Backward);
                } else CHECK(poll(360) == Action::Backward);
            } else {
                for (auto at : {360, 460, 560}) CHECK(poll(at) == Action::Neutral);
                CHECK(poll(610) == (sensor == 0 ? Action::Forward : sensor == 1 ? Action::Right : Action::Left));
            }
        }
    }

    for (auto quality : {RangeQuality::NoEcho, RangeQuality::WeakSignal, RangeQuality::Unavailable}) {
        for (unsigned sensor : {1U, 2U, 3U}) {
            avoid.cancel();
            const auto poll = [&](uint64_t at) {
                auto readings = tight(at);
                UltrasonicRange rear = range(600, at);
                if (sensor < 3) {
                    readings[0] = range(350, at);
                    readings[sensor] = {150, at*1000, quality};
                    readings[3-sensor] = range(900, at);
                } else rear = {150, at*1000, quality};
                return tick(at, readings, rear);
            };
            CHECK(tick(100, tight(100), range(600, 100)) == Action::Neutral);
            CHECK(poll(110) == Action::Neutral);
            CHECK(poll(210) == Action::Neutral);
            const auto expected = sensor == 1 ? Action::Right : sensor == 2 ? Action::Left : Action::Backward;
            CHECK(poll(360) == expected);
            CHECK(poll(365) == expected);
            auto near = tight(370);
            near[0] = range(350, 370);
            CHECK(tick(370, near, range(600, 370)) == Action::Neutral);
        }
    }

    // A previously measured turn side can lose its sample during a step.
    // A valid close observation from the OTHER side must not cut the turn.
    for (auto quality : {RangeQuality::NoEcho, RangeQuality::WeakSignal, RangeQuality::Unavailable}) {
        for (unsigned side : {1U, 2U}) {
            avoid.cancel();
            const auto clear_side = [&](uint64_t at) {
                auto readings = tight(at);
                readings[0] = range(350, at);
                readings[side] = range(900, at);
                readings[3-side] = range(800, at);
                return readings;
            };
            for (auto at : {100, 110, 210}) CHECK(tick(at, clear_side(at), range(600, at)) == Action::Neutral);
            const auto turn = side == 1 ? Action::Left : Action::Right;
            CHECK(tick(360, clear_side(360), range(600, 360)) == turn);
            auto failed_side = clear_side(365);
            failed_side[side] = {150, 365000, quality};
            CHECK(tick(365, failed_side, range(600, 365)) == turn);
            failed_side[3-side] = range(500, 370);
            CHECK(tick(370, failed_side, range(600, 370)) == turn);
            failed_side[side] = range(500, 375);
            CHECK(tick(375, failed_side, range(600, 375)) == Action::Neutral);
        }
    }
}

void recovery_reverse_startup() {
    using namespace simple;
    using namespace motion;
    using Phase = FrontAvoidance::Phase;
    CHECK(reflex_timing::reverse_duration_us(500,500)==120000);
    CHECK(reflex_timing::reverse_duration_us(400,500)==163333);
    CHECK(reflex_timing::reverse_duration_us(300,500)==206666);
    CHECK(reflex_timing::reverse_duration_us(200,500)==250000);
    CHECK(reflex_timing::reverse_duration_us(1,500)==250000);
    CHECK(reflex_timing::reverse_duration_us(900,500)==120000);
    // Verify the nearest of all three current samples sets the latched
    // deadline, and changes during the pulse cannot extend it.
    for (uint16_t clearance : {300,400,500,600,700}) {
        for (unsigned side : {0U,1U,2U}) {
            for (uint32_t nearest : {100U,200U,250U,300U}) {
                FrontAvoidance avoid;
                const auto duration=reflex_timing::reverse_duration_us(nearest,clearance);
                const auto tick = [&](uint64_t now, bool close_side, uint32_t rear=900) {
                    UltrasonicRanges ranges{{{clearance,now},{clearance,now},{clearance,now}}};
                    if (close_side) ranges[side].mm=nearest;
                    const UltrasonicRange back{rear,now};
                    CHECK(avoid.renew(now,64));
                    return avoid.update(now,ranges,true,now,
                        SearchSensors{back,now,now-100000,ranges,back},clearance);
                };
                for (uint64_t at : {1000000ULL,1010000ULL,1110000ULL}) CHECK(tick(at,true)==Action::Neutral);
                CHECK(tick(1260000,true)==Action::Backward);
                CHECK(tick(1260000+duration-1,false)==Action::Backward);
                CHECK(tick(1260000+duration,false)==Action::Neutral);
            }
        }
    }
    for (uint8_t speed : {64,82,100}) {
        for (unsigned abort : {0U,1U,2U,3U}) {
            FrontAvoidance avoid;
            Control c(1,{true,140,150});
            const auto tick = [&](uint64_t ms, uint32_t rear=0) {
                const auto now=ms*1000;
                UltrasonicRanges r{{{400,now},{400,now},{400,now}}};
                const UltrasonicRange back{rear,now};
                CHECK(avoid.renew(now,speed));
                links(c,ms);
                const auto a=avoid.update(now,r,!c.driver_enabled(),now,
                                          SearchSensors{back,now,now-100000,r,back});
                CHECK(c.manual(a,avoid.duty(),ms,avoid.boost_allowed()));c.tick(ms);
                const auto s=c.state();SpiCommand decoded{};
                CHECK(decode_spi_command(encode_spi_command({uint16_t(ms),s.left,s.right}),decoded));
                CHECK(decoded.left==s.left && decoded.right==s.right);
                return a;
            };
            for (auto ms : {100,110,210}) CHECK(tick(ms)==Action::Neutral);
            CHECK(tick(360)==Action::Backward && avoid.phase()==Phase::SearchReverse);
            CHECK(c.driver_enabled() && c.state().reason==Reason::Waking && !c.state().left && !c.state().right);
            if (abort==1) { // Scheduler misses entire pulse: no late PWM.
                CHECK(tick(525)==Action::Neutral);
            } else if (abort==2) { // STOP before the first nonzero command.
                avoid.cancel();c.stop();c.tick(365);CHECK(!avoid.active());
            } else {
                CHECK(tick(365)==Action::Backward);
                const auto peak=std::min(1350,int(std::round(primitive_effort(Action::Forward,speed).left*1.4)));
                CHECK(c.state().left==-peak && c.state().right==-peak);
                if (abort==3) {
                    CHECK(tick(370,600)==Action::Neutral && avoid.phase()==Phase::SearchBlocked);
                } else {
                    CHECK(tick(410)==Action::Backward && c.state().left<0 && c.state().left==c.state().right);
                    CHECK(tick(523)==Action::Backward && c.state().left<0 && c.state().left==c.state().right);
                    CHECK(tick(525)==Action::Neutral);
                }
            }
            CHECK(!c.driver_enabled() && !c.state().left && !c.state().right);
        }
        // A direct sign change outside the settled search still has the full
        // 40 ms last-nonzero guard; boost starts only after wake completes.
        Control c(1,{true,140,150});links(c,100);
        CHECK(c.manual(Action::Right,speed,100,false));c.tick(100);c.tick(101);
        CHECK(c.state().left>0 && c.state().right<0);
        CHECK(c.manual(Action::Backward,speed,102));c.tick(102);
        CHECK(!c.driver_enabled() && c.state().reason==Reason::Reversing);
        c.tick(140);CHECK(!c.driver_enabled() && !c.state().left && !c.state().right);
        c.tick(141);CHECK(c.driver_enabled() && !c.state().left && !c.state().right);
        c.tick(142);CHECK(c.state().left<0 && c.state().left==c.state().right);
        c.stop();CHECK(!c.driver_enabled() && !c.state().left && !c.state().right);
    }
    std::puts("PASS reverse startup: 12 recovery/abort cases and 3 direct reversal guards");
}

void recovery_spin_startup() {
    using namespace simple;
    using namespace motion;
    using Phase = FrontAvoidance::Phase;
    unsigned cases=0;
    // All front-release candidates during a spin must wait for the fixed
    // pulse and a stopped survey. A fresh 549 mm at the survey is NOT 550 mm.
    for (auto turn : {Action::Left, Action::Right}) for (uint8_t speed : {64,82,100})
        for (unsigned transient : {0U,1U,2U,3U}) for (uint32_t surveyed : {0U,500U,549U,550U}) {
            FrontAvoidance a;
            Control c(1,{true,140,150});
            const auto readings=[&](uint64_t ms,uint32_t mm=400) -> UltrasonicRanges {
                return {{{mm,ms*1000},{turn==Action::Left?900U:700U,ms*1000},
                         {turn==Action::Right?900U:700U,ms*1000}}};
            };
            const auto tick=[&](uint64_t ms, UltrasonicRanges r) {
                const auto now=ms*1000;
                const UltrasonicRange rear{600,now};
                CHECK(a.renew(now,speed));links(c,ms);
                const auto action=a.update(now,r,!c.driver_enabled(),now,
                                           SearchSensors{rear,now,now-100000,r,rear});
                CHECK(c.manual(action,a.duty(),ms,a.boost_allowed()));c.tick(ms);
                return action;
            };
            for (auto ms : {1000,1010,1110}) CHECK(tick(ms,readings(ms))==Action::Neutral);
            CHECK(tick(1260,readings(1260))==turn && a.phase()==Phase::SearchStep);
            CHECK(c.driver_enabled() && !c.state().left && !c.state().right);
            CHECK(tick(1265,readings(1265))==turn);
            const int peak=std::min(1350,int(std::round(primitive_effort(Action::Forward,speed).left*1.4)));
            CHECK(c.state().left==(turn==Action::Left?-peak:peak) && c.state().right==-c.state().left);
            for (auto ms : {1270,1360,1459}) {
                auto r=readings(ms,transient==0?550:transient==1?501:0);
                if(transient==2) r[0].quality=RangeQuality::NoEcho;
                if(transient==3) r[0]={20,uint64_t(ms)*1000-250001,RangeQuality::Measured};
                CHECK(tick(ms,r)==turn && c.state().left*c.state().right<0);
            }
            CHECK(tick(1460,readings(1460,900))==Action::Neutral && a.phase()==Phase::SearchSettle);
            CHECK(!c.driver_enabled() && !c.state().left && !c.state().right);
            for(auto ms : {1465,1565,1665}) CHECK(tick(ms,readings(ms,900))==Action::Neutral);
            auto before=readings(1715,900);before[0].at_us=1714999;
            CHECK(tick(1715,before)==Action::Neutral); // not a post-settle acquisition
            auto fresh=readings(1716,surveyed);
            if(!surveyed) fresh[0].quality=RangeQuality::NoEcho;
            const auto next=tick(1716,fresh);
            CHECK((next==Action::Forward)==(surveyed==0 || surveyed>=550));
            ++cases;
        }
    // Missing/stale gyro must cut the boosted turn; reacquisition cannot
    // authorize movement until zero ACK, two quiet samples and survey.
    for (auto turn : {Action::Left,Action::Right}) {
        FrontAvoidance a;
        const auto tick=[&](uint64_t now,uint64_t gyro,uint64_t quiet,bool zero) {
            UltrasonicRanges r{{{400,now},{turn==Action::Left?900U:700U,now},
                              {turn==Action::Right?900U:700U,now}}};
            UltrasonicRange rear{600,now};CHECK(a.renew(now,64));
            return a.update(now,r,zero,now,SearchSensors{rear,gyro,quiet,r,rear});
        };
        for (uint64_t at : {1000000U,1010000U,1110000U}) CHECK(tick(at,at,at-100000,true)==Action::Neutral);
        CHECK(tick(1260000,1260000,1160000,true)==turn);
        CHECK(tick(1270000,0,0,false)==Action::Neutral);
        CHECK(a.phase()==Phase::SearchSettle);
        CHECK(tick(1280000,1280000,1180000,true)==Action::Neutral);
        CHECK(tick(1380000,1380000,1280000,true)==Action::Neutral);
        ++cases;
    }
    std::printf("PASS spin startup/survey: %u cases\n",cases);
}

void recovery_directional_thresholds() {
    using motion::FrontAvoidance;
    using motion::RangeQuality;
    using motion::SearchSensors;
    using motion::UltrasonicRange;
    using motion::UltrasonicRanges;
    using simple::Action;
    using Phase = FrontAvoidance::Phase;
    constexpr uint64_t start = 1000000, survey = start + 260000, decision = survey + 250000;
    unsigned cases = 0;
    for (uint16_t limit : {300, 400, 500, 600, 700}) {
        const auto good = [](uint32_t mm, uint64_t now) { return UltrasonicRange{mm, now}; };
        const auto bad = [&](unsigned kind, uint64_t now) -> UltrasonicRange {
            if (kind == 0) return {};
            if (kind == 4) return good(20, now - 250001);
            return {20, now, static_cast<RangeQuality>(kind)};
        };
        const auto clear = [&](uint64_t now) -> UltrasonicRanges {
            return {good(limit, now), good(limit+100, now), good(limit+100, now)};
        };
        const auto tick = [&](FrontAvoidance& a, uint64_t now, UltrasonicRanges r, UltrasonicRange rear) {
            CHECK(a.renew(now, 64));
            return a.update(now, r, true, now, SearchSensors{rear, now, now-100000, r, rear}, limit);
        };
        const auto begin = [&](FrontAvoidance& a) {
            for (auto now : {start, start+10000, start+110000, survey, survey+100000, survey+200000}) {
                auto r = clear(now);
                // Keep acquisitions pre-survey so selection waits for the deadline.
                r[0].at_us = survey > now ? now : survey-1;
                CHECK(tick(a, now, r, good(limit+100, now)) == Action::Neutral);
            }
        };
        for (unsigned side : {1U, 2U}) for (unsigned kind = 0; kind < 5; ++kind) {
            const unsigned other = 3-side;
            const Action turn = side == 1 ? Action::Left : Action::Right;
            const Action opposite = side == 1 ? Action::Right : Action::Left;
            for (int offset : {-1, 0, 1}) {
                const uint32_t mm = uint32_t(int(limit)+offset);
                // Initial choice: one side unusable, other measured at the boundary.
                FrontAvoidance a; begin(a);
                auto r = clear(decision); r[side] = bad(kind, decision); r[other] = good(mm, decision);
                CHECK(tick(a, decision, r, good(limit+100, decision)) == (offset > 0 ? opposite : turn));
                CHECK(a.phase() == (offset > 0 ? Phase::SearchStep : Phase::SearchProbe));
                ++cases;
                // Active measured step, then the TURN side fails and opposite changes.
                FrontAvoidance b; begin(b);
                r = clear(decision); r[side] = good(limit+200, decision);
                CHECK(tick(b, decision, r, good(limit+100, decision)) == turn);
                r = clear(decision+5000); r[side] = bad(kind, decision+5000); r[other] = good(mm, decision+5000);
                CHECK(tick(b, decision+5000, r, good(limit+100, decision+5000)) == turn);
                ++cases;
                // Active measured step, opposite fails and the TURN side changes.
                FrontAvoidance c; begin(c);
                r = clear(decision); r[side] = good(limit+200, decision);
                CHECK(tick(c, decision, r, good(limit+100, decision)) == turn);
                r = clear(decision+5000); r[other] = bad(kind, decision+5000); r[side] = good(mm, decision+5000);
                CHECK(tick(c, decision+5000, r, good(limit+100, decision+5000)) == (offset > 0 ? turn : Action::Neutral));
                ++cases;
            }
            // Both sides unusable; probe left first and keep probing until the
            // step deadline or a usable obstacle appears on the selected side.
            FrontAvoidance a; begin(a);
            auto r = clear(decision); r[1] = bad(kind, decision); r[2] = bad(kind, decision);
            CHECK(tick(a, decision, r, good(limit+100, decision)) == Action::Left);
            CHECK(a.phase() == Phase::SearchProbe);
            r = clear(decision+1000); r[1] = bad(kind, decision+1000); r[2] = bad(kind, decision+1000);
            CHECK(tick(a, decision+1000, r, good(limit+100, decision+1000)) == Action::Left);
            // A valid near sample opposite the left probe does not cut it.
            r = clear(decision+5000); r[other] = bad(kind, decision+5000); r[side] = good(limit, decision+5000);
            CHECK(tick(a, decision+5000, r, good(limit+100, decision+5000)) == (side == 1 ? Action::Neutral : Action::Left));
            ++cases;
            // Blocked spin may still reverse if VL is unusable; valid rear limit cuts it.
            FrontAvoidance b; begin(b);
            r = clear(decision); r[side] = good(limit, decision); r[other] = good(limit, decision);
            CHECK(tick(b, decision, r, bad(kind, decision)) == Action::Backward);
            r = clear(decision+5000); r[other] = good(limit, decision+5000);
            CHECK(tick(b, decision+5000, r, good(limit+100, decision+5000)) == Action::Neutral);
            CHECK(b.phase() == Phase::SearchBlocked);
            ++cases;
        }
        // A right probe is reachable after the left probe and a new stopped
        // survey; check the same guard in that phase with the turn side absent.
        for (unsigned kind = 0; kind < 5; ++kind) {
            FrontAvoidance a; begin(a);
            const auto poll = [&](uint64_t now) {
                auto r = clear(now); r[1] = bad(kind, now); r[2] = bad(kind, now);
                if (now >= decision+455000 && now < decision+705000)
                    r[0].at_us = decision+454999; // wait for a new survey
                return tick(a, now, r, good(limit+100, now));
            };
            CHECK(poll(decision) == Action::Left);
            CHECK(poll(decision+200000) == Action::Neutral);
            for (auto delta : {205000U, 305000U, 455000U, 555000U, 655000U})
                CHECK(poll(decision+delta) == Action::Neutral);
            const auto right = decision+705000;
            CHECK(poll(right) == Action::Right);
            CHECK(a.phase() == Phase::SearchProbe);
            CHECK(poll(right+1000) == Action::Right);
            auto r = clear(right+5000); r[2] = bad(kind, right+5000); r[1] = good(limit, right+5000);
            CHECK(tick(a, right+5000, r, good(limit+100, right+5000)) == Action::Right);
            r[2] = good(limit, right+10000);
            CHECK(tick(a, right+10000, r, good(limit+100, right+10000)) == Action::Neutral);
            ++cases;
        }
        // Valid asymmetric selection, mirrored, and active direction-specific cut.
        for (unsigned side : {1U,2U}) for (int offset : {-1,0,1}) {
            FrontAvoidance a; begin(a);
            const auto turn=side==1?Action::Left:Action::Right;
            auto r=clear(decision); r[side]=good(limit+200,decision);
            r[3-side]=good(uint32_t(int(limit)+offset),decision);
            CHECK(tick(a,decision,r,good(limit+100,decision))==turn);
            r[3-side]=good(limit,decision+5000);
            CHECK(tick(a,decision+5000,r,good(limit+100,decision+5000))==turn);
            r[side]=good(limit,decision+10000);
            CHECK(tick(a,decision+10000,r,good(limit+100,decision+10000))==Action::Neutral);
            CHECK(a.active() && a.phase()==Phase::SearchSettle);
            ++cases;
        }
        // U19 is never a spin guard: both directions, measured/probe, all
        // old front boundaries, opposite and rear blocked throughout.
        for (unsigned side : {1U,2U}) for (uint32_t front : {199U,200U,201U})
            for (unsigned kind = 0; kind <= 5; ++kind) {
            FrontAvoidance a; begin(a);
            auto r = clear(decision); r[0] = good(front, decision);
            r[3-side] = good(limit,decision);
            r[side] = kind==5 ? good(limit+1,decision) : bad(kind,decision);
            const Action turn=side==1?Action::Left:Action::Right;
            CHECK(tick(a,decision,r,good(20,decision))==turn);
            CHECK(a.phase()==(kind==5?Phase::SearchStep:Phase::SearchProbe));
            for (auto delta : {5000U,10000U,15000U,199000U}) {
                const auto now=decision+delta;
                r[0]=good(delta==5000?199:delta==10000?200:201,now);
                if (delta==15000) r[0]={0,now,RangeQuality::NoEcho};
                r[side]=kind==5?good(limit+1,now):bad(kind,now);
                r[3-side]=good(20,now);
                CHECK(tick(a,now,r,good(20,now))==turn);
            }
            CHECK(tick(a,decision+200000,r,good(20,decision+200000))==Action::Neutral);
            CHECK(a.phase()==Phase::SearchSettle && a.active());
            ++cases;
        }
    }
    std::printf("PASS recovery directional threshold matrix: %u cases\n", cases);
}

void directional_guards() {
    using motion::FrontAvoidance;
    using motion::UltrasonicRanges;
    using motion::SearchSensors;
    using simple::Action;
    struct Case { Action action; uint8_t mask; };
    const Case cases[] = {
        {Action::Backward, 8}, {Action::Left, 2}, {Action::Right, 4},
        {Action::ForwardLeft, 3}, {Action::ForwardRight, 5},
        {Action::BackwardLeft, 12}, {Action::BackwardRight, 10},
        {Action::PivotLeft, 3}, {Action::PivotRight, 5},
    };
    for (const auto c : cases) {
        CHECK(motion::required_ranges(c.action) == c.mask);
        for (uint16_t threshold : {300, 400, 500, 600, 700}) {
            for (unsigned sensor = 0; sensor < 4; ++sensor) {
                for (int mode = 0; mode < 6; ++mode) {
                    const uint64_t now = 1000000;
                    const uint32_t value = mode == 0 ? 0 : mode == 1 ? threshold :
                        mode == 2 ? threshold - 1 : threshold + 1;
                    const uint64_t measured_at = mode == 4 ? now - 250001 : mode == 5 ? now + 1 : now;
                    UltrasonicRanges ranges{{{900, now}, {900, now}, {900, now}}};
                    SearchSensors search{{900, now}, now, now - 100000};
                    if (sensor < 3) ranges[sensor] = {value, measured_at};
                    else search.rear = {value, measured_at};
                    FrontAvoidance avoid;
                    CHECK(avoid.renew(now, 64, c.action));
                    const bool blocked = (c.mask & (1U << sensor)) && (mode == 1 || mode == 2);
                    const auto result = avoid.update(now, ranges, true, now, search, threshold);
                    CHECK(result == (blocked ? Action::Neutral : c.action));
                    CHECK(avoid.blocked_ranges() == (blocked ? 1U << sensor : 0));
                    if (blocked) {
                        CHECK(avoid.active() && avoid.phase() == FrontAvoidance::Phase::GuardBlocked);
                        CHECK(avoid.renew(now + 50000, 64, c.action));
                        if (sensor < 3) ranges[sensor] = {uint32_t(threshold+1), now+50000};
                        else search.rear = {uint32_t(threshold+1), now+50000};
                        CHECK(avoid.update(now+50000,ranges,true,now+50000,search,threshold)==c.action);
                        CHECK(!avoid.blocked_ranges());
                    }
                }
            }
        }
    }
}

void rear_vl_failure_policy() {
    using motion::FrontAvoidance;
    using motion::SearchSensors;
    using motion::UltrasonicRanges;
    using simple::Action;
    constexpr uint64_t now = 1000000;
    const UltrasonicRanges clear{{{1000, now}, {1000, now}, {1000, now}}};
    for (uint16_t threshold : {300, 400, 500, 600, 700}) {
        for (int status : {-6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 255}) {
            for (Action action : {Action::Backward, Action::BackwardLeft, Action::BackwardRight}) {
                FrontAvoidance guard;
                CHECK(guard.renew(now, 45, action));
                SearchSensors search{motion::guard_sample(0, now, status == 0, now), now, 0};
                CHECK(guard.update(now, clear, true, now, search, threshold) == action);
                // An actual close measurement immediately stops a moving command.
                search.rear = motion::guard_sample(threshold, now + 1, true, now + 1);
                CHECK(guard.update(now + 1, clear, false, now + 1, search, threshold) == Action::Neutral);
                CHECK(guard.blocked_ranges() & motion::Rear);
            }
            FrontAvoidance stale;
            CHECK(stale.renew(now, 45, Action::Backward));
            SearchSensors old{motion::guard_sample(threshold, now - 250001, true, now), now, 0};
            CHECK(stale.update(now, clear, true, now, old, threshold) == Action::Backward);
            for (const auto invalid : {motion::guard_sample(threshold, now, false, now),
                                       motion::guard_sample(threshold, 0, true, now)}) {
                CHECK(invalid.mm==0 && invalid.at_us==0 && invalid.quality==motion::RangeQuality::Unavailable);
            }
        }
        const auto future=motion::guard_sample(threshold, now + 1, true, now);
        CHECK(future.mm==0 && future.at_us==0 && future.quality==motion::RangeQuality::Unavailable);
    }
}

void sonar_no_echo_policy() {
    using motion::FrontAvoidance;
    using motion::SearchSensors;
    using motion::UltrasonicRanges;
    using simple::Action;
    constexpr uint64_t now = 1000000;
    CHECK(std::strcmp(motion::ultrasonic_timeout_status(false), "no_echo") == 0);
    CHECK(std::strcmp(motion::ultrasonic_timeout_status(true), "out_of_range") == 0);
    CHECK(motion::ultrasonic_distance_class(19) == motion::EchoDistance::TooClose);
    CHECK(motion::ultrasonic_distance_class(20) == motion::EchoDistance::InRange);
    CHECK(motion::ultrasonic_distance_class(4000) == motion::EchoDistance::InRange);
    CHECK(motion::ultrasonic_distance_class(4001) == motion::EchoDistance::TooFar);
    for (uint16_t threshold : {300, 400, 500, 600, 700}) {
        const auto no_echo = motion::guard_sample(0, now, false, now);
        for (const auto invalid : {no_echo, motion::guard_sample(0, 0, false, now),
                                   motion::guard_sample(0, now, true, now)}) {
            CHECK(invalid.mm==0 && invalid.at_us==0 && invalid.quality==motion::RangeQuality::Unavailable);
        }
        const auto valid=motion::guard_sample(threshold, now, true, now);
        CHECK(valid.mm==threshold && valid.at_us==now && valid.quality==motion::RangeQuality::Measured);
        const UltrasonicRanges clear{{no_echo, no_echo, no_echo}};
        for (Action action : {Action::Forward, Action::Left, Action::Right,
                              Action::ForwardLeft, Action::ForwardRight}) {
            FrontAvoidance guard;
            CHECK(guard.renew(now, 45, action));
            CHECK(guard.update(now, clear, true, now, SearchSensors{}, threshold) == action);
            auto blocked = clear;
            blocked[action == Action::Forward || action == Action::ForwardLeft ||
                    action == Action::ForwardRight ? 0 : action == Action::Left ? 1 : 2] =
                motion::guard_sample(threshold, now + 1, true, now + 1);
            CHECK(guard.update(now + 1, blocked, false, now + 1, SearchSensors{}, threshold) == Action::Neutral);
        }
        FrontAvoidance stale;
        CHECK(stale.renew(now, 45, Action::Forward));
        auto old = clear;
        old[0] = motion::guard_sample(threshold, now - 250001, true, now);
        CHECK(stale.update(now, old, true, now, SearchSensors{}, threshold) == Action::Forward);
    }
}

void sensor_action_matrix() {
    using motion::FrontAvoidance;
    using motion::SearchSensors;
    using motion::UltrasonicRange;
    using motion::UltrasonicRanges;
    using simple::Action;
    constexpr uint64_t now = 1000000;
    constexpr Action actions[] = {Action::Forward, Action::Backward, Action::Left, Action::Right,
        Action::ForwardLeft, Action::ForwardRight, Action::BackwardLeft, Action::BackwardRight};
    // Each of front/left/right/rear has four states: missing, below, equal, above.
    // 5 thresholds * 8 actions * 4^4 combinations = 10,240 initial cases.
    unsigned cases = 0, transitions = 0;
    for (uint16_t threshold : {300, 400, 500, 600, 700}) {
        for (Action action : actions) {
            for (unsigned encoded = 0; encoded < 256; ++encoded) {
                UltrasonicRange samples[4];
                unsigned encoded_states = encoded;
                bool blocked = false;
                for (unsigned i = 0; i < 4; ++i) {
                    const unsigned state = encoded_states % 4;
                    encoded_states /= 4;
                    const bool valid = state != 0;
                    const uint32_t distance = state == 1 ? threshold - 1 : state == 2 ? threshold : threshold + 100;
                    samples[i] = motion::guard_sample(distance, now, valid, now);
                    if ((motion::required_ranges(action) & (1U << i)) && valid && distance <= threshold)
                        blocked = true;
                }
                UltrasonicRanges ranges{{samples[0], samples[1], samples[2]}};
                SearchSensors search{samples[3], now, now - 100000};
                FrontAvoidance guard;
                CHECK(guard.renew(now, 45, action));
                CHECK(guard.update(now, ranges, true, now, search, threshold) ==
                      (blocked ? Action::Neutral : action));
                ++cases;
                if (!blocked) {
                    for (unsigned i = 0; i < 4; ++i) {
                        if (!(motion::required_ranges(action) & (1U << i))) continue;
                        FrontAvoidance moving;
                        CHECK(moving.renew(now, 45, action));
                        CHECK(moving.update(now, ranges, true, now, search, threshold) == action);
                        auto changed = ranges;
                        auto changed_search = search;
                        const auto close = motion::guard_sample(threshold, now + 1, true, now + 1);
                        if (i < 3) changed[i] = close; else changed_search.rear = close;
                        CHECK(moving.update(now + 1, changed, false, now + 1, changed_search, threshold) == Action::Neutral);
                        ++transitions;
                    }
                }
            }
        }
    }
    CHECK(cases == 10240);
    CHECK(transitions > 0);
    std::printf("PASS sensor matrix: %u initial cases, %u near-obstacle transitions\n", cases, transitions);

    // Use the same raw-to-guard conversion as Runtime. Keep a close raw
    // distance in fault cases to detect accidentally treating it as valid.
    using motion::RangeQuality;
    unsigned quality_cases = 0;
    for (uint16_t threshold : {300, 400, 500, 600, 700}) {
        for (Action action : {Action::Forward, Action::Backward, Action::Left, Action::Right,
                              Action::ForwardLeft, Action::ForwardRight, Action::BackwardLeft,
                              Action::BackwardRight, Action::PivotLeft, Action::PivotRight}) {
            for (unsigned sensor = 0; sensor < 4; ++sensor) {
                for (auto raw : {UltrasonicRange{}, UltrasonicRange{threshold, now, RangeQuality::NoEcho},
                                 UltrasonicRange{threshold, now, RangeQuality::WeakSignal},
                                 UltrasonicRange{threshold, now, RangeQuality::Unavailable},
                                 UltrasonicRange{threshold, now-250001}, UltrasonicRange{threshold, now-250000},
                                 UltrasonicRange{threshold, now-249999}}) {
                    UltrasonicRanges ranges{{{900, now}, {900, now}, {900, now}}};
                    SearchSensors search{{900, now}, now, now-100000};
                    const auto guard_range = motion::guard_sample(raw.mm, int64_t(raw.at_us),
                        raw.quality == RangeQuality::Measured, now);
                    if (!raw.mm || !raw.at_us || raw.quality!=RangeQuality::Measured || now-raw.at_us>250000)
                        CHECK(guard_range.mm==0 && guard_range.at_us==0 && guard_range.quality==RangeQuality::Unavailable);
                    else
                        CHECK(guard_range.mm==raw.mm && guard_range.at_us==raw.at_us && guard_range.quality==RangeQuality::Measured);
                    if (sensor < 3) ranges[sensor] = guard_range; else search.rear = guard_range;
                    const bool blocked = (motion::required_ranges(action) & (1U << sensor)) &&
                        raw.quality == RangeQuality::Measured && raw.mm && raw.at_us && now-raw.at_us <= 250000;
                    FrontAvoidance guard;
                    CHECK(guard.renew(now, 45, action));
                    CHECK(guard.update(now, ranges, true, now, search, threshold) ==
                          (blocked ? Action::Neutral : action));
                    ++quality_cases;
                }
            }
        }
    }
    std::printf("PASS quality/age matrix: %u cases\n", quality_cases);
}

void continuous_manual_hold() {
    using namespace motion;
    using simple::Action;
    using Phase = FrontAvoidance::Phase;
    constexpr uint64_t start=1000000, interval=50000;
    FrontAvoidance avoid;
    const auto tick = [&](uint64_t at, uint32_t front, uint32_t left, uint32_t right,
                          uint32_t rear, Action intent=Action::Forward, bool gyro=true,
                          bool ack=true, bool quiet_pair=true) {
        const UltrasonicRanges r{{{front,at},{left,at},{right,at}}};
        const UltrasonicRange back{rear,at};
        CHECK(avoid.renew(at,64,intent));
        return avoid.update(at,r,true,ack?at:at-50000,
                            SearchSensors{back,gyro?at:0,gyro&&quiet_pair?at-100000:0,r,back});
    };
    uint64_t at=start;
    for (;at<start+6000000;at+=interval)
        CHECK(tick(at,400,400,400,600)==Action::Neutral);
    CHECK(avoid.phase()==Phase::SearchTimeout && avoid.active() && !avoid.needs_release());
    CHECK(tick(at,900,400,400,600)==Action::Forward); // same hold, no repress

    // An opportunity after the old 3s limit still gets a bounded pulse.
    avoid.cancel();
    for (at=start;at<start+5000000;at+=interval)
        CHECK(tick(at,400,400,400,600)==Action::Neutral);
    CHECK(tick(at,400,900,400,600)==Action::Left);
    unsigned turns=1, reverses=0;
    auto prior=Action::Left;
    for (at+=interval;at<start+14000000;at+=interval) {
        const auto a=tick(at,400,900,at>=start+10000000?800:400,600);
        if (a!=prior) { if (a==Action::Left||a==Action::Right) ++turns; if (a==Action::Backward) ++reverses; }
        prior=a;
    }
    CHECK(turns==2 && reverses==0 && prior==Action::Neutral && avoid.active());
    CHECK(tick(at,900,900,800,600)==Action::Forward);

    // Reopen a previously tried side on corroborated change, never from
    // repeated ticks of one acquisition or a short no-echo transient.
    unsigned cycle_failures=0;
    for (unsigned side : {1U,2U}) {
        avoid.cancel();
        unsigned moves=0; Action previous=Action::Neutral;
        const auto intended=side==1?Action::Left:Action::Right;
        const auto poll = [&](uint64_t now, uint32_t mm, uint64_t stamp, bool valid=true) {
            UltrasonicRanges r{{{400,now},{400,now},{400,now}}};
            r[side]={mm,stamp,valid?RangeQuality::Measured:RangeQuality::NoEcho};
            const UltrasonicRange rear{600,now};
            CHECK(avoid.renew(now,64));
            const auto out=avoid.update(now,r,true,now,SearchSensors{rear,now,now-100000,r,rear});
            if (out!=Action::Neutral && out!=previous) { CHECK(out==intended); ++moves; }
            previous=out;
            return out;
        };
        for (at=start;at<start+5000000;at+=interval) poll(at,900,at);
        CHECK(moves==1 && avoid.phase()==Phase::SearchTimeout);
        const auto stamp=at;
        for (;at<stamp+200000;at+=interval) CHECK(poll(at,1100,stamp)==Action::Neutral);
        CHECK(poll(at,900,at)==Action::Neutral); at+=interval;
        for (unsigned i=0;i<2;++i,at+=interval) CHECK(poll(at,0,at,false)==Action::Neutral);
        CHECK(moves==1);
        // Each half-cycle needs distinct acquisitions spanning 100 ms.
        for (unsigned i=0;i<3;++i,at+=interval) CHECK(poll(at,400,at)==Action::Neutral);
        for (unsigned i=0;i<2;++i,at+=interval) CHECK(poll(at,900,at)==Action::Neutral);
        CHECK(poll(at,900,at)==intended); at+=interval;
        const auto settled=at+4000000;
        for (;at<settled;at+=interval) poll(at,900,at);
        CHECK(moves==2 && previous==Action::Neutral && avoid.active());
        // A third real opening during the SAME physical hold must not be
        // permanently locked out by the previous retry.
        for (unsigned cycle=0;cycle<4;++cycle) {
            const auto expected=2+cycle;
            // No closure from transient noise, cached timestamps, invalid
            // samples or a large but still-open change after consumption.
            for (unsigned i=0;i<20;++i,at+=interval)
                CHECK(poll(at,i%2?900:400,at)==Action::Neutral);
            const auto cached=at;
            for (unsigned i=0;i<4;++i,at+=interval) CHECK(poll(at,400,cached)==Action::Neutral);
            for (unsigned i=0;i<8;++i,at+=interval) CHECK(poll(at,0,at,false)==Action::Neutral);
            for (unsigned i=0;i<8;++i,at+=interval) CHECK(poll(at,1400,at)==Action::Neutral);
            CHECK(moves==expected);
            // Real closure, then an intermediate hysteresis band and a
            // cached opening: neither can spend the new cycle.
            const auto closed_until=at+1000000;
            for (;at<closed_until;at+=interval) CHECK(poll(at,400,at)==Action::Neutral);
            for (unsigned i=0;i<8;++i,at+=interval) CHECK(poll(at,649,at)==Action::Neutral);
            const auto cached_open=at;
            for (unsigned i=0;i<4;++i,at+=interval) CHECK(poll(at,900,cached_open)==Action::Neutral);
            CHECK(moves==expected);
            const auto open_until=at+4000000;
            for (;at<open_until;at+=interval) poll(at,900,at);
            cycle_failures += !(moves==expected+1 && previous==Action::Neutral && avoid.active());
        }
        std::printf("cycle side=%u moves=%u expected=6\n",side,moves);
    }
    CHECK(cycle_failures==0);

    // A measured side that becomes no-echo can receive one bounded probe.
    // Cached samples, a transient and continued no-echo cannot repeat it.
    for (unsigned side : {1U,2U}) {
        avoid.cancel();
        unsigned moves=0; Action previous=Action::Neutral;
        const auto intended=side==1?Action::Left:Action::Right;
        const auto poll = [&](uint64_t now, uint32_t mm, uint64_t stamp, RangeQuality quality) {
            UltrasonicRanges r{{{400,now},{400,now},{400,now}}};
            r[side]={mm,stamp,quality};
            const UltrasonicRange rear{600,now};
            CHECK(avoid.renew(now,64));
            const auto out=avoid.update(now,r,true,now,SearchSensors{rear,now,now-100000,r,rear});
            if (out!=Action::Neutral && out!=previous) { CHECK(out==intended); ++moves; }
            previous=out;
            return out;
        };
        for (at=start;at<start+5000000;at+=interval) poll(at,900,at,RangeQuality::Measured);
        CHECK(moves==1 && previous==Action::Neutral);
        const auto cached=at;
        for (unsigned i=0;i<5;++i,at+=interval) CHECK(poll(at,0,cached,RangeQuality::NoEcho)==Action::Neutral);
        CHECK(moves==1);
        CHECK(poll(at,900,at,RangeQuality::Measured)==Action::Neutral); at+=interval;
        for (unsigned i=0;i<2;++i,at+=interval) CHECK(poll(at,0,at,RangeQuality::NoEcho)==Action::Neutral);
        CHECK(poll(at,900,at,RangeQuality::Measured)==Action::Neutral); at+=interval;
        const auto end=at+5000000;
        for (;at<end;at+=interval) poll(at,0,at,RangeQuality::NoEcho);
        CHECK(moves==2 && previous==Action::Neutral);
        avoid.cancel();
        CHECK(avoid.update(at,{},true,at)==Action::Neutral);
    }

    // Rear uses the same repeatable cycle, but only a confirmed near/clear
    // pair (<=600, >=750 at the default setting), never a relative increase.
    for (bool initial_missing : {false,true}) {
        avoid.cancel();
        unsigned moves=0; Action previous=Action::Neutral;
        const auto rear_poll = [&](uint64_t now, uint32_t mm, uint64_t stamp, RangeQuality quality) {
            const UltrasonicRanges r{{{400,now},{400,now},{400,now}}};
            const UltrasonicRange rear{mm,stamp,quality};
            CHECK(avoid.renew(now,64));
            const auto out=avoid.update(now,r,true,now,SearchSensors{rear,now,now-100000,r,rear});
            if (out!=Action::Neutral && out!=previous) { CHECK(out==Action::Backward); ++moves; }
            previous=out;
            return out;
        };
        for (at=start;at<start+5000000;at+=interval)
            rear_poll(at,initial_missing?0:900,at,initial_missing?RangeQuality::NoEcho:RangeQuality::Measured);
        CHECK(moves==1 && previous==Action::Neutral);
        for (unsigned cycle=0;cycle<4;++cycle) {
            for (unsigned i=0;i<20;++i,at+=interval)
                CHECK(rear_poll(at,i%2?900:600,at,RangeQuality::Measured)==Action::Neutral);
            for (auto quality : {RangeQuality::NoEcho,RangeQuality::WeakSignal,RangeQuality::Unavailable})
                for (unsigned i=0;i<8;++i,at+=interval) CHECK(rear_poll(at,0,at,quality)==Action::Neutral);
            for (unsigned i=0;i<8;++i,at+=interval) CHECK(rear_poll(at,1200,at,RangeQuality::Measured)==Action::Neutral);
            CHECK(moves==cycle+1);
            for (unsigned i=0;i<8;++i,at+=interval) CHECK(rear_poll(at,600,at,RangeQuality::Measured)==Action::Neutral);
            for (unsigned i=0;i<8;++i,at+=interval) CHECK(rear_poll(at,749,at,RangeQuality::Measured)==Action::Neutral);
            const auto cached=at;
            for (unsigned i=0;i<4;++i,at+=interval) CHECK(rear_poll(at,900,cached,RangeQuality::Measured)==Action::Neutral);
            const auto until=at+4000000;
            for (;at<until;at+=interval) rear_poll(at,900,at,RangeQuality::Measured);
            CHECK(moves==cycle+2 && previous==Action::Neutral && avoid.active());
        }
        std::printf("cycle rear initial_missing=%u moves=%u expected=5\n",unsigned(initial_missing),moves);
    }

    // Short front clear/fail-open excursions must not create a new encounter
    // and reset all turns/reverse. Sustained measured clearance may reset it.
    avoid.cancel();
    turns=0; reverses=0; prior=Action::Neutral;
    const auto count_move = [&](Action a) {
        if (a!=prior) {
            if (a==Action::Left || a==Action::Right) ++turns;
            if (a==Action::Backward) ++reverses;
        }
        prior=a;
    };
    for (at=start;at<start+8000000;at+=interval)
        count_move(tick(at,400,900,400,900));
    CHECK(turns==1 && reverses==1 && prior==Action::Neutral);
    for (unsigned excursion=0;excursion<6;++excursion) {
        for (unsigned i=0;i<3;++i,at+=interval)
            CHECK(tick(at,excursion%2?900:0,900,400,900)==Action::Forward);
        const auto until=at+4000000;
        for (;at<until;at+=interval) count_move(tick(at,400,900,400,900));
        CHECK(turns==1 && reverses==1 && prior==Action::Neutral && avoid.active());
    }
    const auto clear_until=at+1300000;
    for (;at<clear_until;at+=interval)
        CHECK(tick(at,900,900,400,900)==Action::Forward);
    const auto new_encounter_until=at+1500000;
    for (;at<new_encounter_until;at+=interval) count_move(tick(at,400,900,400,900));
    CHECK(turns>1);

    // The driver's combined intent supersedes recovery, and releasing only
    // steering restores Forward. Guard masks are recomputed each control tick.
    avoid.cancel();
    CHECK(tick(start,900,400,900,900,Action::ForwardLeft)==Action::Neutral);
    CHECK(avoid.phase()==Phase::GuardBlocked && avoid.blocked_ranges()==Left);
    CHECK(tick(start+interval,900,400,900,900,Action::ForwardRight)==Action::ForwardRight);
    CHECK(tick(start+2*interval,900,400,900,900)==Action::Forward);
    CHECK(tick(start+3*interval,400,400,900,900)==Action::Neutral);
    CHECK(avoid.phase()==Phase::SearchSettle);

    // Lost MPU forbids automatic movement/settle; recovery of two quiet
    // samples and a stopped survey can continue the same physical hold.
    avoid.cancel();
    for (at=start;at<start+5000000;at+=interval)
        CHECK(tick(at,400,900,900,600,Action::Forward,false)==Action::Neutral);
    CHECK(avoid.phase()==Phase::SearchTimeout && avoid.active());
    CHECK(tick(at,400,900,900,600,Action::Forward,true,true,false)==Action::Neutral);
    at+=100000;
    CHECK(tick(at,400,900,900,600)==Action::Left);
    CHECK(tick(at+interval,400,900,900,600,Action::Forward,false)==Action::Neutral);
    for (at+=2*interval;at<start+7000000;at+=interval)
        CHECK(tick(at,900,900,900,600,Action::Forward,false)==Action::Neutral);
    CHECK(tick(at,900,900,900,600,Action::Forward,true,true,false)==Action::Neutral);
    CHECK(tick(at+100000,900,900,900,600)==Action::Forward);

    // Parking is not an exemption from actual lease/ACK loss. Later clear
    // measurements cannot resurrect an expired hold.
    for (bool lose_ack : {false,true}) {
        avoid.cancel();
        for (at=start;at<start+5000000;at+=interval)
            CHECK(tick(at,400,400,400,600)==Action::Neutral);
        CHECK(avoid.phase()==Phase::SearchTimeout);
        if (lose_ack) CHECK(tick(at,400,400,400,600,Action::Forward,true,false)==Action::Neutral);
        else CHECK(avoid.update(at+200000,{},true,at+200000)==Action::Neutral);
        CHECK(avoid.phase()==(lose_ack?Phase::AckLost:Phase::LeaseExpired));
        CHECK(!avoid.renew(at+250000,64));
    }
    std::printf("PASS continuous Manual hold: parked resume, bounded attempts, driver priority, MPU and lease/ACK\n");
}

// Exercise the raw -> guard_sample -> update path used by Runtime, not just
// raw ranges passed directly to FrontAvoidance. Keep one uninterrupted hold.
void front_clear_evidence() {
    using namespace motion;
    using simple::Action;
    using Phase = FrontAvoidance::Phase;
    constexpr uint64_t interval=50000;
    constexpr uint16_t threshold=500;
    enum Fault { NoEcho, Weak, Unavailable, Stale, Missing, Future, Zero };
    const char* names[]={"no_echo","weak","unavailable","stale","missing","future","zero"};
    unsigned failures=0;
    for (unsigned direction : {1U,2U,3U}) {
        for (Fault fault : {NoEcho,Weak,Unavailable,Stale,Missing,Future,Zero}) {
            FrontAvoidance avoid;
            uint64_t at=1000000;
            unsigned moves=0;
            Action previous=Action::Neutral;
            const Action intended=direction==1?Action::Left:direction==2?Action::Right:Action::Backward;
            const auto step=[&](UltrasonicRange front, uint32_t opportunity) {
                UltrasonicRanges raw{{front,{400,at},{400,at}}};
                UltrasonicRange rear{600,at};
                if (direction==3) rear.mm=opportunity; else raw[direction].mm=opportunity;
                UltrasonicRanges ranges{};
                for (size_t i=0;i<ranges.size();++i)
                    ranges[i]=guard_sample(raw[i].mm,int64_t(raw[i].at_us),
                        raw[i].quality==RangeQuality::Measured,at);
                SearchSensors search{guard_sample(rear.mm,int64_t(rear.at_us),rear.mm!=0,at),
                    at,at-100000,raw,rear};
                CHECK(avoid.renew(at,64));
                const auto action=avoid.update(at,ranges,previous==Action::Neutral,at,search,threshold);
                if (action!=previous && action!=Action::Neutral && action!=Action::Forward) {
                    CHECK(action==intended);
                    ++moves;
                }
                previous=action;
                at+=interval;
                return action;
            };
            const auto run=[&](uint64_t duration,uint32_t front,uint32_t opportunity) {
                const auto end=at+duration;
                while (at<end) step({front,at},opportunity);
            };
            run(5000000,400,900);
            CHECK(moves==1 && previous==Action::Neutral && avoid.phase()==Phase::SearchTimeout);
            unsigned unwanted=0;
            for (unsigned cycle=0;cycle<2;++cycle) {
                const auto before=moves;
                const auto stale_stamp=at-250001;
                for (const auto end=at+1500000;at<end;) {
                    UltrasonicRange front{900,at};
                    switch (fault) {
                        case NoEcho: front={0,at,RangeQuality::NoEcho}; break;
                        case Weak: front.quality=RangeQuality::WeakSignal; break;
                        case Unavailable: front.quality=RangeQuality::Unavailable; break;
                        case Stale: front.at_us=stale_stamp; break;
                        case Missing: front={}; break;
                        case Future: front.at_us=at+1; break;
                        case Zero: front.mm=0; break;
                    }
                    step(front,900);
                }
                CHECK(previous==Action::Forward); // fail-open permission unchanged
                run(4000000,400,900);
                CHECK(previous==Action::Neutral && avoid.active());
                unwanted+=moves-before;
            }
            // A real closure/opening still grants exactly one new step.
            const auto before_reopen=moves;
            run(1000000,400,direction==3?600:500);
            run(4000000,400,900);
            CHECK(moves==before_reopen+1 && previous==Action::Neutral);
            // Real, sustained U19 clearance still starts a new encounter.
            const auto before_clear=moves;
            run(1500000,900,900);
            CHECK(previous==Action::Forward);
            run(4000000,400,900);
            CHECK(moves==before_clear+1 && previous==Action::Neutral);
            std::printf("front evidence direction=%u fault=%s unwanted=%u expected=0 real_reopen=1 real_clear=1\n",
                        direction,names[fault],unwanted);
            failures+=unwanted!=0;
        }
    }
    CHECK(failures==0);
}

void ultrasonic_schedule() {
    using S = motion::UltrasonicSchedule;
    CHECK(2 * S::kSlotUs > 60000);
    S schedule;
    CHECK(schedule.index() == 0);
    schedule.advance(S::Priority::Sides); CHECK(schedule.index() == 1);
    schedule.advance(S::Priority::Sides); CHECK(schedule.index() == 2);
    schedule.advance(S::Priority::Sides); CHECK(schedule.index() == 1);
    schedule.advance(S::Priority::Front); CHECK(schedule.index() == 0);
    schedule.advance(S::Priority::Front); CHECK(schedule.index() == 2);
    schedule.advance(S::Priority::Normal); CHECK(schedule.index() == 0);
    // Priority can change after every measurement. Every transition must
    // select another module so the same module has at least two slots.
    for (unsigned sequence = 0; sequence < 729; ++sequence) {
        S transitions;
        auto encoded = sequence;
        for (unsigned step = 0; step < 6; ++step) {
            const auto before = transitions.index();
            transitions.advance(static_cast<S::Priority>(encoded % 3));
            CHECK(transitions.index() != before);
            encoded /= 3;
        }
    }
    motion::FrontAvoidance guard;
    CHECK(guard.renew(1000, 64, simple::Action::Right));
    CHECK(guard.prioritizes_sides());
    guard.cancel();
    CHECK(guard.renew(2000, 64, simple::Action::ForwardRight));
    CHECK(!guard.prioritizes_sides());
}
void log_ring() {
    simple::LogRing<4> ring;simple::LogRing<4>::Record records[3];
    auto batch=ring.read(0,records,3);CHECK(batch.count==0 && batch.next==0);
    for(uint64_t i=1;i<=20;++i) ring.append(i*500,"sample");
    batch=ring.read(0,records,3);CHECK(batch.count==3 && batch.dropped==16 && batch.next==19);
    CHECK(records[0].seq==17 && records[0].ms==8500 && std::strcmp(records[0].text,"sample")==0);
    batch=ring.read(batch.next,records,3);CHECK(batch.count==1 && batch.next==20 && batch.dropped==0);
    CHECK(ring.read(20,records,3).count==0);CHECK(ring.read(UINT64_MAX,records,3).count==0);
    char large[1000];std::memset(large,'x',sizeof(large));large[999]=0;ring.append(1,large);
    batch=ring.read(20,records,3);CHECK(batch.count==1 && std::strlen(records[0].text)==255);
}
}
int main() { codec();control();primitive_codec();pid();ai_default_duration();ai_long_duration_safety();maintenance();network_policy();front_avoidance();search_requires_fresh_acquisition();recovery_reverse_startup();recovery_spin_startup();recovery_directional_thresholds();directional_guards();rear_vl_failure_policy();sonar_no_echo_policy();sensor_action_matrix();continuous_manual_hold();front_clear_evidence();ultrasonic_schedule();log_ring();std::printf("PASS native assertions=%u seed=731 SPI_random=12000 UART_frames=1024 PID=disabled_on_firmware\n",assertions); }
