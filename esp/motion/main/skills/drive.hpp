#pragma once
#include "skill_types.hpp"

namespace motion::skills {
class Drive {
public:
    void zero() { target_={}; integral_={}; duty_={}; }
    Wheels target() const { return target_; }
    Wheels step(Time now,double dt,Wheels desired,Wheels measured,const Calibration& c) {
        const double p=peak(desired);
        if(p>c.max_speed_mps) {desired.left*=c.max_speed_mps/p;desired.right*=c.max_speed_mps/p;}
        if (!nonzero(desired)) {zero();return {};}
        if(sign(desired.left)!=sign(target_.left))integral_.left=0;
        if(sign(desired.right)!=sign(target_.right))integral_.right=0;
        const int sl=sign(desired.left),sr=sign(desired.right);
        if ((sl&&last_l_&&sl!=last_l_&&now-at_l_<c.reverse_dead_ms)||
            (sr&&last_r_&&sr!=last_r_&&now-at_r_<c.reverse_dead_ms)) {zero();return {};}
        // Interpolate the wheel vector with one factor, rather than clipping each
        // side independently: preserves curvature at startup and the convex yaw bound.
        const Wheels diff{desired.left-target_.left,desired.right-target_.right};
        const double change=peak(diff);
        const double alpha=change>0?std::min(1.0,c.accel_mps2*dt/change):1.0;
        target_={target_.left+alpha*diff.left,target_.right+alpha*diff.right};
        const auto control=[&](double ref,double actual,double& integ) {
            if (!ref) {integ=0;return 0.0;}
            const double ff=ref/c.max_speed_mps*c.max_duty;
            if(!c.signed_dual_encoders) return ff;
            const double err=ref-actual;
            const double candidate=clamp(integ+err*c.velocity_ki*dt,-c.max_duty,c.max_duty);
            const double raw=ff+c.velocity_kp*err+candidate;
            // Never reverse a wheel just to brake; stop/coast rather than unverified active braking.
            const double lo=ref>0?0:-c.max_duty,hi=ref>0?c.max_duty:0;
            if(raw>=lo&&raw<=hi)integ=candidate;
            return clamp(ff+c.velocity_kp*err+integ,lo,hi);
        };
        duty_={control(target_.left,measured.left,integral_.left),control(target_.right,measured.right,integral_.right)};
        if(duty_.left){last_l_=sign(duty_.left);at_l_=now;} if(duty_.right){last_r_=sign(duty_.right);at_r_=now;}
        return duty_;
    }
private:
    Wheels target_{},integral_{},duty_{}; int last_l_{},last_r_{}; Time at_l_{},at_r_{};
};
} // namespace motion::skills
