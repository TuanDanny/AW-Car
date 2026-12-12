#pragma once
#include "skill_types.hpp"
#include "move_distance.hpp"

namespace motion::skills {
// V1 requires approximately parallel entry. One side beam cannot observe wall angle.
class WallFollower {
public:
    void start(double heading){heading_=heading;at_=0;error_=derivative_=0;}
    bool update(const Calibration& c,const Request& r,const Range& side,double heading,double gyro,Twist& result){
        if(at_&&side.at<at_)return false;
        // First-order projection at current heading; range/heading skew must be
        // bounded by calibration. No claim of exact wall normal with a single sonar.
        const auto& pose=c.geometry.pose[r.wall_left?Left:Right];
        const double perpendicular=wall_projection(pose,side.m,heading-heading_,r.wall_left);
        if(!pos(perpendicular))return false;
        const double error=perpendicular-r.wall_m;
        if(side.at!=at_){
            derivative_=at_?(error-error_)*1000/double(side.at-at_):0;at_=side.at;error_=error;
        }
        // Bound the heading correction to avoid steering ever further toward the wall
        // merely because the oblique sonar ray is longer.
        const double desired=heading_+(r.wall_left?1:-1)*clamp(c.wall_kp*error+c.wall_kd*derivative_,
            -c.wall_heading_limit_rad,c.wall_heading_limit_rad);
        const double heading_error=desired-heading;
        const bool quiet=std::abs(heading_error)<=c.angle_tol_rad*0.25&&std::abs(gyro)<=c.quiet_rad_s;
        const double turn=quiet?0:c.angle_kp*heading_error-c.angle_kd*gyro;
        result={r.speed_mps,clamp(turn,-r.speed_mps/c.track_m,r.speed_mps/c.track_m)};
        return true;
    }
private:
    Time at_{};double heading_{},error_{},derivative_{};
};
} // namespace motion::skills
