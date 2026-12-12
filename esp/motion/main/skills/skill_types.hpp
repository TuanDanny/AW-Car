#pragma once
// Standalone C++17 motion skill kernel. No GPIO, SPI, FreeRTOS or heap ownership.
#include "sensor_geometry.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>

namespace motion::skills {
using Time = std::uint64_t; // monotonic milliseconds
constexpr double pi = 3.14159265358979323846;
enum class Kind : std::uint8_t { AvoidObstacle, FindPath, RotateAngle, MoveDistance, FollowWall, Explore };
enum class Status : std::uint8_t { Idle, Running, Stopping, Completed, Blocked, Cancelled, Timeout, Fault };
enum class Reason : std::uint8_t { None, InvalidRequest, Calibration, Authority, Stop, Maintenance, AckLost, RangeError, Obstacle, GyroError, EncoderError, Overspeed, Stall, Deadline, NoPath, WallLost, Inaccurate, ClockError, StopUnconfirmed, WrongDirection };
enum class Phase : std::uint8_t { Idle, Acquire, AvoidCheck, Pivot, ScanCheck, Rotate, RotateRest, Move, MoveRest, Wall, Stopping, Terminal };
enum class Quality : std::uint8_t { Missing, Invalid, Valid };
enum Direction : std::size_t { Front, Left, Right, Rear };
struct Range { double m{}; Time at{}; Quality quality{Quality::Missing}; };
struct Gyro { double yaw_rad_s{}; Time at{}; Quality quality{Quality::Missing}; };
// Counts MUST be signed cumulative wheel counts (extended across rollover by adapter).
// A single-channel encoder does NOT prove direction: do not synthesize signed counts from PWM.
struct Encoders { std::int64_t left{}, right{}; Time at{}; Quality quality{Quality::Missing}; };
struct Sensors {
    std::array<Range,4> range{};
    Gyro gyro{}; Encoders enc{};
    Time ack_at{}, zero_ack_at{}, zero_since_at{}; // latest ACK, latest zero ACK, start of uninterrupted zero ACK streak
    std::uint64_t ack_epoch{}; // incremented by adapter on a discontinuity or expired ACK streak
    std::uint32_t generation{};
    bool authorized{}, stop{}, maintenance{};
    // Optional independently verified wall alignment (not inferred from a single range or gyro).
    Time wall_alignment_at{}; bool wall_parallel_left{}, wall_parallel_right{};
};
struct Wheels { double left{}, right{}; }; // m/s requested; normalized signed duty returned
struct Calibration {
    SensorGeometry geometry{};
    bool verified{}, gyro_calibrated{}, signed_dual_encoders{}, permit_open_loop{}; // legacy field; no open-loop skill authorization in V1.2
    // Measured geometry, wheel scale and dynamic limits; zero values intentionally invalid.
    double track_m{}, left_m_per_count{}, right_m_per_count{}, gyro_bias_rad_s{}, gyro_limit_rad_s{};
    double max_speed_mps{}, speed_upper_mps{}, max_yaw_rad_s{}, max_duty{}, accel_mps2{}, brake_mps2{};
    double margin_m{}, front_clearance_m{}, turn_clearance_m{}, range_max_m{};
    double angle_tol_rad{}, distance_tol_m{}, quiet_rad_s{}, rest_mps{};
    double angle_kp{}, angle_kd{}, distance_kp{}, heading_kp{}, wall_kp{}, wall_kd{};
    double velocity_kp{}, velocity_ki{}, stall_speed_mps{}, wall_max_m{};
    double scan_angle_rad{}, recovery_min_yaw_rad{}, segment_m{}, wall_heading_limit_rad{};
    Time reaction_ms{}, range_age_ms{250}, gyro_age_ms{100}, encoder_age_ms{100}, ack_age_ms{50};
    Time settle_ms{}, stop_confirm_ms{}, max_tick_gap_ms{50}, reverse_dead_ms{40};
    Time pivot_ms{180}, search_ms{2000}, stall_ms{}, max_task_ms{}, wall_step_ms{}, explore_no_progress_ms{};
    unsigned max_pivots{3}, max_scan_steps{}, max_angle_corrections{2}, max_explore_avoids{};
    double resume_margin_m{0.05}, explore_progress_m{};
};
struct Request {
    Kind kind{Kind::AvoidObstacle}; std::uint64_t id{}; std::uint32_t generation{};
    Time timeout_ms{}, run_ms{}; // run_ms only for FollowWall / Explore, strictly less than timeout
    double speed_mps{}, angle_rad{}, distance_m{}, wall_m{};
    bool wall_left{true};
};
struct Output {
    Wheels duty{}, target_mps{}; Status status{Status::Idle}; Reason reason{Reason::None};
    Phase phase{Phase::Idle}; Kind kind{Kind::AvoidObstacle}; std::uint64_t id{}; std::uint32_t generation{};
    Time generated_at{}; // monotonic generation time, for final bridge freshness check
    double angle_rad{}, distance_m{}; bool stop_confirmed{};
};
inline bool pos(double x) { return std::isfinite(x) && x > 0; }
inline bool nonneg(double x) { return std::isfinite(x) && x >= 0; }
inline bool fresh(Time t, Time now, Time age) { return t && t <= now && now-t <= age; }
inline double clamp(double x,double lo,double hi) { return std::max(lo,std::min(hi,x)); }
inline int sign(double x) { return (x>0)-(x<0); }
inline bool nonzero(Wheels w) { return w.left!=0 || w.right!=0; }
inline double peak(Wheels w) { return std::max(std::abs(w.left),std::abs(w.right)); }
inline bool valid_config(const Calibration& c) {
    if (!c.verified || !c.gyro_calibrated || !c.signed_dual_encoders || !valid_geometry(c.geometry)) return false;
    if (!pos(c.track_m)||!pos(c.max_speed_mps)||!pos(c.speed_upper_mps)||c.speed_upper_mps<c.max_speed_mps||
        !pos(c.max_yaw_rad_s)||c.max_yaw_rad_s>=c.gyro_limit_rad_s||!pos(c.max_duty)||c.max_duty>1 ||
        !pos(c.accel_mps2)||!pos(c.brake_mps2)||!pos(c.margin_m)||!pos(c.front_clearance_m)||
        !pos(c.turn_clearance_m)||!pos(c.range_max_m)||c.turn_clearance_m>=c.range_max_m||
        c.front_clearance_m>=c.range_max_m||!nonneg(c.resume_margin_m)||
        c.front_clearance_m+c.resume_margin_m>=c.range_max_m||!std::isfinite(c.gyro_bias_rad_s)||!pos(c.gyro_limit_rad_s)||
        !pos(c.angle_tol_rad)||c.angle_tol_rad>=pi/4||!pos(c.distance_tol_m)||!pos(c.quiet_rad_s)||c.quiet_rad_s>=c.max_yaw_rad_s||
        !pos(c.rest_mps)||c.rest_mps>=c.max_speed_mps||std::abs(c.gyro_bias_rad_s)+c.max_yaw_rad_s>=c.gyro_limit_rad_s||
        !pos(c.angle_kp)||!nonneg(c.angle_kd)||!pos(c.distance_kp)||!nonneg(c.heading_kp)||
        !pos(c.wall_kp)||!nonneg(c.wall_kd)||!pos(c.wall_max_m)||c.wall_max_m>c.range_max_m||
        !pos(c.wall_heading_limit_rad)||c.wall_heading_limit_rad>pi/3||!pos(c.scan_angle_rad)||c.scan_angle_rad>pi/2||!pos(c.recovery_min_yaw_rad)||c.recovery_min_yaw_rad>pi/2||!pos(c.segment_m)||c.segment_m<=c.distance_tol_m||
        !c.reaction_ms||!c.range_age_ms||!c.gyro_age_ms||!c.encoder_age_ms||!c.ack_age_ms||!c.settle_ms||
        c.stop_confirm_ms<=c.settle_ms||!c.max_tick_gap_ms||!c.reverse_dead_ms||!c.pivot_ms||!c.search_ms||
        !c.max_task_ms||!c.wall_step_ms||!c.max_pivots||!c.max_scan_steps||!c.max_angle_corrections||
        !c.explore_no_progress_ms||!c.max_explore_avoids||!pos(c.explore_progress_m)) return false;
    if (c.signed_dual_encoders && (!pos(c.left_m_per_count)||!pos(c.right_m_per_count)||!nonneg(c.velocity_kp)||
        !nonneg(c.velocity_ki)||!pos(c.stall_speed_mps)||c.stall_speed_mps>=c.max_speed_mps||c.rest_mps>=c.stall_speed_mps||!c.stall_ms)) return false;
    // Numerical sanity bounds, NOT recommended physical limits. Measured limits must be much lower.
    // Reaction budget must cover the maximum accepted range age and control scheduling gap.
    if(c.range_age_ms>c.reaction_ms||c.max_tick_gap_ms>c.reaction_ms-c.range_age_ms)return false;
    if(c.track_m<.01||c.track_m>10||c.speed_upper_mps>10||c.range_max_m>100||c.gyro_limit_rad_s>100||
       c.max_task_ms>3600000||c.ack_age_ms>1000||c.max_tick_gap_ms>c.ack_age_ms||c.reaction_ms>10000||c.accel_mps2>100||c.brake_mps2>100||
       c.left_m_per_count>1||c.right_m_per_count>1||c.explore_progress_m>c.segment_m) return false;
    for(double gain:{c.angle_kp,c.angle_kd,c.distance_kp,c.heading_kp,c.wall_kp,c.wall_kd,c.velocity_kp,c.velocity_ki})
        if(!std::isfinite(gain)||gain<0||gain>10000)return false;
    return true;
}
} // namespace motion::skills
