# Phòng thử xe ảo 2D

Chạy từ gốc repo sau khi cài Python 3 và một compiler C++17.

```powershell
python -m pip install aiohttp
python test/vehicle_sim/server.py
```

Mở http://127.0.0.1:8788. Dashboard thật nằm ở khung bên phải. Chọn Manual,
bật Né tránh, mở điều khiển ngang rồi giữ nút hoặc dùng WASD. Chỉ mở một
dashboard để điều khiển. Browser regression kiểm cockpit desktop và mobile ngang.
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
Timestamp bắt đầu đo dùng cho điều khiển (<=250 ms cho cả sonar/VL).
Sonar hiển thị đến 750 ms từ lúc bắt đầu đo; VL hiển thị đến 800 ms từ lúc
công bố mẫu (sampled_us, thời điểm tick thực sự publish). Các mốc đều bao gồm
đúng giới hạn; VL lỗi giữ mã lỗi, chỉ mẫu status 0 chuyển stale. ToF có lịch
riêng, giả định 33 ms đo + 100 ms nghỉ, giới hạn tia 1,2 m; gyro giả lập mỗi 100 ms và
hai mẫu yaw-rate yên liên tiếp. Host timer có jitter, không phải lịch ESP32.
Tia ngoài tầm không trả khoảng cách cực đại giả. Mất ECHO HC-SR04 khác VL lỗi;
stale/lỗi không có số đo hợp lệ trên dashboard. Trường WeakSignal chỉ là
giả lập chất lượng, driver HC-SR04 thật chưa đo cường độ tín hiệu riêng.

## Chính sách Manual và giới hạn

Xem [reflex README](../../esp/motion/main/reflex/README.md). Khi bật Né tránh:
Tiến bị chặn ở ngưỡng, dừng chờ ACK 0/gyro yên >=250 ms, thu mẫu mới rồi chọn
bên hợp lệ xa nhất trên ngưỡng, tiếp đến bên không có số đo dùng được nếu cần.
Trước và trong bước tự xoay, chỉ mẫu hợp lệ bên cùng hướng <= ngưỡng
chung chặn/cắt bước; bên đối diện, trước và VL không veto, kể cả U19 <=200 mm.
Mẫu không dùng được bị bỏ qua theo chính sách thử nghiệm.
Mỗi bước xoay có deadline thử 200 ms từ entry, dùng đề-pa Manual; đánh giá lại
sau dừng. Mọi số đo/trạng thái U19 trong bước không tự cắt xoay. Log lưu
thêm các cạnh đổi dấu/zero PWM, driver và ACK giữa hai mẫu định kỳ 50 ms.
Sáu cảnh xoay trái/phải tại ga 1/50/100 ghi góc mô hình tại mốc cắt PWM;
không phải góc đo trên xe thật.
Mỗi hướng trái/phải/sau có lịch sử thử riêng. Sau một bước đã dùng, một chu kỳ
đóng (<= ngưỡng hướng) rồi mở (>= ngưỡng hướng+150 mm) được xác nhận mới cấp
quyền thêm một bước. Mỗi nửa chu kỳ cần acquisition hợp lệ, timestamp độc lập
trải ít nhất 100 ms khi dừng khảo sát; không cấp quyền do tick lặp, mẫu lỗi,
thời gian PWM hay hết ngân sách. Ngưỡng hướng sau là ngưỡng chọn+100 mm.
Riêng lần xoay đầu tiên dùng mẫu đo hợp lệ còn cho phép một lần thử lại nếu
khoảng cách tăng >=150 mm so với lúc thử và đạt ngưỡng mở. Sau đó chỉ theo chu
kỳ đóng/mở; không áp dụng ngoại lệ này cho probe hay lùi. Không xóa lịch sử chỉ
vì ra lệnh lùi. Ngân sách đợt tìm đường <=3 s, không giới hạn lượt giữ hợp lệ.
Tiến với khoảng cách trước đo hợp lệ >= ngưỡng+50 mm liên tục 1 s vẫn làm mới
lịch sử. Các ngưỡng thử lại chưa hiệu chuẩn. Nhiễu dài giả dạng một chu kỳ hợp
lệ có thể kích hoạt một bước như vật thật; xem phản ví dụ trong
[review Manual](../../docs/continuous-manual-review.md).
Sau settle và thu mẫu có giới hạn, cho phép Tiến nếu trước không có số đo
dùng được hoặc mẫu mới hợp lệ >= ngưỡng +50 mm. Bước lùi đầu được phép nếu VL
không dùng được hoặc mẫu mới hợp lệ > ngưỡng +100 mm; bước lùi lặp cần quyền
chu kỳ nêu trên. Mẫu hợp lệ <= ngưỡng+100 mm vẫn cắt bước.
Tự lùi có đề-pa theo cấu hình Manual 140%/150 ms và giới hạn pha 150 ms;
không nối tiếp bước khi chưa dừng/đo lại, không đổi thời hạn 3 s. Bài browser
kiểm ba mức thanh ga và nhả nút/STOP/mất ACK giữa bước lùi. Mô hình bánh
không có ma sát tĩnh hoặc giới hạn dòng thật nên không xác nhận breakaway.
Lùi/tiến/rẽ do người lái yêu cầu vẫn dùng guard_sample hiện hành: bỏ qua mẫu
lỗi/thiếu/yếu/không ECHO/quá hạn, chặn mẫu hợp lệ <= ngưỡng theo hướng liên quan.
Không ECHO có thể là mất nguồn hoặc tuột dây. Xe có thể va chạm; không coi
fail-open là bảo vệ va chạm. Mô phỏng có ca phản chứng giữ nguyên vật và làm
mất mẫu trước: ghi collision_seen như nguy cơ dự kiến, không tính vào PASS né vật.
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
mất mẫu từng bên khi bên còn lại gần hoặc xa ngưỡng, ca đối xứng tự xoay
với vật bên đối diện, và tiêm mẫu hợp lệ cùng/đối diện giữa bước đang có PWM,
tự lùi với VL mất mẫu hoặc chuyển lỗi, ma trận lỗi bốn kênh, mất ACK, mất heartbeat,
nhả nút/STOP giữa bước, mất WS,
và tám hướng lái với Né tránh bật/tắt. Điều khiển qua dashboard thật, lấy
log qua HTTP, không điều khiển board. CSV/summary trong `build/vehicle-sim-test/`.
Hồi quy thời gian xác định riêng: `python utils/front_avoidance_sim.py`;
dashboard chuẩn: `python utils/simulator.py --port 8783` rồi
`python test/browser/test_dashboard.py --port 8783`.

