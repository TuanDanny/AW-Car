# Motion Skills V1.4 — firmware review

## Hình học và điều kiện mở khóa

Chủ xe chốt trục dọc +x hướng tiến, +y hướng trái: U19 0°, U20 +45°,
U21 -45°. Đây là góc trục nhìn, không phải bề rộng chùm siêu âm.
`sensor_geometry.hpp` chứa mặc định dùng chung với `ReviewStatus`. Với tường
phẳng song song hướng tiến, phép chiếu tia trung tâm lý tưởng là
`r * sin(45°) = r / sqrt(2)`; chưa trừ độ nhô thân xe hay bù vị trí đầu dò.
Không suy ra hướng tường hoặc vùng trống từ một tia. Beam 15° HC-SR04,
beam 25° ToF và trục ToF sau 180° vẫn là giả định cần xác minh; các tọa độ
0 và kích thước 0 không phải số đo. Mô phỏng hình học ở phiên trước không
được dùng làm bằng chứng cho góc mới hoặc xe thật.

Hai bên dùng encoder một OUT. RTL `fpga/rtl/encoder.sv` tăng count ở cạnh lên,
wrap 32 bit không dấu, độc lập chiều motor; `simple::SpiStatus` cũng dùng
uint32_t. Không lấy dấu từ PWM, vì xe có thể trôi, trượt, bị đẩy hoặc quay
ngược khi đã cắt lệnh. Phải có phản hồi chiều thực độc lập cho cả hai bánh/bên,
kiểm số xung/vòng, chu vi lăn, track và unwrap/reset, sau đó đo gyro (trục,
dấu, bias, drift, saturation, tuổi mẫu), duty-deadband, tốc độ, gia tốc, quãng
trôi và khoảng dừng. Xác nhận tọa độ từng đầu dò, chiều ToF, thân xe quét khi
tiến/lùi/xoay, vùng mù, chùm tia và tường ở góc nghiêng. Không tự đánh dấu
`layout_verified` hoặc `swept_coverage_verified`.

Sáu skill dùng chung SkillManager, Feedback, SafetySupervisor và Drive.
ReviewBridge chỉ quan sát: không authority, không đường PWM, không auto-start.
Mọi skill vẫn bị từ chối vì thiếu calibration; không mở khóa bằng cấu hình test.
RuntimeAdapter dùng timestamp lúc đo, không phải lúc đọc dashboard.

## ACK SPI: gián đoạn không được che bởi ACK mới

Phản hồi xác nhận seq của giao dịch **trước**. AckTracker xóa ACK và bằng chứng
zero khi transfer lỗi, frame/CRC/protocol không hợp lệ, applied_seq sai,
seq gửi bị lặp/nhảy, thời gian lùi hoặc hết tuổi ACK; tăng epoch khi gián đoạn.
Giao dịch đầu tiên thành công chỉ lập mốc, chưa thể ACK một lệnh đã biết.
Nếu chỉ phản hồi lỗi nhưng transfer thành công, giao dịch kế tiếp có thể ACK
lệnh vừa gửi. Nếu transfer lỗi thì cần một transfer thành công lập lại mốc
trước khi nhận ACK hợp lệ. Zero streak bắt đầu lại từ ACK zero mới, không nối
qua gián đoạn. GPIO STBY readback thấp và zero ACK không chứng minh xe đứng hẳn.

Manager chụp epoch khi start. Nếu epoch đổi khi Running hoặc Stopping, tick
kế tiếp trả Fault/AckLost, PWM yêu cầu 0, stop_confirmed=false; ACK mới không
làm sống lại request cũ. Chính sách này thuộc kernel skill, không đổi watchdog
SPI của Control/Manual hiện hành.

## Chính sách khoảng cách theo mode

| Đường điều khiển | Mẫu lỗi, thiếu, stale, no_echo, weak signal |
| --- | --- |
| Manual tắt Né tránh | Không áp dụng reflex; STOP, deadline và liên động cũ vẫn giữ. |
| Manual bật Né tránh, tiến hoặc hướng có guard | `guard_sample` thay mẫu không dùng được bằng sentinel ngưỡng + 50 mm, cho phép hướng đó theo chính sách thử nghiệm hiện tại. Sentinel chỉ dùng điều khiển, không phải số đo. |
| Manual tìm lối sau khi gặp vật trước | Dùng observation thật; ưu tiên bên đo xa hợp lệ. Chỉ thử bước xoay ngắn nếu bên có no_echo/weak mới và chưa có bên đo phù hợp; cần mẫu trước hợp lệ, gyro/ACK mới, chặn vật đo được <=200 mm. Lùi tự động cần ToF thật hợp lệ mới > ngưỡng +100 mm. Mẫu lỗi khác không là ứng viên probe. |
| AI hiện tại | `core_.ai()` không đi qua FrontAvoidance; chưa có bảo vệ khoảng cách. |
| Sáu skill V1.4 | Range bắt buộc thiếu/lỗi/stale => chờ mẫu mới trong Acquire có giới hạn hoặc Fault/RangeError; vật gần => Blocked hoặc recovery có kiểm tra. Không thay bằng sentinel, không coi no_echo/weak là đường trống, không probe mù. FollowWall còn cần xác nhận tường song song độc lập. |

Driver HC-SR04 hiện phân loại `no_echo`, `Unavailable` và `Measured`; WeakSignal
là kiểu dự trữ của reflex, chưa có bộ phân loại cường độ tín hiệu riêng. Xem
[reflex](../reflex/README.md), [driver](../ultrasonic.cpp) và
[cảm biến](../../sensors/README.md). Chế độ review chỉ báo range hợp lệ hoặc null;
không biến mẫu thiếu thành khoảng cách thật.

