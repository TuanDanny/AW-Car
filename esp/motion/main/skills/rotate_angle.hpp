#pragma once
#include "skill_types.hpp"

namespace motion::skills {
// Positive yaw is counter-clockwise; relative angle is unwrapped by Feedback.
inline double rotate_yaw_rate(const Calibration& c,double angle_error,double yaw_rate) {
    const double w=c.angle_kp*angle_error-c.angle_kd*yaw_rate;
    return sign(w)==sign(angle_error)?w:0; // coast rather than reverse near the target
}
} // namespace motion::skills
