# Firmware Motion

[README cảm biến V4](../sensors/README.md) ghi nhiệm vụ, thông số và cách đấu
của siêu âm, VL53L0X, MPU và encoder trên xe.
[Thư mục phản xạ](reflex/README.md) giải thích cách xem quy tắc hướng, thời hạn
và các pha né, cùng cách đọc dữ liệu khi đo.

`runtime` owns Control/SPI/UART và mailbox. `web` HTTP/WS, snapshot/JSON ngoài
đường deadline. `main` khởi tạo AP+STA; lái xe chỉ AP, không xóa NVS khi init lỗi.
`network_activity.hpp` là predicate C++ thuần dùng chung với host test: intent
Waking/Reversing vẫn bận dù PWM0; giữ kiểm pending/OTA và STA đã online.

Bản thử đề-pa trên nhánh cảm biến bật profile mũ trong `sdkconfig.defaults`
với gain 140% và tau 150 ms. Mức đỉnh tính từ duty đích, có giới hạn 100%
và giữ tỷ lệ duty trái/phải. Ví dụ lệnh thẳng 46% cho đỉnh khoảng 64,4%,
ở trên mốc đo 60% khoảng 41 ms theo mô hình. Thử trên xe cùng VM và mặt
sàn để hiệu chỉnh lại. STOP, nhả nút và timeout vẫn ưu tiên đưa duty về 0.
Web hiển thị cấu hình trong “Thông tin kết nối & chẩn đoán”. Với checkout
đã có `sdkconfig`, mở mục “AW-Car experimental startup” trong `menuconfig`
để đồng bộ ba giá trị với `sdkconfig.defaults` trước khi build.

Bản thử VL53L0X dùng I²C 100 kHz trên SDA GPIO11 và SCL GPIO12, địa chỉ
7 bit `0x29`. Task `laser_diag` chạy ưu tiên thấp trên core 0 và đọc
khoảng cách độc lập với đường điều khiển. Giữ VM ngắt khi kiểm trên bàn.