## Thiết kế tích hợp reflex AI (chưa bật trong commit review)

Brain chỉ gửi AiMove qua UART; Motion vẫn là chủ duy nhất của Control/SPI/STBY.
Giữ nguyên Manual (50 ms heartbeat, lease reflex 250 ms, timeout Control
500 ms), không giả lập heartbeat Web cho AI và không gọi `core_.manual()`
trong AI. Đề xuất tách intent AI và kết quả reflex thành hai vùng rõ ràng:

1. Control xác thực mode, generation, action/speed, Brain/cloud/FPGA và
   thời hạn gốc 100–3000 ms (0 nghĩa 3000 ms). Một AiMove hợp lệ tạo đúng một
   deadline tuyệt đối; không kéo dài khi đổi pha, lặp tick hoặc chờ cảm biến.
2. Motion chọn đúng một owner và dùng chung nguồn mẫu/kiểm hướng hiện hành,
   nhưng lifecycle AI riêng: phản xạ chặn vật, dừng xác nhận, chỉ cân nhắc
   recovery trong phần thời gian còn lại. Không cấp lệnh mới vào Control để
   reset deadline. Không đi qua API manual để né.
3. STOP, đổi mode/generation, OTA, Brain/UART/cloud hết hạn, ACK mất hoặc
   deadline đến hạn phải hủy intent/pha né và đưa PWM 0. Không tự chạy lại
   lệnh cũ sau reconnect; Web disconnect trong AI không tự đổi chính sách cũ.
4. Trước khi bật AI reflex, cần chốt rõ quyền đổi hướng của lệnh voice,
   policy no_echo/weak và thời gian recovery. Đề xuất mặc định thận trọng:
   mẫu bắt buộc không dùng được => dừng, không probe mù; không tự chuyển
   sang Manual hoặc skill để né. Đây là đề xuất, chưa phải policy AI đã duyệt.
   Không mở khóa sáu skill vì AI có reflex.

Test thiết kế tiếp theo: mọi hướng AI x ngưỡng x trạng thái range; lệnh 100,
3000 ms/default; vật tới giữa lệnh, mất mẫu/ACK/UART/cloud trong mỗi pha,
STOP/mode/OTA cùng lệnh, replay generation cũ, và chứng minh không tăng
deadline qua nhiều pha. Chạy lại Manual có/tắt Né tránh, giữ/nhả/đổi hướng
và backpressure. Chưa đổi hành vi AI/Manual trong commit này.

## Điều tra lease_expired khi giữ nút

Đường lệnh thật: `index.html:sendHeld()` gửi drive ngay rồi setTimeout 50 ms,
avoid/generation đi cùng gói; socket bận bỏ qua lần gửi (không queue MOVE),
tắc liên tục 150 ms hủy giữ. Blur/pointercancel/lostcapture/hidden/đổi
generation/STATUS stale 1000 ms cũng hủy giữ. WS handler chỉ nhận owner/AP,
kiểm JSON/mode/generation/FPGA, gọi Runtime::drive; reply received chỉ là đã
nhận vào mailbox, không phải đã áp PWM. Runtime::drive cập nhật command_us
và wake; vòng control lấy mailbox, gọi FrontAvoidance::renew và update.
Lưu ý nhánh retain probe đang giữ command_us cũ trong cùng mailbox nếu gói
lặp không có token; cần đo khoảng thời gian mailbox để biết có ảnh hưởng thật.

FrontAvoidance::renew/update đặt lease_expired nếu khoảng cách timestamp
lệnh giữ đạt >=250000 us; độc lập SPI ACK watchdog 50000 us, và kiểm lease
trước ACK trong update. Khi hết lease, duty 0 và cần nhả/nhấn lại; không
tăng timeout để che lỗi. Một log lease_expired với bộ đếm lỗi ACK=0 (chủ xe
báo) phù hợp với thiếu heartbeat được Motion chấp nhận; không đủ chứng minh
Wi-Fi yếu, trình duyệt lỗi hay SPI luôn tốt. Cũng chưa loại trừ khoảng ACK
không có giao dịch dù không tăng counter. Chưa có trace đồng bộ của lượt đó.

Bằng chứng repo: `data/web-hold-fix-checkpoint.json` ghi tái hiện mất giữ
do bufferedAmount 60 ms trước sửa, đã sửa bỏ gửi ngắn và hủy ở 150 ms;
22/22 browser tests và chủ xe xác nhận giữ/nhả mượt ngày 10/11/2026, VM ngắt.
`utils/front_avoidance_sim.py` kiểm khoảng trống heartbeat 150/200 ms trong
lịch gửi 50 ms; `test/browser/test_dashboard.py` có backpressure và giữ dài.
Đây là bằng chứng logic/host hoặc kiểm cũ, không chẩn đoán được log mới.

Đo tiếp trên xe (VM ngắt): ghi monotonic client send attempt/success,
bufferedAmount, event cancel/visibility, generation và seq trace tạm;
Motion ghi WS receive, validation result, mailbox command_us/consume,
renew accepted/last_input và gap, phase transition, last ACK age/seq,
driver readback và PWM. Correlate bằng seq; không trừ trực tiếp hai clock
khác nhau. Thử giữ 10–30 s qua touch/keyboard, dashboard/landscape,
router on/off, CPU/network tải và trường hợp mất heartbeat chủ động;
kiểm gap max/p95/p99 và số rejected. Ghi vào buffer giới hạn rồi xuất ngoài
control loop, không log mỗi 5 ms hoặc nới lease. So với 250 ms và ACK 50 ms.

Không OTA, không flash; bản review không chứng minh an toàn vận hành motor.
