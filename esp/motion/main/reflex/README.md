# Phản xạ né vật cản trên Motion

Bản thử tự hành AI: sau câu "Tự hành" trong chế độ AI, Motion dùng cùng phản xạ Tiến với ga mặc định của Brain và ngưỡng hiện tại. Tiếp tục đến STOP, đổi chế độ, lệnh AI mới hoặc mất liên kết; nếu không tìm được đường thì đứng chờ, không xóa lịch sử né. UART AutoStart có cùng payload AiMove, action Forward, duration 0; khung riêng phân biệt với AiMove thông thường. Dùng lại chính sách mẫu cảm biến hiện tại, cần thử nghiệm xe thật trước khi chạy trên sàn.

| Phần | Nơi review |
| --- | --- |
| Cảm biến nào tham gia từng lệnh, cách dùng mẫu quá hạn | [ranges.hpp](ranges.hpp) |
| Tuổi mẫu, thời hạn lệnh giữ, chờ xe dừng và giới hạn từng bước | [timing.hpp](timing.hpp) |
| Trạng thái của một lượt né và giao diện với vòng điều khiển | [front_avoidance.hpp](front_avoidance.hpp) |
| Tiến và xét ngưỡng theo lệnh lái | [front_avoidance.cpp](front_avoidance.cpp) |
| Chọn bên, thử xoay và lùi khi tìm lối | [recovery.cpp](recovery.cpp) |
| Nguồn mẫu, kết nối FPGA và thứ tự ưu tiên lệnh | [runtime.cpp](../runtime.cpp) |

Quay phải tại chỗ chỉ kiểm bên phải; quay trái chỉ xét trái. Tiến rẽ phải và quay quanh bánh phải kiểm
trước và phải. Lùi với đầu xe quay phải kiểm sau và trái. Hướng trục siêu âm đã chốt là U19 0°, U20 +45° và U21 −45°
so với hướng tiến, chiều trái dương. Các cảm biến cung cấp khoảng cách theo hướng nhìn của chúng. Thân xe có thể quét qua
vùng ngoài hai hướng nhìn này khi quay tại chỗ.

Khi giữ Tiến với Né tránh, vật trước ở ngưỡng hoặc gần hơn kích hoạt một lượt
tìm lối. Motion chờ ACK PWM 0, ít nhất 250 ms và hai mẫu gyro báo yên. Mẫu dùng
để chọn hướng phải bắt đầu sau khi chờ xong. Xe tiếp tục tiến nếu mẫu trước hợp
lệ đạt ngưỡng cộng 50 mm, hoặc không có số đo trước dùng được. Mẫu xa hoặc
không dùng được trong lúc xoay không còn kết thúc sớm bước xoay; chỉ xét tiến
sau khi cắt bước, ACK 0, gyro yên và đo lại. Chờ thu mẫu mới tối đa 250 ms sau settle; mẫu hợp lệ
trước lần quét không cấp phép bước mới. Nếu đã settle và mẫu trước mới đủ xa,
tiếp tục tiến ngay, không chờ mẫu hai bên. Mẫu quá hạn (>250 ms từ lúc bắt đầu
đo), mất mẫu, không ECHO, tín hiệu yếu và lỗi đều được bỏ qua khi xét hướng.
Đây là chính sách fail-open thử nghiệm, không phải chứng nhận đường trống:
không ECHO có thể do ngoài tầm, mất nguồn hoặc tuột dây; xe có thể va chạm.

1. Xét bên chưa thử có số đo hợp lệ xa nhất trên ngưỡng. Nếu hai số bằng nhau,
   thử trái trước. Mỗi bên đủ điều kiện được thử tối đa một lần trước khi xét lùi.
2. Nếu hết bên có số đo phù hợp, xét bên chưa thử không có số đo dùng được.
   HC-SR04 hiện có trạng thái không ECHO; tín hiệu yếu là chất lượng dành cho
   nguồn mẫu có thể phân loại riêng. Trước và trong mỗi bước tự xoay, chỉ
   U20 khi xoay trái hoặc U21 khi xoay phải được xét theo ngưỡng 300–700 mm:
   mẫu hợp lệ cùng hướng bằng hoặc dưới ngưỡng chặn/cắt bước. Bên đối diện
   không veto; mẫu cùng hướng không dùng được cho phép probe. Mặt nạ cơ hội
   khi đứng chờ cũng tách từng bên. U19 và VL phía sau không chặn/cắt xoay
   tại chỗ, kể cả U19 <=200 mm. U19 vẫn quyết định dừng Tiến và tiến lại
   sau khảo sát lúc dừng; VL vẫn quyết định bước lùi.
