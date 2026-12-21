# Brain–Motion integration

`ai_context.hpp` là policy portable giữ generation theo phiên cloud thực;
MCP chụp context tại ingress rồi sao chép vào arguments trước callback queue.
`runtime` sở hữu UART1/parser/status5Hz/STOP và một mục tiêu MOVE thay thế.
`tools.cc` đăng ký ba tool xe và các tool audio/status tối thiểu.

MOVE dùng parser action chung cho mười động tác. AI và Web dùng cùng thang
Thanh ga, mặc định 1% tương ứng duty mục tiêu 64%, theo AW-Car main tại
`8b581ed` (thay đổi `99deabb`). MCP mặc định 3 giây; đường PTT mặc định
800 ms. Brain đổi ga sang duty một lần trước UART; Motion chuyển duty sang
tick, có thể áp dụng đề-pa. Phiên bản Motion trên xe chưa được xác minh.
Quy đổi diễn ra trước khi gửi lệnh UART với context/generation của phiên.
Các câu nói/pinyin ở `../../../../docs/voice-commands.md`.
