#pragma once
#include "skill_types.hpp"

namespace motion::skills {
// Final adapter-side conversion. Does not own hardware or choose Manual/AI.
// Call only while the arbiter grants exclusive ownership to this skill generation.
struct PwmCommand { std::int16_t left{},right{}; };
inline PwmCommand to_pwm(Time now,const Output& out,const Sensors& authority,std::uint16_t full_scale,
                         Time max_output_age,Time max_ack_age) {
    if(!full_scale||full_scale>32767||out.status!=Status::Running||!out.generation||
       !fresh(out.generated_at,now,max_output_age)||!fresh(authority.ack_at,now,max_ack_age)||
       !authority.authorized||authority.stop||authority.maintenance||out.generation!=authority.generation||
       !std::isfinite(out.duty.left)||!std::isfinite(out.duty.right)||peak(out.duty)>1)return {};
    return {static_cast<std::int16_t>(std::lround(out.duty.left*full_scale)),
        static_cast<std::int16_t>(std::lround(out.duty.right*full_scale))};
}
} // namespace motion::skills
