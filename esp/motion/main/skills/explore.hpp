#pragma once
#include "skill_types.hpp"

namespace motion::skills {
// Track verified forward progress only while translating, not while scanning/pivoting.
class ExploreProgress {
public:
    void start(Time now){*this={};last_=now;}
    void update(const Calibration& c,Time now,double cumulative_distance,bool translating){
        if(translating)progress_+=std::max(0.0,cumulative_distance-previous_);
        previous_=cumulative_distance;
        if(progress_-mark_>=c.explore_progress_m){mark_=progress_;last_=now;}
    }
    bool stuck(Time now,const Calibration& c)const{return now-last_>=c.explore_no_progress_ms;}
    bool progressed(double distance)const{return progress_>=distance;}
    bool can_avoid(const Calibration& c)const{return avoids_<c.max_explore_avoids;}
    // After every third successful recovery, try a short wall-follow segment.
    bool recovered(){return ++avoids_%3==0;}
private:
    Time last_{};double progress_{},previous_{},mark_{};unsigned avoids_{};
};
} // namespace motion::skills
