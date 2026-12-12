# Phòng thử xe ảo 2D

Chạy từ gốc repo sau khi cài Python 3 và một compiler C++17.

```powershell
python -m pip install aiohttp
python test/vehicle_sim/server.py
```

Mở http://127.0.0.1:8788. Dashboard thật nằm ở khung bên phải. Chọn Manual,
bật Né tránh và giữ nút hoặc dùng WASD. Chỉ mở một dashboard để điều khiển.
Bấm sa bàn để thêm hoặc xóa vật cản, chọn lỗi giả lập, tải CSV hoặc đặt lại xe.
Dùng `--port` nếu cổng mặc định đang bận. Server chỉ nghe localhost.

## Phần dùng đúng source và phần giả định

Dashboard là HTML/JS Motion hiện hành. Cùng một đối tượng `simple::Control`
trong fixture `test/sim_api.cpp` nhận lệnh và xuất trạng thái/PWM; không có
Control thứ hai chỉ để hiển thị. FrontAvoidance, recovery, guard_sample, startup
envelope và UltrasonicSchedule dùng đúng C++ firmware. Fixture không chạy
Runtime ESP-IDF, driver, UART thật, FreeRTOS hay SPI điện; WebSocket trên localhost
dùng handler host. ACK tổng hợp xác nhận lệnh trước; lỗi SPI trên panel là mất
phản hồi ACK, giả định lệnh gửi vẫn đến FPGA, không phải mất transfer. Model
dùng duty gửi và STBY từ Control; ACK cuối được ghi riêng, không giả ACK hiện tại.

Sa bàn: x tiến khi heading=0, y trái, chiều quay trái dương; Canvas đổi trục y
để U20 hiển thị đúng trái. U19 0°, U20 +45°, U21 -45°, VL giả định 180°.
Tia xuất phát từ tâm, không mô hình chùm tia, độ nhô, điểm mù hoặc phản xạ góc.
Tốc độ bánh cực đại 0,45 m/s, hằng số đáp ứng 0,15 s, track 0,13 m, thân
26 x 13 cm và vệt va chạm tròn ngoại tiếp đều là giả định, chưa đo. Khi chạm,
model giữ vị trí và đặt tốc độ 0, không mô phỏng lực va chạm hay trượt bánh.
Tích phân dùng thời gian host nhưng giới hạn bước 30 ms: có thể đánh giá thiếu
quãng đường khi host bị treo. Không dùng kết quả làm số đo khoảng dừng xe thật.

Siêu âm lấy lịch ưu tiên C++ (đều 3 kênh, ưu tiên trước khi tiến, ưu tiên hai
bên khi quay), slot khoảng 66 ms, thời gian bay theo 343 m/s hoặc timeout 30 ms.
Timestamp là lúc bắt đầu đo; công bố khi ECHO kết thúc. ToF có lịch riêng, giả
định 33 ms đo + 100 ms nghỉ, giới hạn tia 1,2 m; gyro giả lập mỗi 100 ms và
hai mẫu yaw-rate yên liên tiếp. Host timer có jitter, không phải lịch ESP32.
Tia ngoài tầm không trả khoảng cách cực đại giả. Mất ECHO HC-SR04 khác VL lỗi;
stale/lỗi không có số đo hợp lệ trên dashboard. Trường WeakSignal chỉ là
giả lập chất lượng, driver HC-SR04 thật chưa đo cường độ tín hiệu riêng.

## Chính sách Manual và giới hạn

Xem [reflex README](../../esp/motion/main/reflex/README.md). Khi bật Né tránh:
Tiến bị chặn ở ngưỡng, dừng chờ ACK 0/gyro yên >=250 ms, thu mẫu mới rồi chọn
bên hợp lệ xa nhất trên ngưỡng, tiếp đến bên báo no_echo/weak mới nếu cần.
Mỗi bước xoay <=75 ms theo yêu cầu phần mềm, bỏ đề-pa, đánh giá lại sau dừng.
Mỗi bên thử một lần trước khi xét tự lùi; tổng lượt tìm đường <=3 s.
Khi phía trước báo no_echo/weak **mới sau dừng**, cho phép Tiến theo chính sách
thử nghiệm; không suy rằng đường trống. Lỗi chung/stale/mất mẫu không giải
phóng lượt tìm đường. Tự lùi chỉ khi VL mới hợp lệ > ngưỡng +100 mm, kiểm lại
trong bước lùi. Lùi/tiến/rẽ do người lái yêu cầu vẫn dùng guard_sample hiện
hành: bỏ qua mẫu lỗi/thiếu/quá hạn, chặn mẫu hợp lệ <= ngưỡng theo hướng liên quan.
Tắt Né tránh không thay đổi Manual. STOP/nhả/mất kết nối/lease/ACK vẫn ưu tiên.

