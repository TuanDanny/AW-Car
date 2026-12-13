#include "simple/control.hpp"
#include "../esp/motion/main/reflex/front_avoidance.hpp"
#include "../esp/motion/main/ultrasonic_schedule.hpp"
#include "../esp/motion/main/laser_diag.hpp"
#include <cstdio>

#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C"
#endif
API void* car_create(unsigned generation) { return new simple::Control(generation); }
API void* car_create_startup(unsigned generation,unsigned gain_percent,unsigned tau_ms) {
    return new simple::Control(generation,{true,uint16_t(gain_percent),uint16_t(tau_ms)});
}
API void car_destroy(void* p) { delete static_cast<simple::Control*>(p); }
API void codec_spi_encode(unsigned seq,int left,int right,unsigned char* out) {
    const auto bytes=simple::encode_spi_command({uint16_t(seq),int16_t(left),int16_t(right)});
    for(unsigned i=0;i<32;++i) out[i]=bytes[i];
}
API int codec_spi_status(const unsigned char* in,unsigned* out) {
    simple::SpiBytes bytes{};for(unsigned i=0;i<32;++i) bytes[i]=in[i];
    simple::SpiStatus s{};if(!simple::decode_spi_status(bytes,s)) return 0;
    out[0]=s.flags;out[1]=s.applied_seq;out[2]=s.left_count;out[3]=s.right_count;
    out[4]=s.left_period_ticks;out[5]=s.right_period_ticks;out[6]=s.left_age_ticks;out[7]=s.right_age_ticks;return 1;
}
API int car_event(void* p,unsigned event,unsigned a,unsigned b,unsigned duration,unsigned generation,unsigned long long now) {
    auto& c=*static_cast<simple::Control*>(p);
    switch(event) {
        case 0:c.tick(now);return 1;
        case 1:return c.manual(simple::Action(a),uint8_t(b),now);
        case 2:c.set_mode(simple::Mode(a));return 1;
        case 3:c.stop(simple::Reason(a));return 1;
        case 4:c.disconnect();return 1;
        case 5:{simple::BrainState s{};s.flags=uint8_t(a);c.brain(s,now);return 1;}
        case 6:{simple::SpiStatus s{};s.left_count=a;s.right_count=b;c.fpga(s,now);return 1;}
        case 7:return c.ai({generation,simple::Action(a),uint8_t(b),uint16_t(duration)},now);
        case 8:c.maintenance(a!=0);return 1;
        default:return 0;
    }
}
API int car_state(void* p,char* out,unsigned capacity,unsigned long long now) {
    auto& c=*static_cast<simple::Control*>(p);const auto s=c.state();
    const auto startup=c.startup_config();
    return std::snprintf(out,capacity,"{\"mode\":\"%s\",\"generation\":%u,\"action\":\"%s\",\"speed\":%u,\"left\":%d,\"right\":%d,\"reason\":\"%s\",\"fpga_connected\":%s,\"brain_connected\":%s,\"driver\":%s,\"left_count\":%u,\"right_count\":%u,\"maintenance\":%s,\"startup\":{\"enabled\":%s,\"gain_percent\":%u,\"tau_ms\":%u}}",
        s.mode==simple::Mode::Manual?"manual":"ai",s.generation,simple::action_name(s.action),s.speed,s.left,s.right,simple::reason_name(s.reason),c.fpga_connected(now)?"true":"false",c.brain_connected(now)?"true":"false",c.driver_enabled()?"true":"false",s.left_count,s.right_count,c.maintaining()?"true":"false",
        startup.enabled?"true":"false",startup.gain_percent,startup.tau_ms);
}
API int primitive_left(unsigned action,unsigned speed) { return simple::primitive_effort(simple::Action(action),uint8_t(speed)).left; }
API int primitive_right(unsigned action,unsigned speed) { return simple::primitive_effort(simple::Action(action),uint8_t(speed)).right; }
API void* envelope_create(unsigned gain_percent,unsigned tau_ms) { return new simple::StartupEnvelope({true,uint16_t(gain_percent),uint16_t(tau_ms)}); }
API void envelope_destroy(void* p) { delete static_cast<simple::StartupEnvelope*>(p); }
API void envelope_reset(void* p) { static_cast<simple::StartupEnvelope*>(p)->reset(); }
API void envelope_sample(void* p,int left,int right,unsigned long long now,int* out) {
    const auto effort=static_cast<simple::StartupEnvelope*>(p)->apply({int16_t(left),int16_t(right)},now);
    out[0]=effort.left;out[1]=effort.right;
}

