#pragma once
#include "skill_types.hpp"

namespace motion::skills {
// Scan in the wider direction first. This is bounded first-clear search, not a map or global planner.
class ScanPlan {
public:
    void start(Time now,int preferred=0){start_=now;steps_=0;direction_=preferred;}
    void clear(){start_=0;steps_=0;}
    bool expired(Time now,const Calibration& c)const{return start_&&now-start_>=c.search_ms;}
    bool next(const Calibration& c,double left,double right,double& delta){
        if(steps_>=c.max_scan_steps)return false;
        if(!steps_&&!direction_)direction_=left>=right?1:-1;
        ++steps_;delta=direction_*c.scan_angle_rad;return true;
    }
private:
    Time start_{};unsigned steps_{};int direction_{1};
};
} // namespace motion::skills