API thử nghiệm: POST /api/settings với `{"faults":{"front":true}}` cho no_echo;
các kênh sonar nhận "weak", "unavailable", "stale" để phân biệt lỗi. "stale"
giữ mẫu cũ không công bố mẫu mới. VL true mô phỏng không ACK (-3), weak mã 2,
unavailable mô phỏng lỗi đọc (-5); tia ngoài tầm dùng mã invalid đại diện 255,
không mô phỏng nguyên nhân vật lý hoặc thời gian retry I2C 1 s. "spi":true mất
ACK, "hold":true bỏ drive ở điểm sau parse WebSocket/trước mailbox. Tắt lỗi
bằng false. Hold drop không mô phỏng TCP/Wi-Fi thật. Reply thử nghiệm chỉ
xác nhận đã nhận ở host; không phải PWM ACK.

Log CSV mỗi khoảng 50 ms và khi có input/đổi pha, tối đa 12.000 dòng RAM:
command_event/serial, input, receive_us, max_drive_gap_us, timestamp và
quality từng range, pha, PWM, driver, ACK PWM/seq/age, số lỗi SPI, pose và
collision_seen. Mốc host monotonic; có thể gộp nhiều sự kiện cùng tick.
`*_mm` là giá trị hiển thị (rỗng khi không hợp lệ), `*_raw_mm` là mẫu lưu thô,
`*_at_us` bắt đầu, `*_sampled_us` công bố, `*_control_valid` cho điều khiển;
`rear_status_code` là mã dashboard. Test thời hạn chính xác đến microsecond
kiểm logic telemetry; browser/host có jitter, không chứng minh nhịp ESP32.
Endpoint `/api/trace` và file `*.trace.json` bổ sung timeline input/WS,
seq/generation, enqueue/consume, PWM/ACK; xem [Lease lab](../lease_lab/README.md).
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
