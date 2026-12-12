#pragma once
#include "skill_types.hpp"

namespace motion::skills {
// Checks requested body motion; it is not a safety-certified collision sensor.
class SafetySupervisor {
public:
    explicit SafetySupervisor(const Calibration& c):c_(c){}
    Reason range_reason(Time now,const Range& r,double limit)const {
        if(r.quality!=Quality::Valid||!fresh(r.at,now,c_.range_age_ms)||!pos(r.m)||r.m>c_.range_max_m)return Reason::RangeError;
        return r.m<=limit?Reason::Obstacle:Reason::None;
    }
    double forward_limit(double speed,Wheels measured)const {
        const double v=std::max({std::abs(speed),c_.speed_upper_mps,peak(measured)});
        return std::max(c_.front_clearance_m,c_.margin_m+v*double(c_.reaction_ms)/1000+v*v/(2*c_.brake_mps2));
    }
    Reason diagonal_reason(Time now,const Range& r,unsigned i,double forward_limit_m,bool forward)const {
        const auto valid=range_reason(now,r,0);if(valid!=Reason::None)return valid;
        const auto& pose=c_.geometry.pose[i];
        // Conservative lateral screening of the central ray, NOT a direct side measurement.
        if(lateral_projection(pose,r.m)<=c_.turn_clearance_m)return Reason::Obstacle;
        // Screen observed points within the inflated longitudinal corridor.
        // Unobserved volume is never inferred clear; qualification is a separate gate.
        const double x=pose.x_m+r.m*std::cos(pose.yaw_rad);
        const double y=pose.y_m+r.m*std::sin(pose.yaw_rad);
        if(std::abs(y)<=c_.geometry.half_width_m+c_.margin_m){
            const double ahead=(forward?x:-x)-c_.geometry.half_length_m;
            if(ahead>=-2*c_.geometry.half_length_m&&ahead<=forward_limit_m)return Reason::Obstacle;
        }
        return Reason::None;
    }
    Reason safety(Time now,const Sensors& s,Wheels wanted,Wheels measured)const {
        const double v=(wanted.left+wanted.right)*0.5;
        if(std::abs(wanted.right-wanted.left)>c_.max_yaw_rad_s*c_.track_m+1e-9)return Reason::Overspeed;
        const bool turning=std::abs(wanted.left-wanted.right)>1e-6;
        const bool spin=turning&&(wanted.left*wanted.right<=0);
        const auto check=[&](unsigned i,double d){return range_reason(now,s.range[i],d);};
        if(spin){for(unsigned i=0;i<4;++i){auto e=check(i,c_.turn_clearance_m);if(e!=Reason::None)return e;}return Reason::None;}
        if(v!=0){const auto e=check(v>0?Front:Rear,forward_limit(v,measured));if(e!=Reason::None)return e;}
        // Translation can still sweep a side of the chassis (slip, heading correction).
        if(turning||v!=0){for(unsigned i:{unsigned(Left),unsigned(Right)}){
            const auto e=diagonal_reason(now,s.range[i],i,forward_limit(v,measured),v>=0);if(e!=Reason::None)return e;}}
        return Reason::None;
    }
private:
    const Calibration& c_;
};
} // namespace motion::skills