3. Nếu hết đường xoay, xét lùi một bước khi VL53L0X không có số đo dùng được
   hoặc mẫu mới hợp lệ lớn hơn ngưỡng đã chọn cộng 100 mm. Motion kiểm lại VL
   trong lúc lùi và cắt dừng nếu số đo hợp lệ không còn đủ khoảng cách;
   lỗi/mất mẫu không tự cắt bước. Sau lùi, dừng đo lại và xét lại hai bên.

Mỗi bước dùng duty từ thanh ga và envelope đề-pa Manual (gain 140%, tau 150 ms
trong cấu hình thử hiện tại). Xoay/Probe có mốc cắt thử 200 ms. Tự lùi dùng
120–250 ms theo khoảng cách hợp lệ gần nhất của ba siêu âm khi bắt đầu lùi.
Từ 20 cm trở xuống dùng 250 ms, tại ngưỡng chọn dùng 120 ms, giữa hai mốc
nội suy tuyến tính. Thời hạn được giữ cố định từ lúc vào pha, không tính lại khi driver
thức hoặc có ACK. Điều kiện dừng có thể cắt sớm; không đảm bảo có PWM nếu
toàn bộ bước bị bỏ lỡ. Đây là tham số thử, cần đo khởi động và quãng trôi
trên xe; xem [đối chiếu đường PWM](../../../../docs/reverse-startup-review.md).
Xem [đối chiếu tự xoay](../../../../docs/spin-startup-review.md). Không đo hoặc
khẳng định góc tối thiểu từ timer/ACK; gyro chỉ kiểm mẫu còn mới và hai mẫu
yên trên cả ba trục, chưa hiệu chuẩn bias hay hướng trục yaw.
Ngân sách 3 giây giới hạn một đợt tìm lối, không giới hạn lần giữ Tiến. Hết
ngân sách (`search_timeout`) hoặc bị chặn khi lùi (`search_blocked`), xe đứng
đo tiếp trong khi heartbeat hợp lệ. Sau settle, mẫu trước đủ xa cho phép tiến;
hướng chưa thử vừa trở nên khả dụng có thể mở đợt tìm lối mới. Không xóa lịch
sử thử hướng chỉ vì hết thời gian; tối đa một bước lùi và một lần thử mỗi bên
trước/sau lùi trong cùng lượt gặp vật cản. Cảnh không đổi không tạo vòng lặp.
MPU thiếu/mẫu quá hạn cắt bước tự né, không cho bước mới hoặc tiếp tục tiến
từ pha tìm lối cho tới khi ACK 0, thời gian settle và hai mẫu yên hợp lệ.
Lệnh kết hợp của người lái ưu tiên hơn tự né; nếu bị chặn (`guard_blocked`),
Motion kiểm lại hướng yêu cầu mỗi tick, tự cho đi khi mẫu không còn chặn.
Nhả hướng trong khi vẫn giữ Tiến trở lại luồng tự né. Không chờ riêng mẫu
cũ hơn 100 ms nếu nó vẫn hợp lệ theo ngưỡng tuổi 250 ms.
STOP, nhả nút, mất lệnh hoặc mất ACK đều xóa quyền tiếp tục di chuyển.

Mailbox giữ timestamp nhận heartbeat mới nhất độc lập với timestamp của probe
latency, để gói lặp không giữ nhầm thời hạn cũ khi probe đang chờ. Lease 250 ms
và watchdog ACK 50 ms không đổi. Xem [phòng thử](../../../../test/vehicle_sim/README.md)
để tái hiện riêng mất lệnh giữ trong khi SPI vẫn ACK; chưa xác định nguyên nhân
của log trên xe thật.

Mô phỏng dùng cùng nguồn C++ chạy trên Motion. Từ thư mục gốc chạy
`python utils/front_avoidance_sim.py`. Báo cáo thời gian và dấu vết từng pha
nằm trong `build/front-avoidance/`. Kiểm các pha `search_step`, `search_probe`
và `search_reverse`. Khi thử trên board, đối chiếu lệnh, pha,
`blocked_ranges`, `us_mm`, `us_status`, `us_age_ms` và ACK PWM. Muốn đo độ trễ
thực cần ghi riêng mốc nhận mẫu, đổi pha, gửi PWM và nhận ACK.