namespace {
struct AvoidanceFixture {
    motion::FrontAvoidance avoidance;
    motion::HoldBatch pending_hold;
    motion::UltrasonicSchedule schedule;
    simple::Control control{1, {true, 140, 150}};
    int previous_left{}, previous_right{}, ack_left{}, ack_right{};
    bool zero_ack{};
    bool have_tx{};
    uint16_t previous_seq{};
    uint64_t ack_at_us{};
    uint16_t clearance_mm{motion::kDefaultClearanceMm};
};
}
API void* avoid_create() { return new AvoidanceFixture; }
API void avoid_destroy(void* p) { delete static_cast<AvoidanceFixture*>(p); }
// The vehicle lab uses the SAME Control for command/status and reflex output.
// Borrowed pointer: lifetime is owned by AvoidanceFixture.
API void* avoid_control(void* p) { return &static_cast<AvoidanceFixture*>(p)->control; }
API void avoid_cancel(void* p) {
    auto& f=*static_cast<AvoidanceFixture*>(p);
    f.avoidance.cancel();f.pending_hold={};
}
API void avoid_queue_hold(void* p,uint64_t received_us) {
    static_cast<AvoidanceFixture*>(p)->pending_hold.append(received_us);
}
API void avoid_clear_hold_batch(void* p) {
    static_cast<AvoidanceFixture*>(p)->pending_hold={};
}
API void avoid_reset_schedule(void* p) { static_cast<AvoidanceFixture*>(p)->schedule = {}; }
API unsigned avoid_sensor(void* p) { return static_cast<AvoidanceFixture*>(p)->schedule.index(); }
API void avoid_next_sensor(void* p) {
    auto& fixture = *static_cast<AvoidanceFixture*>(p);
    using Priority = motion::UltrasonicSchedule::Priority;
    fixture.schedule.advance(fixture.avoidance.phase() == motion::FrontAvoidance::Phase::Forward ? Priority::Front :
        fixture.avoidance.prioritizes_sides() ? Priority::Sides : Priority::Normal);
}
API void avoid_timing(unsigned* timing) {
    timing[0] = motion::UltrasonicSchedule::kSlotUs;
    timing[1] = motion::UltrasonicSchedule::kEchoTimeoutUs;
    timing[2] = motion::kLaserPauseMs;
}
API void avoid_step_quality(void* p, uint64_t now_us, int input, bool spi_ok, const uint32_t* distance,
                    const uint64_t* stamped_us, uint64_t gyro_at_us, uint64_t prior_quiet_us,
                    unsigned requested, bool avoid_enabled, unsigned clearance_mm, int* output,
                    const uint8_t* quality, uint64_t received_us) {
    auto& f = *static_cast<AvoidanceFixture*>(p);
    auto hold=f.pending_hold;f.pending_hold={};
    const auto now_ms = now_us / 1000;
    if (motion::valid_clearance_mm(clearance_mm) && clearance_mm != f.clearance_mm) {
        f.clearance_mm = uint16_t(clearance_mm);
        f.avoidance.cancel();
        f.control.stop();
        input = -1;
    }
    const auto requested_action = simple::Action(requested);
    if (input == 0) {
        f.avoidance.cancel();
        f.control.manual(simple::Action::Neutral, 0, now_ms);
    } else if (input > 0) {
        if (!avoid_enabled) {
            f.avoidance.cancel();
            f.control.manual(requested_action, uint8_t(input), now_ms);
        } else if (f.control.fpga_connected(now_ms)) {
            if (!hold.count && !hold.invalid) hold.append(received_us);
            if (!f.avoidance.renew(hold, uint8_t(input), requested_action))
            f.control.manual(simple::Action::Neutral, 0, now_ms);
        }
    }
    if (f.avoidance.active()) {
        if (!f.control.fpga_connected(now_ms)) {
            f.avoidance.cancel();
            f.control.stop(simple::Reason::FpgaLost);
        } else {
            motion::UltrasonicRanges ranges;
            for (size_t i = 0; i < ranges.size(); ++i)
                ranges[i] = motion::guard_sample(distance[i], int64_t(stamped_us[i]), distance[i] != 0 &&
                                                  (!quality || quality[i] == 0),
                                                  f.clearance_mm, now_us);
            motion::SearchSensors search{
                motion::guard_sample(distance[3], int64_t(stamped_us[3]), distance[3] != 0 &&
                                     (!quality || quality[3] == 0),
                                     f.clearance_mm, now_us), gyro_at_us, prior_quiet_us};
            for (size_t i = 0; i < ranges.size(); ++i)
                search.observations[i] = {distance[i], stamped_us[i],
                    quality ? static_cast<motion::RangeQuality>(quality[i]) :
                    distance[i] ? motion::RangeQuality::Measured : motion::RangeQuality::NoEcho};
            search.rear_observation = {distance[3], stamped_us[3],
                quality ? static_cast<motion::RangeQuality>(quality[3]) : motion::RangeQuality::Measured};
            const auto action = f.avoidance.update(now_us, ranges, f.zero_ack, f.ack_at_us, search, f.clearance_mm);
            f.control.manual(action, f.avoidance.duty(), now_ms, f.avoidance.boost_allowed());
        }
    }
    f.control.tick(now_ms);
    const auto state = f.control.state();
    // Fault injection drops the RESPONSE, not the command transfer. The
    // response acknowledges the preceding transmitted command, not this one.
    const bool valid = spi_ok && f.have_tx;
    if (valid) {
        f.ack_at_us = now_us;
        simple::SpiStatus status{};
        status.applied_seq = f.previous_seq;
        f.control.fpga(status, now_ms);
        f.ack_left = f.previous_left;
        f.ack_right = f.previous_right;
    }
    const bool driver = f.control.driver_enabled();
    f.zero_ack = valid && !state.left && !state.right && !driver && !f.ack_left && !f.ack_right;
    f.have_tx = true;
    ++f.previous_seq;
    f.previous_left = state.left;
    f.previous_right = state.right;
    output[0] = int(f.avoidance.phase());
    output[1] = int(state.action);
    output[2] = state.left;
    output[3] = state.right;
    output[4] = driver;
    output[5] = f.ack_left;
    output[6] = f.ack_right;
}
API void avoid_step(void* p, uint64_t now_us, int input, bool spi_ok, const uint32_t* distance,
                    const uint64_t* stamped_us, uint64_t gyro_at_us, uint64_t prior_quiet_us,
                    unsigned requested, bool avoid_enabled, unsigned clearance_mm, int* output) {
    avoid_step_quality(p, now_us, input, spi_ok, distance, stamped_us, gyro_at_us,
                       prior_quiet_us, requested, avoid_enabled, clearance_mm, output, nullptr, now_us);
}
