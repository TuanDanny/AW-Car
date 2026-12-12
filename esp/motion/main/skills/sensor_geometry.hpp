#pragma once
#include <array>
#include <cmath>
#include <cstddef>

namespace motion::skills {
constexpr double sensor_pi = 3.14159265358979323846;
constexpr double radians(double deg) { return deg * sensor_pi / 180.0; }
constexpr std::array<double,3> kUltrasonicAxisDeg{{0,45,-45}};
// Body frame: +x forward, +y left. A yaw is the beam axis, NOT its width.
struct SensorPose { double x_m{}, y_m{}, yaw_rad{}, beam_rad{}; };
struct SensorGeometry {
    // Confirmed by owner: U19 0°, U20 +45°, U21 -45°.
    // Rear axis and nominal beam widths remain assumptions to verify.
    std::array<SensorPose,4> pose{{{0,0,radians(kUltrasonicAxisDeg[0]),radians(15)},
        {0,0,radians(kUltrasonicAxisDeg[1]),radians(15)}, {0,0,radians(kUltrasonicAxisDeg[2]),radians(15)},
        {0,0,sensor_pi,radians(25)}}};
    // Zero offsets and footprint are NOT measurements. Never enable skills until
    // measured layout and independent swept-volume qualification are available.
    bool layout_verified{}, swept_coverage_verified{};
    double half_width_m{}, half_length_m{};
};
inline bool valid_geometry(const SensorGeometry& g) {
    if(!g.layout_verified||!g.swept_coverage_verified||
       !std::isfinite(g.half_width_m)||!std::isfinite(g.half_length_m)||
       g.half_width_m<=0||g.half_length_m<=0||g.half_width_m>5||g.half_length_m>5)return false;
    for(const auto& p:g.pose){
        if(!std::isfinite(p.x_m)||!std::isfinite(p.y_m)||!std::isfinite(p.yaw_rad)||!std::isfinite(p.beam_rad)||
           std::abs(p.x_m)>g.half_length_m+.1||std::abs(p.y_m)>g.half_width_m+.1||
           std::abs(p.yaw_rad)>sensor_pi+1e-9||p.beam_rad<=0||p.beam_rad>sensor_pi/2)return false;
    }
    return std::abs(g.pose[0].yaw_rad)<radians(5)&&g.pose[1].yaw_rad>radians(15)&&g.pose[1].yaw_rad<=sensor_pi/2&&
        g.pose[2].yaw_rad< -radians(15)&&g.pose[2].yaw_rad>=-sensor_pi/2&&std::abs(g.pose[3].yaw_rad)>radians(175);
}
inline double lateral_projection(const SensorPose& p,double range) {
    return range*std::abs(std::sin(p.yaw_rad));
}
// Ideal central-ray projection to a planar wall parallel to the entry heading.
// Does not establish wall identity or absence of obstacles outside the beam.
inline double wall_projection(const SensorPose& p,double range,double heading_delta,bool left) {
    const double component=(left?1.0:-1.0)*std::sin(p.yaw_rad+heading_delta);
    return component>.2?range*component:-1.0;
}
} // namespace motion::skills
