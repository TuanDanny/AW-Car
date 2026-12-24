# Brain–Motion integration

`ai_context.hpp` là policy portable giữ generation theo phiên cloud thực;
MCP chụp context tại ingress rồi sao chép vào arguments trước callback queue.
`runtime` sở hữu UART1/parser/status5Hz/STOP và một mục tiêu MOVE thay thế.
`tools.cc` đăng ký ba tool xe và các tool audio/status tối thiểu.

MOVE dùng parser action chung cho mười động tác. AI và Web dùng cùng thang
Thanh ga, mặc định Brain V2 là 15% tương ứng duty mục tiêu 69%. Đây là giá
trị mặc định riêng của Brain, không tự cập nhật theo thanh ga Web; frontend
hiện tại khởi tạo ở 1%. MCP và PTT mặc định 3 giây; thời lượng chỉ định tối đa 10 giây. Brain đổi ga sang duty một lần trước UART; Motion chuyển duty sang
tick, có thể áp dụng đề-pa. Phiên bản Motion trên xe chưa được xác minh.
Quy đổi diễn ra trước khi gửi lệnh UART với context/generation của phiên.
Các câu nói/pinyin ở `../../../../docs/voice-commands.md`.