`awcarctl.py info motion` và `logs motion` trả về `tof_ack` cho phản hồi
I²C, `tof_status` cho trạng thái và `tof_mm` cho khoảng cách hợp lệ.
`tof_status` bằng 0 khi có mẫu hợp lệ. Giá trị dương là mã RangeStatus
của ST. Mã âm gồm -1 đang khởi tạo, -2 lỗi bus, -3 chưa ACK, -4 lỗi khởi
tạo sensor, -5 lỗi khi đọc và -6 mẫu quá hạn. Khoảng cách là `null` khi mẫu không hợp lệ.
Driver dùng ST API qua [component ESP-IDF](https://github.com/nallyn1972/vl53l0x/tree/108d39933303cbdb68a61e72dceda1e7d6c76b76)
đã khóa revision trong manifest.

Dashboard nhận STATUS ở 10 Hz và kèm số đo cảm biến mỗi 500 ms. Hai tác vụ
I²C chạy ở core 0, bên ngoài vòng điều khiển. VL53L0X đo từng lần trên I²C0,
SDA11/SCL12. MPU dùng I²C1 riêng trên SDA6/SCL7, thử 0x68 trước rồi 0x69
và đọc mỗi 100 ms với thang
±2 g và ±250 °/s. Hai TCRT5000 dùng DO trái GPIO8 và DO phải GPIO9, chỉ
hiển thị mức logic cho đến khi xác nhận cực tính trên xe. Khi cảm biến
không trả mẫu hoặc mẫu quá hạn, Web hiển thị trạng thái thay cho số cũ.

Driver nhận MPU6050 (mã 0x68) và MPU6515 (mã 0x74) theo
[bảng thanh ghi trong driver Linux](https://github.com/torvalds/linux/blob/master/drivers/iio/imu/inv_mpu6050/inv_mpu_core.c).
Log quản trị có `mpu_id` và `az` (gia tốc trục Z, mg) để kiểm tra mà không cần USB.
Địa chỉ I²C phụ thuộc AD0, độc lập với mã WHO_AM_I.

HC-SR04 dùng ba giắc PCB V4 có chia áp ECHO. Chân Motion lần lượt là U19 trước
TRIG GPIO1/ECHO GPIO15, U20 trái GPIO2/GPIO16 và U21 phải GPIO21/GPIO4.
Một task ưu tiên thấp trên core 0 phát TRIG lần lượt, cách nhau ít nhất khoảng
65 ms. MCPWM capture đo hai cạnh ECHO, task chờ tối đa khoảng 30 ms mỗi lượt.
Khung Web STATUS có `sensors.ultrasonic.front/left/right`, mỗi kênh gồm
`status` và `mm` khi mẫu hợp lệ. Khoảng cách ước tính theo vận tốc âm ở 20 °C.
Mỗi mục hiển thị riêng lỗi ECHO hoặc mẫu quá hạn. Theo lựa chọn người dùng,
mọi mẫu lỗi, thiếu hoặc quá hạn đều được bỏ qua trong điều khiển; xe vẫn có thể
chạy khi dây tuột hoặc cảm biến mất nguồn.
Xung ECHO đã lên nhưng chưa xuống khi hết cửa sổ 30 ms cũng được phân loại
là không ECHO, vì một số module giữ mức cao khi không có vật trong tầm;
xung hoàn chỉnh tương ứng trên 4 m cũng tính là không ECHO; xung dưới 20 mm
vẫn hiển thị bất thường. Các trạng thái không đo được không chứng minh có
khoảng trống và không tạo số đo giả trên Web.

Bật **Bật né tránh** trong Manual, rồi giữ **Tiến** hoặc phím **W**. Motion
chọn hướng né trong lúc giữ. Nhả Tiến hoặc W để dừng.
Khi tiến, lịch U19 → U20 → U19 → U21 đưa chu kỳ đo phía trước về khoảng
130 ms. Khi tìm lối hoặc đứng chờ lối, trở về lịch đều ba kênh. Mẫu trước hợp lệ ở ngưỡng
đã chọn trở xuống kích hoạt dừng và tìm lối. Motion đợi ACK PWM 0, gyro báo
yên và mẫu mới trước mỗi bước. Nếu phía trước có mẫu mới đạt ngưỡng cộng
50 mm hoặc không có mẫu trước dùng được, xe tiếp tục tiến sau lượt đo có
giới hạn. Xem [luồng tìm lối và điều kiện lùi](reflex/README.md).

Nhả nút, STOP, mất kết nối hoặc quá 250 ms không nhận lệnh giữ sẽ hủy lượt
né. Nếu đang tiến hoặc né mà 50 ms không có ACK SPI hợp lệ, Motion cắt lệnh
và yêu cầu nhấn lại. Tất cả các pha dùng duty quy đổi từ thanh ga hiện tại;
đề-pa được dùng cả trong tự lùi và tự xoay tìm đường.
Thời gian chờ, duty và khoảng hở khi xoay
cần đo trên xe để chốt. Chỉ khi bật Né tránh,
Motion chặn lùi bằng VL53L0X phía sau khi mẫu hợp lệ chạm ngưỡng. Mọi mẫu lỗi,
mất kết nối hoặc quá hạn được bỏ qua theo lựa chọn người dùng; không có chứng cứ
rằng phía sau trống. Lùi có bảo vệ dùng ga và đề-pa như lái tay. Khi tắt Né tránh,
Manual giữ ga và đề-pa bình thường cho cả bốn hướng.

Trong xoay tại chỗ do người lái yêu cầu có bảo vệ, lịch siêu âm luân phiên trái/phải với khoảng
65 ms mỗi lượt; siêu âm trước không được cập nhật trong suốt lượt xoay. Khi
thoát xoay, lịch trở lại bình thường. Xoay tay chỉ kiểm bên cùng hướng; lệnh
kết hợp kiểm vùng ứng với hướng yêu cầu và ưu tiên hơn tự né. Khi bị chặn,
đứng đo lại và tiếp tục lệnh đang giữ nếu không còn mẫu hợp lệ chặn hướng.
Không thêm thời gian chờ mẫu riêng khi đổi hướng. STOP, nhả nút, mất lệnh
và mất ACK FPGA vẫn có hiệu lực.

Motion ưu tiên xoay về bên có số đo mới xa nhất trên ngưỡng, rồi thử bên
không có mẫu dùng được. Chỉ bên cùng hướng tự xoay có mẫu hợp lệ <= ngưỡng
chung mới chặn/cắt bước; bên đối diện không veto. Giữ bảo vệ độc lập U19
hợp lệ <=200 mm cho tự xoay (điểm cần review). Nếu còn bí, Motion xét tự lùi một bước khi VL không có mẫu dùng
được hoặc mẫu mới hợp lệ trên ngưỡng cộng 100 mm. Trong bước lùi, mẫu hợp lệ
<= biên này cắt dừng. Sau đó xe dừng và
đo lại. Xoay dùng duty thanh ga, envelope đề-pa Manual, mốc cắt thử 200 ms.
Không cắt chỉ vì U19 vừa báo xa/không dùng được trong lúc xoay; xét tiến sau
settle và khảo sát. Tự lùi giữ envelope và mốc cắt 150 ms tính từ lúc vào pha.
Không gia hạn vì thức driver hoặc đợi ACK. Ngân sách 3 giây chỉ giới hạn
mỗi đợt tìm lối. Khi hết ngân sách hoặc bị chặn, Motion đứng đo tiếp nếu lệnh
giữ còn hợp lệ, giữ lịch sử thử hướng để tránh xoay/lùi lặp. Hướng chưa thử
vừa khả dụng có thể mở đợt mới; trước đủ xa sau settle thì tiến tiếp.
MPU quá hạn cắt tự xoay/lùi và chặn bước tiếp cho đến khi đủ điều kiện settle.

Thông tin quản trị `info motion` trả về `avoid` (pha và động tác), `us_mm`
(U19/U20/U21, 0 là thiếu mẫu hợp lệ hoặc quá hạn), `us_status`, `us_age_ms`, `pwm_ack` (trái/phải),
`clearance_cm` và `blocked_ranges` (bit trước, trái, phải, sau).
Dùng cùng `driver_gpio` để quan sát thử trên bàn. `spi_diag` có số khung
đạt và số lỗi theo ba loại gồm I/O driver, khung không hợp lệ và ACK sai seq.
Ba loại lỗi cũng xuất hiện trong bảng chẩn đoán Web. Bản thử giữ SPI ở 1 MHz
với định thời CS hiện hành. Chỉ lượt Né tránh đang hoạt động mới nhận thông báo
mẫu mới vào vòng điều khiển. Cảm biến vẫn cập nhật Web khi lái tay. Xem
[mô phỏng Python](../../../utils/README.md) để đối chiếu các tình huống.

Bảng `/#latency` dùng trực tiếp STATUS của trang và cùng kết nối WebSocket.
Khi đo, trình duyệt gắn mã vào lệnh đầu. Motion đối chiếu ACK từ giao dịch
SPI trước đó với lệnh đã đánh dấu, rồi báo task Web gửi ACK chủ động qua
`httpd_queue_work`. Gói kiểm tra sau 100 ms và STATUS 10 Hz là đường dự phòng.
Bảng đo hiển thị thời gian Motion nhận lệnh đến ACK, RTT của gói kiểm tra
và tuổi ACK tại lúc trả lời nếu mẫu đến qua gói đo gọn.
Motion dùng `WIFI_PS_NONE` để ưu tiên độ trễ, với chi phí tăng tiêu thụ điện.
Xem [Wi-Fi modem sleep của Espressif](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/wifi-driver/wifi-performance-and-power-save.html).
`awcarctl.py info motion` có địa chỉ MPU và bộ đếm mở/đóng, nhận/gửi STATUS,
lỗi gửi/nhận WebSocket. Sau khi quá hạn hoặc ngắt bất thường, trang xóa thao
tác giữ và cho kết nối lại. Khi trang khác tiếp quản, tab cũ chờ người dùng.
Tham khảo [WebSocket CloseEvent](https://developer.mozilla.org/en-US/docs/Web/API/CloseEvent/code)
và [quản lý phiên HTTP của ESP-IDF](https://docs.espressif.com/projects/esp-idf/en/v6.0.2/esp32/api-reference/protocols/esp_http_server.html).
