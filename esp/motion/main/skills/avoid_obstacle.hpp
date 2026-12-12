#pragma once
#include "skill_types.hpp"

namespace motion::skills {
enum class AvoidChoice { PivotLeft, PivotRight, Search };
// Called only after the manager has stopped and acquired a new survey.
inline AvoidChoice choose_avoid(const Calibration& c,double left,double right,double clearance,unsigned attempts) {
    if(attempts>=c.max_pivots||(left<=clearance&&right<=clearance)||left==right)return AvoidChoice::Search;
    return left>right?AvoidChoice::PivotLeft:AvoidChoice::PivotRight;
}
} // namespace motion::skills