AI và sáu Motion Skills không thay đổi trong lượt này. Khi Manual được chấp
nhận, thiết kế dùng chung phép kiểm hướng và dữ liệu mẫu, nhưng giữ deadline
AI gốc 100–3000 ms (0 = 3000), generation, Brain/cloud/FPGA và STOP. Không gọi
Manual để né trong AI hoặc gia hạn deadline qua từng bước. Chưa bật reflex AI.

## Cảnh thử và log

Từ gốc repo, mở server rồi chạy với Playwright Chromium đã cài:

```powershell
python test/vehicle_sim/check_lab.py --url http://127.0.0.1:8788
```

Chỉ chạy vào phòng thử riêng, không cùng dashboard người khác: script đặt lại
xe/vật cản và chiếm WebSocket. Dùng `--port 8798` cho server và URL tương ứng
nếu 8788 đang chạy. Script tạo các cảnh trống, trước có vật và hai bên xa
khác nhau (cả trái/phải), trước chuyển no_echo, hai bên chặn/hết thời gian,
tự lùi rồi VL lỗi, mất ACK, mất heartbeat, nhả nút/STOP giữa bước, mất WS,
và tám hướng lái với Né tránh bật/tắt. Điều khiển qua dashboard thật, lấy
log qua HTTP, không điều khiển board. CSV/summary trong `build/vehicle-sim-test/`.
Hồi quy thời gian xác định riêng: `python utils/front_avoidance_sim.py`;
dashboard chuẩn: `python utils/simulator.py --port 8783` rồi
`python test/browser/test_dashboard.py --port 8783`.

API thử nghiệm: POST /api/settings với `{"faults":{"front":true}}` cho no_echo;
các kênh sonar nhận "weak", "unavailable", "stale" để phân biệt lỗi. "stale"
giữ mẫu cũ không công bố mẫu mới. "rear":true là VL invalid, "spi":true mất
ACK, "hold":true bỏ drive ở điểm sau parse WebSocket/trước mailbox. Tắt lỗi
bằng false. Hold drop không mô phỏng TCP/Wi-Fi thật. Reply thử nghiệm chỉ
xác nhận đã nhận ở host; không phải PWM ACK.

Log CSV mỗi khoảng 50 ms và khi có input/đổi pha, tối đa 12.000 dòng RAM:
command_event/serial, input, receive_us, max_drive_gap_us, timestamp và
quality từng range, pha, PWM, driver, ACK PWM/seq/age, số lỗi SPI, pose và
collision_seen. Mốc host monotonic; có thể gộp nhiều sự kiện cùng tick.
Trong lượt thử 12/12/2026 trên localhost, giữ 6 s đạt, gap lớn nhất 126 ms.
Chặn heartbeat tái hiện lease_expired sau 252 ms, SPI errors không tăng.
Mất ACK cho ack_lost với tuổi ACK 61 ms ở tick host; không đo được thời gian
điện thực trên board từ số này. Lease 250 ms, ACK 50 ms không thay đổi.

Lỗi giữ thật chưa được định danh: cần trace điện thoại send/skip/bufferedAmount,
pointer/visibility/generation, Motion WS receive/reject, mailbox command_us và
probe_us, renew/lease, tuổi ACK và PWM/STBY. Ghép theo seq/ID, không trừ clock
khác nhau; ghi buffer giới hạn ngoài control loop. Cần đo vị trí/góc mở cảm biến,
vùng quét/điểm mù, gyro, tốc độ/duty, coast/quãng dừng trên xe. Một OUT mỗi bên
cho số đếm không dấu, không suy chiều từ PWM. Không OTA/flash hay đổi Brain.
