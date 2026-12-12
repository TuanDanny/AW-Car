#pragma once
#include "skill_manager.hpp"
#include "pwm_bridge.hpp"

namespace motion::skills {
// Portable integration seam. The real Runtime is still the sole hardware owner.
// All raw timestamps come from the same monotonic microsecond clock. Never stamp
// an old acquisition with the time at which a dashboard or control task reads it.
using Micros = std::uint64_t;
struct RawRange {
    std::uint32_t mm{};
    Micros started_us{};
    Quality quality{Quality::Missing};
};
struct RawGyro {
    double body_yaw_dps{}; // sign/axis established by installation calibration
    Micros acquired_us{};
    Quality quality{Quality::Missing};
};
struct RawEncoders {
    std::int64_t left{},right{}; // signed, extended cumulative counts; not PWM-inferred
    Micros acquired_us{};
    Quality quality{Quality::Missing};
    bool direction_verified{};
};
struct RawSensors {
    std::array<RawRange,4> range{}; // Front, Left, Right, Rear; mounting must be verified
    RawGyro gyro{};
    RawEncoders enc{};
    Micros wall_alignment_us{};
    bool wall_parallel_left{},wall_parallel_right{};
};
struct Authority {
    std::uint32_t generation{};
    bool exclusive_skill_owner{},stop{},maintenance{};
};
// The response of this SPI transfer acknowledges the PREVIOUS transfer.
// 'response_valid' must already include frame decoding, CRC, protocol checks.
// 'driver_disabled' is a readback/verified interlock, not just an intended GPIO value.
struct Exchange {
    std::uint16_t sent_seq{};
    PwmCommand sent{};
    Micros finished_us{};
    bool transfer_ok{},response_valid{};
    std::uint16_t applied_seq{};
    bool driver_disabled{};
};
struct AckTimes { Micros ack_us{},zero_us{},zero_since_us{}; std::uint64_t epoch{}; };
class AckTracker {
public:
    explicit AckTracker(Time max_ack_age_ms=50):max_age_us_(max_ack_age_ms&&max_ack_age_ms<=1000?max_ack_age_ms*1000:1){}
    AckTimes observe(const Exchange& x) {
        // A repeated/out-of-order exchange cannot renew the watchdog or zero ACK.
        if(!x.finished_us||x.finished_us<=last_exchange_us_) {
            clear();return times_;
        }
        const bool sequential=!last_exchange_us_||x.sent_seq==static_cast<std::uint16_t>(previous_seq_+1U);
        const bool expired=(last_exchange_us_&&x.finished_us-last_exchange_us_>max_age_us_)||
            (times_.ack_us&&x.finished_us-times_.ack_us>max_age_us_);
        last_exchange_us_=x.finished_us;
        if(!sequential||expired){
            // A new timestamp alone must not renew a repeated/skipped sequence.
            clear();previous_seq_=x.sent_seq;return times_;
        }
        const bool valid=x.transfer_ok&&x.response_valid&&previous_valid_&&x.applied_seq==previous_seq_;
        // Record every observed link discontinuity, even if a later exchange
        // recovers before SkillManager ticks. A valid first response without
        // a preceding successful transfer cannot acknowledge a known command.
        if(!x.transfer_ok||!x.response_valid||(previous_valid_&&x.applied_seq!=previous_seq_))
            clear();
        if(valid) times_.ack_us=x.finished_us;
        const bool zero=!x.sent.left&&!x.sent.right;
        // A previous zero command and current zero output must both be present.
        // Clear the stop evidence on invalid ACK, nonzero output or driver enabled.
        if(valid&&previous_zero_&&zero&&x.driver_disabled){
            if(!times_.zero_us)times_.zero_since_us=x.finished_us;
            times_.zero_us=x.finished_us;
        }else{times_.zero_us=0;times_.zero_since_us=0;}
        previous_valid_=x.transfer_ok;
        previous_seq_=x.sent_seq;
        previous_zero_=zero;
        return times_;
    }
    AckTimes times() const { return times_; }
    void clear() {
        const auto next=times_.epoch+1;
        times_={};times_.epoch=next;previous_valid_=previous_zero_=false;
    }
private:
    AckTimes times_{};
    Micros max_age_us_;
    Micros last_exchange_us_{};
    std::uint16_t previous_seq_{};
    bool previous_valid_{},previous_zero_{};
};
inline Time milliseconds(Micros us){return us/1000;}
inline bool acquired(Micros at,Micros now){return at>=1000&&at<=now;}
inline Range adapt_range(Micros now,const RawRange& r){
    if(r.quality==Quality::Missing&&!r.started_us)return {};
    // A failed completed acquisition is Invalid, even if its range is zero.
    if(!acquired(r.started_us,now)||r.quality!=Quality::Valid||!r.mm)
        return {0,milliseconds(r.started_us),Quality::Invalid};
    return {double(r.mm)/1000,milliseconds(r.started_us),Quality::Valid};
}
inline Sensors snapshot_from_raw(Micros now,const RawSensors& raw,const Authority& a,AckTimes ack){
    Sensors s{};
    for(std::size_t i=0;i<s.range.size();++i)s.range[i]=adapt_range(now,raw.range[i]);
    const auto& g=raw.gyro;
    s.gyro={g.body_yaw_dps*pi/180,milliseconds(g.acquired_us),
        g.quality==Quality::Valid&&acquired(g.acquired_us,now)&&std::isfinite(g.body_yaw_dps)?Quality::Valid:
        g.quality==Quality::Missing&&!g.acquired_us?Quality::Missing:Quality::Invalid};
    const auto& e=raw.enc;
    // Single OUT / unsigned counters cannot supply signed odometry.
    if(e.direction_verified)s.enc={e.left,e.right,milliseconds(e.acquired_us),
        e.quality==Quality::Valid&&acquired(e.acquired_us,now)?Quality::Valid:
        e.quality==Quality::Missing&&!e.acquired_us?Quality::Missing:Quality::Invalid};
    else if(e.quality!=Quality::Missing||e.acquired_us)s.enc={0,0,milliseconds(e.acquired_us),Quality::Invalid};
    s.ack_at=acquired(ack.ack_us,now)?milliseconds(ack.ack_us):0;
    s.zero_ack_at=s.ack_at&&acquired(ack.zero_us,now)&&ack.zero_us<=ack.ack_us?milliseconds(ack.zero_us):0;
    s.zero_since_at=s.zero_ack_at&&acquired(ack.zero_since_us,now)&&ack.zero_since_us<=ack.zero_us?milliseconds(ack.zero_since_us):0;
    s.ack_epoch=ack.epoch;
    s.generation=a.generation;s.authorized=a.exclusive_skill_owner;s.stop=a.stop;s.maintenance=a.maintenance;
    if(acquired(raw.wall_alignment_us,now)){
        s.wall_alignment_at=milliseconds(raw.wall_alignment_us);
        s.wall_parallel_left=raw.wall_parallel_left;s.wall_parallel_right=raw.wall_parallel_right;
    }
    return s;
}
struct RuntimeResult { Output skill{}; PwmCommand requested_pwm{}; };
class RuntimeAdapter {
public:
    explicit RuntimeAdapter(Calibration c,std::uint16_t pwm_full_scale):c_(c),manager_(c),scale_(pwm_full_scale),ack_(c.ack_age_ms){}
    void observe_exchange(const Exchange& x){ack_.observe(x);}
    bool start(Micros now,const Request& request,const RawSensors& raw,const Authority& authority){
        // Invalid actuator scale must not allow a task that can never drive.
        if(!scale_||scale_>32767||!observe_clock(now))return false;
        return manager_.start(milliseconds(now),request,snapshot_from_raw(now,raw,authority,ack_.times()));
    }
    RuntimeResult tick(Micros now,const RawSensors& raw,const Authority& authority){
        if(!observe_clock(now))return {manager_.output(),{}};
        const auto s=snapshot_from_raw(now,raw,authority,ack_.times());
        const auto out=manager_.tick(milliseconds(now),s);
        return {out,to_pwm(milliseconds(now),out,s,scale_,c_.max_tick_gap_ms,c_.ack_age_ms)};
    }
    Output cancel(Micros now){return observe_clock(now)?manager_.cancel(milliseconds(now)):manager_.output();}
    const Output& output()const{return manager_.output();}
    Reason last_rejection()const{return !scale_||scale_>32767?Reason::Calibration:manager_.last_rejection();}
private:
    bool observe_clock(Micros now){
        if(now<last_now_us_){ack_.clear();manager_.clock_fault();return false;}
        last_now_us_=now;return true;
    }
    Micros last_now_us_{};
    Calibration c_;
    SkillManager manager_;
    std::uint16_t scale_;
    AckTracker ack_;
};
} // namespace motion::skills
