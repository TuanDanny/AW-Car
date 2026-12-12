#pragma once
#include "motion_skills.hpp"

namespace motion::skills {
// V1.4 hardware review: calibration remains deliberately invalid.
// No motor owner, command API or automatic enable in this build.
// One OUT per side gives unsigned counts, not signed dual-wheel odometry.
struct ReviewStatus {
    bool calibration_ready{};
    bool ack_fresh{};
    bool zero_ack_fresh{};
    bool self_test_ok{};
    std::array<bool,4> range_valid{};
    std::array<double,4> range_m{};
    std::array<double,3> axis_deg=kUltrasonicAxisDeg;
    Status status{Status::Idle};
    Reason reason{Reason::Calibration};
};
class ReviewBridge {
public:
    explicit ReviewBridge(std::uint16_t scale):adapter_(calibration_,scale) {}
    void observe_exchange(const Exchange& exchange) {
        ack_.observe(exchange);
        adapter_.observe_exchange(exchange);
    }
    ReviewStatus sample(Micros now, const RawSensors& raw, std::uint32_t generation,
                        bool stop, bool maintenance) {
        // No authority is ever granted to the review adapter. Never route PWM.
        const Authority authority{generation,false,stop,maintenance};
        const auto measured=snapshot_from_raw(now,raw,authority,ack_.times());
        if(!checked_) {
            bool rejected=true;
            for(unsigned i=0;i<6;++i) {
                Request r{};r.kind=static_cast<Kind>(i);r.id=i+1;r.generation=generation;
                const bool started=adapter_.start(now,r,raw,authority);
                rejected=rejected&&!started&&adapter_.last_rejection()==Reason::Calibration;
            }
            checked_=true;self_test_ok_=rejected;
        }
        const auto result=adapter_.tick(now,raw,authority);
        ReviewStatus out{};
        out.calibration_ready=valid_config(calibration_);
        out.ack_fresh=fresh(measured.ack_at,milliseconds(now),calibration_.ack_age_ms);
        out.zero_ack_fresh=fresh(measured.zero_ack_at,milliseconds(now),calibration_.ack_age_ms);
        out.self_test_ok=self_test_ok_&&!result.requested_pwm.left&&!result.requested_pwm.right;
        for(std::size_t i=0;i<4;++i) {
            const auto& r=measured.range[i];
            out.range_valid[i]=r.quality==Quality::Valid&&fresh(r.at,milliseconds(now),calibration_.range_age_ms);
            if(out.range_valid[i])out.range_m[i]=r.m;
        }
        for(std::size_t i=0;i<3;++i)out.axis_deg[i]=calibration_.geometry.pose[i].yaw_rad*180/pi;
        out.status=result.skill.status;
        out.reason=adapter_.last_rejection();
        return out;
    }
private:
    const Calibration calibration_{};
    RuntimeAdapter adapter_;
    AckTracker ack_{};
    bool checked_{},self_test_ok_{};
};
} // namespace motion::skills
