#pragma once
#include "feedback.hpp"
#include "drive.hpp"
#include "safety_supervisor.hpp"
#include "avoid_obstacle.hpp"
#include "find_path.hpp"
#include "rotate_angle.hpp"
#include "move_distance.hpp"
#include "follow_wall.hpp"
#include "explore.hpp"

namespace motion::skills {
class SkillManager {
public:
    explicit SkillManager(Calibration c):c_(c){}
    const Output& output()const{return out_;}
    Reason last_rejection()const{return rejection_;}
    bool start(Time now,const Request& r,const Sensors& s) {
        if (out_.status==Status::Running||out_.status==Status::Stopping) return reject(Reason::Authority);
        if(last_tick_&&now<last_tick_)return reject(Reason::ClockError);
        if (!valid_config(c_)) return reject(Reason::Calibration);
        if (!s.authorized||s.stop||s.maintenance||r.generation!=s.generation||!r.generation) return reject(Reason::Authority);
        if(!fresh(s.ack_at,now,c_.ack_age_ms)||!fresh(s.zero_ack_at,now,c_.ack_age_ms)||s.zero_ack_at>s.ack_at||!s.zero_since_at||s.zero_since_at>s.zero_ack_at) return reject(Reason::AckLost);
        if (!r.id||(r.generation==last_gen_&&r.id<=last_id_)||!valid_request(r))return reject(Reason::InvalidRequest);
        Feedback f;
        const auto err=f.update(now,s,c_); if(err!=Reason::None)return reject(err);
        rejection_=Reason::None;req_=r; feedback_=f;range_history_=s.range; last_id_=r.id; last_gen_=r.generation; started_=last_tick_=now;ack_epoch_=s.ack_epoch;
        drive_.zero(); out_={}; out_.id=r.id;out_.generated_at=now;out_.generation=r.generation;out_.kind=r.kind;out_.status=Status::Running;
        pivots_=corrections_=0;scan_.clear();stall_since_={};wall_moved_=false;
        progress_.start(now);
        child_=r.kind; set_wait(Phase::Acquire,now); return true;
    }
    // Adapter detects sub-millisecond clock reversal before timestamp conversion.
    Output clock_fault() {
        rejection_=Reason::ClockError;
        if(out_.status==Status::Running||out_.status==Status::Stopping)terminal(Status::Fault,Reason::ClockError,false);
        return out_;
    }
    Output cancel(Time now) {
        if((out_.status==Status::Running||out_.status==Status::Stopping)&&now<last_tick_){terminal(Status::Fault,Reason::ClockError,false);return out_;}
        if(out_.status==Status::Running||out_.status==Status::Stopping){last_tick_=now;out_.generated_at=now;}
        if(out_.status==Status::Running)begin_finish(now,Status::Cancelled,Reason::Stop);
        else if(out_.status==Status::Stopping){pending_status_=Status::Cancelled;pending_reason_=Reason::Stop;out_.reason=Reason::Stop;}
        return out_;
    }
    Output tick(Time now,const Sensors& input) {
        Sensors s=input;
        if(out_.status!=Status::Running&&out_.status!=Status::Stopping)return out_;
        if(now<last_tick_) {terminal(Status::Fault,Reason::ClockError,false);return out_;}
        const Time delta=now-last_tick_; last_tick_=now;out_.generated_at=now;
        if(s.stop||s.maintenance||!s.authorized||s.generation!=req_.generation) {
            const auto why=s.maintenance?Reason::Maintenance:s.stop?Reason::Stop:Reason::Authority;
            if(out_.status!=Status::Stopping)begin_finish(now,Status::Cancelled,why);
            else {pending_status_=Status::Cancelled;pending_reason_=why;out_.reason=why;}
        }
        if(s.ack_epoch!=ack_epoch_||!fresh(s.ack_at,now,c_.ack_age_ms)) {terminal(Status::Fault,Reason::AckLost,false);return out_;}
        if(delta>c_.max_tick_gap_ms){terminal(Status::Fault,Reason::ClockError,false);return out_;}
        normalize_ranges(s);
        const Reason err=feedback_.update(now,s,c_);
        if(err!=Reason::None){terminal(Status::Fault,err,false);return out_;}
        out_.angle_rad=feedback_.yaw();out_.distance_m=feedback_.distance();
        progress_.update(c_,now,feedback_.distance(),phase_==Phase::Move||phase_==Phase::Wall);
        if(out_.status==Status::Stopping){
            if(now-stop_at_>=c_.stop_confirm_ms)terminal(Status::Fault,Reason::StopUnconfirmed,false);
            else if(rest(now,s)){
                // Revalidate after the FINAL stop, not only at the earlier child rest.
                const bool angle_error=req_.kind==Kind::RotateAngle&&std::abs(angle_target_-feedback_.yaw())>c_.angle_tol_rad;
                const bool distance_error=req_.kind==Kind::MoveDistance&&std::abs(distance_target_-(feedback_.distance()-distance_origin_))>c_.distance_tol_m;
                if(pending_status_==Status::Completed&&(angle_error||distance_error))terminal(Status::Fault,Reason::Inaccurate,true);
                else terminal(pending_status_,pending_reason_,true);
            }
            return out_;
        }
        if(now-started_>=req_.timeout_ms){begin_finish(now,Status::Timeout,Reason::Deadline);return out_;}
        if(req_.kind==Kind::Explore&&progress_.stuck(now,c_)){begin_finish(now,Status::Blocked,Reason::NoPath);return out_;}
        if((req_.kind==Kind::Explore||req_.kind==Kind::FollowWall)&&now-started_>=req_.run_ms){
            if(req_.kind==Kind::Explore&&!progress_.progressed(c_.explore_progress_m))begin_finish(now,Status::Blocked,Reason::NoPath);
            else if(req_.kind==Kind::FollowWall&&(!wall_moved_||(c_.signed_dual_encoders&&!progress_.progressed(c_.distance_tol_m))))begin_finish(now,Status::Blocked,Reason::NoPath);
            else begin_finish(now,Status::Completed,Reason::None);
            return out_;
        }
        const auto movement_error=movement_fault(now);
        if(movement_error!=Reason::None){begin_finish(now,Status::Fault,movement_error);return out_;}
        Wheels wanted=decide(now,s);
        if(out_.status!=Status::Running||!nonzero(wanted)){hard_zero();return out_;}
        const Reason gate=safety(now,s,wanted);
        if(gate!=Reason::None){
            if(gate==Reason::Obstacle&&req_.kind==Kind::Explore&&(phase_==Phase::Move||phase_==Phase::Wall)&&
                wanted.left+wanted.right>0&&range_reason(now,s.range[Front],forward_limit((wanted.left+wanted.right)*.5))==Reason::Obstacle){
                begin_avoid(now,true);hard_zero();return out_;
            }
            begin_finish(now,gate==Reason::Obstacle?Status::Blocked:Status::Fault,gate);return out_;
        }
        out_.duty=drive_.step(now,double(delta)/1000,wanted,feedback_.velocity(),c_);out_.target_mps=drive_.target();
        // Guard the slewed vector too, not only the new desired direction.
        if(phase_==Phase::Wall&&nonzero(out_.duty))wall_moved_=true;
        const Reason actual=safety(now,s,out_.target_mps);
        if(actual!=Reason::None)begin_finish(now,actual==Reason::Obstacle?Status::Blocked:Status::Fault,actual);
        return out_;
    }
private:
    void normalize_ranges(Sensors& s){
        for(unsigned i=0;i<4;++i){
            auto& r=s.range[i];auto& old=range_history_[i];
            if(!r.at)continue; // missing does not erase last acquisition timestamp
            if(r.at<old.at||(r.at==old.at&&r.quality==Quality::Valid&&
                (old.quality!=Quality::Valid||r.m!=old.m))){r.quality=Quality::Invalid;continue;}
            old=r;
        }
    }
    bool valid_request(const Request& r)const {
        if(!pos(r.speed_mps)||r.speed_mps>c_.max_speed_mps||!r.timeout_ms||r.timeout_ms>c_.max_task_ms)return false;
        switch(r.kind){
        case Kind::RotateAngle:return std::isfinite(r.angle_rad)&&std::abs(r.angle_rad)>c_.angle_tol_rad&&std::abs(r.angle_rad)<=2*pi;
        case Kind::MoveDistance:return std::isfinite(r.distance_m)&&std::abs(r.distance_m)>c_.distance_tol_m&&std::abs(r.distance_m)<=c_.max_speed_mps*double(c_.max_task_ms)/1000;
        case Kind::FollowWall:return r.run_ms&&r.run_ms<r.timeout_ms&&pos(r.wall_m)&&r.wall_m>c_.turn_clearance_m&&r.wall_m<c_.wall_max_m;
        case Kind::Explore:return r.run_ms&&r.run_ms<r.timeout_ms&&pos(r.wall_m)&&r.wall_m>c_.turn_clearance_m&&r.wall_m<c_.wall_max_m;
        case Kind::AvoidObstacle:case Kind::FindPath:return true;
        }
        return false;
    }
    bool reject(Reason why){rejection_=why;return false;}
    void hard_zero(){drive_.zero();out_.duty={};out_.target_mps={};stall_since_={};}
    void set_phase(Phase p){phase_=p;out_.phase=p;near_quiet_since_=0;}
    bool capture(Time now,double error,double tolerance,bool quiet){
        if(std::abs(error)<=tolerance*0.25)return true;
        if(std::abs(error)>tolerance||!quiet){near_quiet_since_=0;return false;}
        if(!near_quiet_since_)near_quiet_since_=now;
        // Avoid prolonged low-duty creep within the acceptance band (e.g. motor deadband).
        // The terminal stop still checks the full pose tolerance.
        return now-near_quiet_since_>=c_.stall_ms;
    }
    void set_wait(Phase p,Time now){hard_zero();stop_at_=now;survey_at_=0;first_zero_ack_=0;set_phase(p);}
    void begin_finish(Time now,Status st,Reason why){
        pending_status_=st;pending_reason_=why;out_.status=Status::Stopping;out_.reason=why;set_wait(Phase::Stopping,now);
    }
    void terminal(Status st,Reason why,bool confirmed){hard_zero();out_.status=st;out_.reason=why;out_.stop_confirmed=confirmed;set_phase(Phase::Terminal);}
    bool rest(Time now,const Sensors& s) {
        if(!(s.zero_ack_at>stop_at_&&s.zero_ack_at<=s.ack_at&&fresh(s.zero_ack_at,now,c_.ack_age_ms)&&
            s.zero_since_at&&s.zero_since_at<=s.zero_ack_at)){first_zero_ack_=0;return false;}
        if(!first_zero_ack_||s.zero_since_at>first_zero_ack_)first_zero_ack_=s.zero_ack_at;
        return now-first_zero_ack_>=c_.settle_ms&&feedback_.rest_after(first_zero_ack_,c_);
    }
    bool survey(Time now,const Sensors& s){
        if(!rest(now,s)){survey_at_=0;return false;}
        if(!survey_at_)survey_at_=now;
        return true;
    }
    Reason range_reason(Time now,const Range& r,double limit)const {return SafetySupervisor(c_).range_reason(now,r,limit);}
    bool invalid_range(Time now,const Sensors& s,unsigned mask)const {
        for(unsigned i=0;i<4;++i)if(mask&(1u<<i)){
            const auto& r=s.range[i];
            if(r.quality==Quality::Invalid||r.at>now||(r.quality==Quality::Valid&&(!r.at||!pos(r.m)||r.m>c_.range_max_m)))return true;
        }
        return false;
    }
    bool surveyed(Time now,const Sensors& s,unsigned mask)const {
        if(!survey_at_)return false;
        for(unsigned i=0;i<4;++i)if(mask&(1u<<i))if(s.range[i].at<=survey_at_||range_reason(now,s.range[i],0)!=Reason::None)return false;
        return true;
    }
    double forward_limit(double speed)const {return SafetySupervisor(c_).forward_limit(speed,feedback_.velocity());}
    Wheels mix(double linear,double yaw)const {
        yaw=clamp(yaw,-c_.max_yaw_rad_s,c_.max_yaw_rad_s);
        Wheels w{linear-yaw*c_.track_m/2,linear+yaw*c_.track_m/2};
        const double p=peak(w);if(p>req_.speed_mps){w.left*=req_.speed_mps/p;w.right*=req_.speed_mps/p;}return w;
    }
    Reason safety(Time now,const Sensors& s,Wheels wanted)const {return SafetySupervisor(c_).safety(now,s,wanted,feedback_.velocity());}
    Reason movement_fault(Time now){
        if(!c_.signed_dual_encoders)return Reason::Calibration;
        const auto t=drive_.target(),v=feedback_.velocity();
        const double ts[2]={t.left,t.right},vs[2]={v.left,v.right};
        for(unsigned i=0;i<2;++i){
            if(ts[i]!=0&&std::abs(vs[i])>c_.rest_mps&&sign(ts[i])!=sign(vs[i]))return Reason::WrongDirection;
            if(std::abs(ts[i])>=c_.stall_speed_mps&&std::abs(vs[i])<c_.rest_mps){
                if(!stall_since_[i])stall_since_[i]=now;
                if(now-stall_since_[i]>=c_.stall_ms)return Reason::Stall;
            }else stall_since_[i]=0;
        }
        return Reason::None;
    }
    void begin_avoid(Time now,bool known_obstacle=false){
        if(req_.kind==Kind::Explore&&!progress_.can_avoid(c_)){begin_finish(now,Status::Blocked,Reason::NoPath);return;}
        child_=Kind::AvoidObstacle;pivots_=0;scan_.clear();recovery_origin_=feedback_.yaw();recovery_required_=known_obstacle;set_wait(Phase::AvoidCheck,now);}
    void begin_scan(Time now,bool continuing=false){
        if(!continuing){recovery_origin_=feedback_.yaw();recovery_required_=false;}
        const double changed=feedback_.yaw()-recovery_origin_;
        child_=Kind::FindPath;scan_.start(now,std::abs(changed)>c_.angle_tol_rad?sign(changed):0);set_wait(Phase::ScanCheck,now);
    }
    void begin_rotate(double delta,Time now){angle_target_=feedback_.yaw()+delta;rotate_sign_=sign(delta);corrections_=0;step_at_=now;set_phase(Phase::Rotate);}
    void begin_move(double distance){child_=Kind::MoveDistance;distance_origin_=feedback_.distance();distance_target_=distance;heading_origin_=feedback_.yaw();set_phase(Phase::Move);}
    void begin_wall(Time now){child_=Kind::FollowWall;wall_.start(feedback_.yaw());step_at_=now;set_phase(Phase::Wall);}
    void child_done(Time now){
        if(req_.kind!=Kind::Explore){begin_finish(now,Status::Completed,Reason::None);return;}
        if(child_==Kind::AvoidObstacle||child_==Kind::FindPath){if(progress_.recovered()){set_wait(Phase::Acquire,now);child_=Kind::FollowWall;return;}}
        child_=Kind::MoveDistance;set_wait(Phase::Acquire,now);
    }
    Wheels decide(Time now,const Sensors& s){
        if(scan_.expired(now,c_)){begin_finish(now,Status::Blocked,Reason::NoPath);return {};}
        switch(phase_){
        case Phase::Acquire:{
            unsigned mask=1u<<Front;
            if(child_==Kind::RotateAngle)mask=0xF;
            if(child_==Kind::MoveDistance||child_==Kind::Explore){
                const bool reverse=child_==Kind::MoveDistance&&req_.kind!=Kind::Explore&&req_.distance_m<0;
                mask=(1u<<(reverse?Rear:Front))|(1u<<Left)|(1u<<Right);
            }
            if(child_==Kind::FollowWall)mask=(1u<<Front)|(1u<<Left)|(1u<<Right);
            if(invalid_range(now,s,mask)){begin_finish(now,Status::Fault,Reason::RangeError);return {};}
            if(now-stop_at_>=c_.stop_confirm_ms){begin_finish(now,Status::Fault,survey_at_?Reason::RangeError:Reason::StopUnconfirmed);return {};}
            if(!survey(now,s))return {};
            if(!surveyed(now,s,mask))return {};
            switch(child_){
            case Kind::AvoidObstacle:begin_avoid(now);break;
            case Kind::FindPath:begin_scan(now);break;
            case Kind::RotateAngle:begin_rotate(req_.angle_rad,now);break;
            case Kind::MoveDistance:begin_move(req_.kind==Kind::Explore?c_.segment_m:req_.distance_m);break;
            case Kind::FollowWall:
                if(!fresh(s.wall_alignment_at,now,c_.range_age_ms)||s.wall_alignment_at<=survey_at_||
                   !(req_.wall_left?s.wall_parallel_left:s.wall_parallel_right)){
                    if(req_.kind==Kind::Explore){child_=Kind::MoveDistance;set_wait(Phase::Acquire,now);}
                    else begin_finish(now,Status::Blocked,Reason::Calibration);
                }else begin_wall(now);
                break;
            case Kind::Explore:begin_move(c_.segment_m);break;
            }return {};}
        case Phase::AvoidCheck:
        case Phase::ScanCheck:{
            if(invalid_range(now,s,(1u<<Front)|(1u<<Left)|(1u<<Right))){begin_finish(now,Status::Fault,Reason::RangeError);return {};}
            if(now-stop_at_>=c_.stop_confirm_ms){begin_finish(now,Status::Fault,survey_at_?Reason::RangeError:Reason::StopUnconfirmed);return {};}
            if(!survey(now,s)||!surveyed(now,s,(1u<<Front)|(1u<<Left)|(1u<<Right)))return {};
            const auto& f=s.range[Front];const double threshold=forward_limit(req_.speed_mps);
            if(f.m<=threshold)recovery_required_=true;
            const bool yaw_enough=!recovery_required_||std::abs(feedback_.yaw()-recovery_origin_)>=c_.recovery_min_yaw_rad;
            if(f.m>=threshold+c_.resume_margin_m){
                if(yaw_enough){
                    const auto gate=safety(now,s,{req_.speed_mps,req_.speed_mps});
                    if(gate==Reason::None){scan_.clear();child_done(now);return {};}
                    if(gate!=Reason::Obstacle){begin_finish(now,Status::Fault,gate);return {};}
                    if(phase_==Phase::AvoidCheck){begin_scan(now,true);return {};}
                }
                // One newly clear ray after a small pivot does not show that the body has cleared an obstacle.
                // Require a calibrated minimum heading change and another stopped survey.
                if(phase_==Phase::AvoidCheck){begin_scan(now,true);return {};}
            }
            if(f.m>threshold&&f.m<threshold+c_.resume_margin_m){
                // Valid but too close to resume; waiting here is bounded.
                if(now-stop_at_+c_.max_tick_gap_ms>=c_.stop_confirm_ms)begin_finish(now,Status::Blocked,Reason::NoPath);
                return {};
            }
            if(phase_==Phase::AvoidCheck&&pivots_>=c_.max_pivots){begin_scan(now,true);return {};}
            if(invalid_range(now,s,0xF)){begin_finish(now,Status::Fault,Reason::RangeError);return {};}
            if(!surveyed(now,s,0xF))return {};
            if(f.m<=c_.turn_clearance_m){begin_finish(now,Status::Blocked,Reason::Obstacle);return {};}
            const auto l=s.range[Left].m,r=s.range[Right].m;
            if(phase_==Phase::AvoidCheck){
                const auto choice=choose_avoid(c_,l,r,threshold,pivots_);
                if(choice==AvoidChoice::Search){begin_scan(now,true);return {};}
                pivot_left_=choice==AvoidChoice::PivotLeft; ++pivots_;step_at_=now;set_phase(Phase::Pivot);return {};
            }
            double delta{};if(!scan_.next(c_,l,r,delta)){begin_finish(now,Status::Blocked,Reason::NoPath);return {};}
            begin_rotate(delta,now);return {};
        }
        case Phase::Pivot:
            if(now-step_at_>=c_.pivot_ms){set_wait(Phase::AvoidCheck,now);return {};}
            {const double v=std::min(req_.speed_mps,c_.max_yaw_rad_s*c_.track_m);return pivot_left_?Wheels{0,v}:Wheels{v,0};}
        case Phase::Rotate:{
            const double e=angle_target_-feedback_.yaw();
            // Aim inside the acceptance band; the outer tolerance is reserved for residual coast.
            if(sign(e)!=rotate_sign_||capture(now,e,c_.angle_tol_rad,std::abs(feedback_.gyro())<=c_.quiet_rad_s)){set_wait(Phase::RotateRest,now);return {};}
            return mix(0,rotate_yaw_rate(c_,e,feedback_.gyro()));
        }
        case Phase::RotateRest:
            if(now-stop_at_>=c_.stop_confirm_ms){begin_finish(now,Status::Fault,Reason::Inaccurate);return {};}
            if(!rest(now,s))return {};
            if(std::abs(angle_target_-feedback_.yaw())>c_.angle_tol_rad){
                if(invalid_range(now,s,0xF)){begin_finish(now,Status::Fault,Reason::RangeError);return {};}
                if(!survey(now,s)||!surveyed(now,s,0xF))return {};
                if(++corrections_>c_.max_angle_corrections){begin_finish(now,Status::Fault,Reason::Inaccurate);return {};}
                rotate_sign_=sign(angle_target_-feedback_.yaw());set_phase(Phase::Rotate);return {};
            }
            if(child_==Kind::FindPath){set_wait(Phase::ScanCheck,now);return {};}
            child_done(now);return {};
        case Phase::Move:{
            const double e=distance_target_-(feedback_.distance()-distance_origin_);
            // Do not consume the entire allowed error as the nominal stopping threshold.
            if(sign(e)!=sign(distance_target_)||capture(now,e,c_.distance_tol_m,peak(feedback_.velocity())<=c_.rest_mps)){set_wait(Phase::MoveRest,now);return {};}
            const auto t=distance_twist(c_,req_.speed_mps,e,distance_target_,feedback_.yaw()-heading_origin_);
            return mix(t.linear,t.yaw);
        }
        case Phase::MoveRest:
            if(now-stop_at_>=c_.stop_confirm_ms){begin_finish(now,Status::Fault,Reason::Inaccurate);return {};}
            if(!rest(now,s))return {};
            if(std::abs(distance_target_-(feedback_.distance()-distance_origin_))>c_.distance_tol_m){begin_finish(now,Status::Fault,Reason::Inaccurate);return {};}
            child_done(now);return {};
        case Phase::Wall:{
            if(req_.kind==Kind::Explore&&now-step_at_>=c_.wall_step_ms){child_done(now);return {};}
            const auto& side=s.range[req_.wall_left?Left:Right];
            const auto e=range_reason(now,side,c_.turn_clearance_m);
            if(e!=Reason::None){begin_finish(now,e==Reason::Obstacle?Status::Blocked:Status::Fault,e);return {};}
            if(side.m>c_.wall_max_m){if(req_.kind==Kind::Explore)child_done(now);else begin_finish(now,Status::Blocked,Reason::WallLost);return {};}
            Twist t;
            if(!wall_.update(c_,req_,side,feedback_.yaw(),feedback_.gyro(),t)){begin_finish(now,Status::Fault,Reason::RangeError);return {};}
            return mix(t.linear,t.yaw);
        }
        default:return {};
        }
    }
    Calibration c_;Request req_{};Output out_{};Feedback feedback_{};Drive drive_{};
    Kind child_{Kind::AvoidObstacle};Phase phase_{Phase::Idle};
    Status pending_status_{Status::Idle};Reason pending_reason_{Reason::None},rejection_{Reason::None};
    Time near_quiet_since_{};int rotate_sign_{};
    Time started_{},last_tick_{},stop_at_{},survey_at_{},first_zero_ack_{},step_at_{};
    std::array<Time,2> stall_since_{};std::array<Range,4> range_history_{};
    std::uint64_t last_id_{},ack_epoch_{};std::uint32_t last_gen_{};
    unsigned pivots_{},corrections_{};
    double angle_target_{},distance_origin_{},distance_target_{},heading_origin_{};
    bool pivot_left_{},wall_moved_{},recovery_required_{};
    double recovery_origin_{};
    ScanPlan scan_{}; WallFollower wall_{}; ExploreProgress progress_{};
};
} // namespace motion::skills
