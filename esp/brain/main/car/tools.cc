#include "mcp_server.h"
#include "runtime.h"
#include "throttle.hpp"
#include "board.h"
#include "audio_codec.h"

namespace brain {
void AddTools(McpServer& mcp) {
    mcp.AddTool("self.car.move",
        "Điều khiển xe khi người dùng ra lệnh rõ ràng. forward: tiến, backward: lùi, left/right: quay tại chỗ. "
        "forward_left/right: tiến rẽ, backward_left/right: lùi rẽ theo hướng đầu xe, pivot_left/right: quay quanh một bên. "
        "Nếu chỉ yêu cầu quay trái hoặc phải, dùng left hoặc right. Khi hỏi, phủ định hoặc mơ hồ, không gọi move. "
        "speed là mức ga 0 đến 100 phần trăm, mặc định 15. duration từ 100 đến 10000 ms, mặc định 3000. "
        "Cần chế độ AI và lượt nghe mới. Đã xếp hàng chưa xác nhận xe đã chạy.",
        PropertyList({Property("action", kPropertyTypeString).SetMaxLength(16),
            Property("speed", kPropertyTypeInteger, kDefaultThrottlePercent, 0, 100),
            Property("duration", kPropertyTypeInteger, simple::kAiDefaultDurationMs, 100, simple::kAiMaxDurationMs)}),
        [](const PropertyList& p) -> ToolResult {
            const auto& action = p["action"].value<std::string>();
            simple::Action command;
            if (!simple::parse_action(action.c_str(), command) || command == simple::Action::Neutral)
                return std::unexpected("unknown movement action; use self.car.stop to stop");
            const int duty_percent = ThrottleToDutyPercent(p["speed"].value<int>());
            if (!Runtime::Get().Move(p.driving_context(), command,
                    duty_percent, p["duration"].value<int>()))
                return std::unexpected("Driving context expired/unavailable; select AI and explicitly start fresh listening");
            return std::string(R"({"queued":true,"hardware_ack":false})");
        });
    mcp.AddTool("self.car.stop", "Dừng xe ngay và chuyển về chế độ thủ công.", PropertyList(),
        [](const PropertyList&) -> ReturnValue {
            Runtime::Get().Stop();
            return std::string(R"({"queued":true,"hardware_ack":false})");
        });
    mcp.AddTool("self.car.get_state", "Đọc chế độ, duty mục tiêu và số đếm encoder từ Motion.", PropertyList(),
        [](const PropertyList&) -> ReturnValue { return Runtime::Get().StateJson(); });
    mcp.AddTool("self.get_device_status", "Đọc trạng thái mạng và loa.", PropertyList(),
        [](const PropertyList&) -> ReturnValue { return Board::GetInstance().GetDeviceStatusJson(); });
    mcp.AddTool("self.audio_speaker.set_volume", "Đặt âm lượng loa từ 0 đến 100.",
        PropertyList({Property("volume", kPropertyTypeInteger, 0, 100)}),
        [](const PropertyList& p) -> ReturnValue {
            Board::GetInstance().GetAudioCodec()->SetOutputVolume(p["volume"].value<int>());
            return true;
        });
}
} // namespace brain
