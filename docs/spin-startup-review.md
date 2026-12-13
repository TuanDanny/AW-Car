# Thử cải thiện tự xoay Manual có Né tránh

## Bằng chứng và phạm vi

Nền `f3bfb3963a29644c998436d44a145023c39ce89a`, nhánh `codex/ultrasonic-sensors`.
`awcarctl.py info motion` chỉ đọc: Motion báo build `simplev1-09e019abf61e`,
OTA valid, idle, PWM/ACK 0/0, driver GPIO10 LOW, MPU ID 0x74 (MPU6515).
Version Git của image là `prototype-v2-21-g91d5df4-dirty` vì build trước commit
f3bfb39 và có hai README người dùng đang sửa. Build ID trùng manifest cách ly
của f3bfb39. Không dùng version Git đó để suy ra source chỉ ở 91d5df4.
Log local `build/outputs/manual-f3bfb39/live-test.ndjson`, 2070 mẫu 09:44:17–09:47:06
ngày 13/12/2026, một boot, cùng build ID, gồm 2 mẫu SearchStep mỗi chiều với
ACK +/-986 và driver ON. U19 290 mm ở các mẫu này, ngưỡng người dùng 30 cm
ở lần đọc hiện tại. Đây là bằng chứng setpoint, không phải góc. Người dùng
quan sát xoay khoảng 1–2 độ; chưa có phép đo góc đồng bộ, VM/dòng hoặc trace
logic analyzer trong lượt này. Không commit log thô.

## Đường tín hiệu và thời gian

Xem [đối chiếu PWM trước đó](reverse-startup-review.md) cho từng chặng và pinout
V4. Đã kiểm lại source dashboard, Runtime, Control và RTL: thanh ga 1/50/100
gửi speed 64/82/100%; F=round(speed*1350/100). Left=(-F,+F), Right=(+F,-F).
Web heartbeat 50 ms, lease phản xạ 250 ms, ACK timeout 50 ms. Control guard
đảo dấu 40 ms, sau đó thức driver với deadline ms+1; settle >=250 ms nên
thông thường đã qua guard khi chọn bước mới. GPIO10 đặt trước giao dịch SPI.
SPI 32 byte 1 MHz, CRC, signed i16 little endian, seq trước được ACK ở khung
sau. Tang 27 MHz, PWM 20 kHz (1350 tick/chu kỳ, 50 us); đổi setpoint tại biên
chu kỳ, thêm chu kỳ zero khi đổi dấu trực tiếp. Watchdog 500 ms giữ nguyên.
DRV trái IN1/2 P51/P35, phải P31/P32. PWM âm chạy IN2, dương chạy IN1; GPIO10
cho phép driver. Pinout đối chiếu source/CST/tài liệu, chưa đo lại dây thật.
Không có PID hoặc đổi protocol, driver, FPGA logic, dashboard.

Baseline sáu ca host (2 hướng, 3 ga): entry/driver ON 928 ms, PWM đầu 933,
ACK tổng hợp 938, zero 1005, ACK zero 1010, cửa sổ PWM 72 ms. Trước đây
SearchStep/Probe tắt boost, và front_released trong lúc xoay có thể cắt sớm
chỉ vì U19 đạt clearance+50 hoặc không có mẫu dùng được.
Mới: `kSearchStepUs=200000`, bật envelope qua `boost_allowed()`; bỏ kiểm
front_released trong nhánh spin, giữ `can_spin` và gyro/ACK/lease. Deadline
tính từ entry, không gia hạn nếu wake hoặc ACK chậm. Cùng fixture: entry 928,
PWM 933, ACK 938, zero 1131, ACK zero 1136, cửa sổ 198 ms. Mốc cut có jitter
nhịp 5 ms, không phải giới hạn realtime cứng khi scheduler treo. PWM đầu
có thể không bao giờ xuất hiện nếu STOP trước lần tick có PWM. ACK setpoint
không xác nhận PWM vật lý hay chuyển động.

| Thanh ga % | speed % | F cũ | Đỉnh mới | HIGH cũ / đỉnh mới us |
| --- | --- | --- | --- | --- |
| 1 | 64 | 864 | 1210 | 32.00 / 44.81 |
| 50 | 82 | 1107 | 1350 | 41.00 / 50.00 |
| 100 | 100 | 1350 | 1350 | 50.00 / 50.00 |

Gain g(t)=1+(min(1.4,1350/F)-1)*exp(-t/150ms), từ lần output đầu, giữ dấu;
1350 là HIGH liên tục. 200 ms là trial (hơn một tau), không đặt ga hoặc góc
cố định. Giữ reverse 150 ms và envelope đã thử ổn, budget 3 s từ lần bắt đầu
tìm đường, kể cả settle/survey. Thời gian xoay dài làm ít dư thời gian hơn;
không mở rộng budget, không xoay/lùi liên tục.

## Khảo sát sau dừng và gyro

