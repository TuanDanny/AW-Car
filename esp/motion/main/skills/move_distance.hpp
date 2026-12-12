#pragma once
#include "skill_types.hpp"

namespace motion::skills {
struct Twist { double linear{}, yaw{}; };
inline Twist distance_twist(const Calibration& c,double max_speed,double error,double target,double heading_error) {
    const double speed=std::min({max_speed,c.distance_kp*std::abs(error),std::sqrt(2*c.brake_mps2*std::abs(error))});
    return {sign(target)*speed,clamp(-c.heading_kp*heading_error,-speed/c.track_m,speed/c.track_m)};
}
} // namespace motion::skills
