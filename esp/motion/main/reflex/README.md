# Phản xạ né vật cản trên Motion

| Phần | Nơi review |
| --- | --- |
| Cảm biến nào tham gia từng lệnh, cách dùng mẫu quá hạn | [ranges.hpp](ranges.hpp) |
| Tuổi mẫu, thời hạn lệnh giữ, chờ xe dừng và giới hạn từng bước | [timing.hpp](timing.hpp) |
| Trạng thái của một lượt né và giao diện với vòng điều khiển | [front_avoidance.hpp](front_avoidance.hpp) |
| Tiến và xét ngưỡng theo lệnh lái | [front_avoidance.cpp](front_avoidance.cpp) |
| Chọn bên, thử xoay và lùi khi tìm lối | [recovery.cpp](recovery.cpp) |
| Nguồn mẫu, kết nối FPGA và thứ tự ưu tiên lệnh | [runtime.cpp](../runtime.cpp) |

Quay phải tại chỗ kiểm cả hai bên. Tiến rẽ phải và quay quanh bánh phải kiểm
trước và phải. Lùi với đầu xe quay phải kiểm sau và trái. Hai cảm biến xiên
45° cung cấp khoảng cách theo hướng nhìn của chúng. Thân xe có thể quét qua
vùng ngoài hai hướng nhìn này khi quay tại chỗ.

Khi giữ Tiến với Né tránh, vật trước ở ngưỡng hoặc gần hơn kích hoạt một lượt
tìm lối. Motion chờ ACK PWM 0, ít nhất 250 ms và hai mẫu gyro báo yên. Mẫu dùng
để chọn hướng phải bắt đầu sau khi chờ xong. Xe tiếp tục tiến nếu mẫu trước hợp
lệ đạt ngưỡng cộng 50 mm, hoặc mẫu trước mới báo không ECHO/tín hiệu yếu theo
chính sách thử nghiệm. Nếu đang xoay mà nhận mẫu trước như vậy, cắt bước xoay,
chờ ACK 0/gyro yên và đo lại trước khi tiến. Mẫu lỗi chung, mất mẫu hoặc quá hạn
không được dùng để thoát lượt tìm lối đã bắt đầu. Không ECHO không chứng minh
đường trống; xe có thể va chạm nếu vật không phản hồi.

1. Xét bên chưa thử có số đo hợp lệ xa nhất trên ngưỡng. Nếu hai số bằng nhau,
   thử trái trước. Mỗi bên được thử một lần trước khi xét lùi.
2. Nếu hết bên có số đo phù hợp, xét bên chưa thử có mẫu mới báo không ECHO
   hoặc tín hiệu yếu. HC-SR04 hiện có trạng thái không ECHO. Trạng thái tín
   hiệu yếu trong module dành cho nguồn mẫu có thể phân loại riêng. Xoay cần
   mẫu trước hợp lệ. Vật đo được ở 200 mm trở xuống trước hoặc ở hai bên chặn
   bước xoay.
3. Nếu hết đường xoay, chỉ lùi một bước khi VL53L0X có mẫu mới, hợp lệ, lớn
   hơn ngưỡng đã chọn cộng 100 mm. Motion kiểm lại VL trong lúc lùi và cắt
   nếu thiếu mẫu hợp lệ hoặc không còn đủ khoảng cách. Sau lùi, dừng đo lại và
   cho phép xét lại hai bên.

Mỗi bước dùng duty từ thanh ga, bỏ đề-pa và yêu cầu cắt sau tối đa 75 ms.
Ngân sách 3 giây tính từ lúc bắt đầu dừng tìm lối và bao gồm thời gian đo lại.
Khi chưa có bước phù hợp, xe đứng đo tiếp trong ngân sách còn lại. Hết thời
gian, xe giữ dừng cho tới khi nhả lệnh.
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