Ở mốc thử cũ, xoay đủ deadline trừ khi guard cắt: bất kỳ bên hợp lệ <= ngưỡng chung,
U19 hợp lệ <=200 mm, mất gyro, STOP/release/lease/ACK/budget. Mẫu không dùng
được bỏ qua theo trial. Không lấy U19 xa/no-echo trong bước làm lý do cắt sớm;
đợi zero ACK, >=250 ms, 2 mẫu gyro yên, rồi acquisition sau settle. Sau survey
giữ hysteresis +50 mm (ngưỡng 50 cm: 549 mm chưa đủ, 550 mm đủ); thiếu mẫu
vẫn được phép theo fail-open sau lượt survey có giới hạn 250 ms. Mẫu hợp lệ
trước survey không cấp phép tiến. Không đảm bảo hai mẫu khoảng cách liên tiếp
hoặc góc tối thiểu; nếu guard cắt sớm hay motor kẹt, hướng có thể chưa đổi.
Nếu sau survey front vẫn chặn, thử bên còn lại, xét lùi một lần, rồi thử lại
trong ngân sách. Nếu tiến lại và lại gặp vật, lượt tìm mới vẫn có thể xảy ra.
Không coi fail-open là bảo vệ va chạm, kể cả mất ECHO khi đang xoay.
Sau bản sửa P1 `3c4c19e`, guard bên chỉ kiểm hướng đang xoay, không kiểm bên
đối diện. Review tiếp theo bỏ cả guard U19 <=200 mm theo yêu cầu chốt;
U19 chỉ dùng cho Tiến và survey khi dừng. Giữ thời gian/gyro/ACK/lease.

`sensor_telemetry.cpp`: I2C1 GPIO6/7, 100 kHz; thử địa chỉ 0x68/69,
MPU6050 ID 0x68 hoặc MPU6515 0x74; register 0x1a=3 (DLPF), gyro ±250 deg/s,
accel ±2g, đọc 14 byte từ 0x3b, signed /131 LSB/(deg/s), đổi thành dps*10.
Task `vTaskDelayUntil` 100 ms (~10 Hz, không đảm bảo jitter); timestamp sau
I2C read, không phải timestamp lấy mẫu phần cứng. Không FIFO/integrate, không
calibration bias, không xác nhận trục yaw so với thân xe, không compass.
`quiet` khi cả ba trục nằm [-5,+5] deg/s, hai mẫu yên cách <=150 ms;
`prior_quiet_us` phải sau hoặc bằng zero ACK. Mẫu gyro dùng được <=150 ms,
lỗi read publish timestamp 0, mất mẫu dừng bước và không cho bước mới nếu
không có hai mẫu yên. Bias có thể khiến false quiet hoặc không settle;
2 mẫu yên không chứng minh xe đứng hẳn trên sàn (trượt/translation).
Với bước 75 ms, có thể không có mẫu gyro mới nào; 200 ms chỉ khoảng 2 mẫu.
Không tích phân góc từ số liệu này, không lấy encoder một OUT làm hướng quay.

## Mô phỏng và phép đo cần thực hiện

Host dùng đúng C++ Motion, ACK tổng hợp; RTL kiểm chân logic, không chạy motor.
6 ca spin có model ideal từ rest, v_max=0,45 m/s, track=0,13 m, tau=150 ms,
tích phân 1 ms, không ma sát tĩnh/slip/sụt VM/current limit/collision. Góc tại
mốc cắt (độ lớn, hai hướng đối dấu): ga 1% cũ 3,82°, mới 28,41°; 50% 4,90°
→32,99°; 100% 5,97°→35,16°. Đây là số mô hình, không dự đoán góc xe thật;
model lab 2D còn có ray/va chạm và jitter, nên số góc lab có thể khác.
Kết quả 6 cảnh browser lab (góc tại cut, dấu trái dương): ga 1% trái +31,30°,
phải -31,37°; ga 50% +38,40°/-36,78°; ga 100% +38,55°/-37,90°.
Host browser có jitter, entry→PWM 6–16 ms, PWM→ACK tổng hợp 7–18 ms,
entry→zero 200–211 ms trong sáu ca; không dùng các mốc này để suy độ trễ ESP32.
`summary.json` lưu 6 timeline và 5 ca transient/cắt; test C++ tiêm no-echo
ngay trong pulse, fixture cadence U19 tiếp theo bắt đầu khoảng 195 ms và
timeout 30 ms có thể công bố sau zero, vẫn không cấp phép survey trước settle.
`test/vehicle_sim` log heading mô phỏng, PWM/driver/ACK edges, không đo điện.

Sau review, trước OTA/flash phải xin phép. Khi VM ngắt, đối chiếu GPIO10,
SPI CS/MOSI/MISO, IN1/IN2 bằng logic analyzer, xác nhận dấu/độ rộng HIGH và
timeline. Sau khi người dùng duyệt cấp VM, thử từ ga thấp với xe giữ an toàn,
khoảng hở đủ và ngắt nguồn khẩn cấp; ghi video thước góc hoặc cảm biến góc
độc lập, dòng VM và sụt áp, đo góc lúc cut và sau settle, theo hai chiều.
Đo bias cả ba trục khi đứng yên qua nhiều mẫu, xác định yaw axis/sign bằng
xoay góc biết trước, timestamp/jitter, kiểm bão hòa ±250 deg/s; nếu cần
feedback góc mới thiết kế sampling nhanh hơn, tích phân bias-corrected với
gap/timeout, giới hạn chuyển động và fallback rõ ràng. Chưa triển khai.
Không tăng duration/gain thêm nếu bánh không quay hoặc motor bị kẹt. Đo vùng
quét thân xe và quãng trôi trước thử trên sàn, vì xung mạnh/dài hơn có thể
va chạm ở vùng mù. Không cấp VM, flash hay OTA trong lượt này.
