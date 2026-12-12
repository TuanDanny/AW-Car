#pragma once
#include "skill_types.hpp"

namespace motion::skills {
class Feedback {
public:
    void reset() { *this={}; }
    Reason update(Time now,const Sensors& s,const Calibration& c) {
        if (s.gyro.quality!=Quality::Valid || !fresh(s.gyro.at,now,c.gyro_age_ms) || !std::isfinite(s.gyro.yaw_rad_s)) return Reason::GyroError;
        const double g=s.gyro.yaw_rad_s-c.gyro_bias_rad_s;
        if (!std::isfinite(g) || std::abs(s.gyro.yaw_rad_s)>=c.gyro_limit_rad_s) return Reason::GyroError; // saturated or clipped readings cannot be integrated
        if (std::abs(g)>c.max_yaw_rad_s) return Reason::Overspeed;
        if (gyro_at_ && (s.gyro.at<gyro_at_ || (s.gyro.at==gyro_at_ && g!=gyro_))) return Reason::GyroError;
        if (s.gyro.at!=gyro_at_) {
            if (gyro_at_) {
                if (s.gyro.at-gyro_at_>c.gyro_age_ms) return Reason::GyroError;
                yaw_+=(g+gyro_)*0.5*double(s.gyro.at-gyro_at_)/1000;
            }
            quiet_before_=std::abs(g)<=c.quiet_rad_s && std::abs(gyro_)<=c.quiet_rad_s ? gyro_at_ : 0;
            gyro_=g; gyro_at_=s.gyro.at;
        }
        if (!c.signed_dual_encoders) return Reason::None;
        if (s.enc.quality!=Quality::Valid || !fresh(s.enc.at,now,c.encoder_age_ms)) return Reason::EncoderError;
        if (std::abs(double(s.enc.left))>4.5e15||std::abs(double(s.enc.right))>4.5e15) return Reason::EncoderError;
        if (enc_at_ && (s.enc.at<enc_at_ || (s.enc.at==enc_at_&&(s.enc.left!=enc_l_||s.enc.right!=enc_r_)))) return Reason::EncoderError;
        if (s.enc.at!=enc_at_) {
            if (enc_at_) {
                if (s.enc.at-enc_at_>c.encoder_age_ms) return Reason::EncoderError;
                const double dt=double(s.enc.at-enc_at_)/1000;
                const double dl=(double(s.enc.left)-double(enc_l_))*c.left_m_per_count;
                const double dr=(double(s.enc.right)-double(enc_r_))*c.right_m_per_count;
                velocity_={dl/dt,dr/dt};
                if (!std::isfinite(peak(velocity_))) return Reason::EncoderError;
                if (std::abs(velocity_.left)>c.speed_upper_mps+c.left_m_per_count/dt ||
                    std::abs(velocity_.right)>c.speed_upper_mps+c.right_m_per_count/dt) return Reason::Overspeed;
                distance_+=(dl+dr)*0.5;
                velocity_ready_=true;
            }
            enc_previous_at_=enc_at_;enc_at_=s.enc.at; enc_l_=s.enc.left; enc_r_=s.enc.right;
        }
        return Reason::None;
    }
    bool rest_after(Time t,const Calibration& c) const {
        return t && quiet_before_>=t && gyro_at_>quiet_before_ &&
            (!c.signed_dual_encoders || (velocity_ready_&&enc_previous_at_>=t&&enc_at_>enc_previous_at_&&peak(velocity_)<=c.rest_mps));
    }
    double yaw()const{return yaw_;} double gyro()const{return gyro_;} double distance()const{return distance_;}
    Wheels velocity()const{return velocity_;}
private:
    Time gyro_at_{},quiet_before_{},enc_at_{},enc_previous_at_{}; std::int64_t enc_l_{},enc_r_{};
    double yaw_{},gyro_{},distance_{}; Wheels velocity_{}; bool velocity_ready_{};
};
} // namespace motion::skills
