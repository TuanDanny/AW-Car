# Review: Manual giữ liên tục khi bật Né tránh

## Ghi nhận thử trên xe ngày 13/12/2026

- Nhánh `codex/ultrasonic-sensors`, source Motion `7e11a83`, firmware
  `simplev1-7a39ee5c71cb`. OTA Motion đã xác nhận image SHA-256
  `c62b5e12dc75d0d3a1c6059f70853c0c8171d685a97af7a05e07f5c885e95a4c`
  và trạng thái `valid`. Chuỗi version nhúng vẫn ghi commit cha `3c4c19e`
  vì firmware được build trước khi tạo commit source; không dùng riêng chuỗi
  version đó để xác định nội dung firmware.
- Người dùng báo khi giữ nút Tiến, xe tự dò và thoát góc chết; đánh giá
  Motion đang chạy ổn trong lượt thử này. Đây là xác nhận quan sát của người
  dùng, không có số đo góc, quãng dừng hoặc thời gian phản ứng đi kèm.
- Lần đọc quản trị sau đó xác nhận đúng build, FPGA kết nối, PWM/ACK bằng 0
  và bộ đếm SPI IO/khung/ACK bằng 0. `lease_expired` tích lũy 20 lần từ boot;
  chưa có dấu thời gian thao tác để quy cho lượt thử trên hoặc xác định nguyên
  nhân. VL53L0X trả status 4 ở mẫu đọc đó, không có khoảng cách hợp lệ.
- Theo chính sách hiện tại, ECHO thiếu/yếu và mẫu cảm biến không dùng được
  không chặn chuyển động. Xoay chỉ xét bên cùng hướng; không coi việc thử trên
  là xác nhận an toàn cho mọi vật cản, góc quét hoặc trường hợp mất cảm biến.

## Phạm vi

Nhánh `codex/ultrasonic-sensors`, baseline `1fa103c`. Không thay đổi PWM,
thanh ga, startup envelope, giao thức SPI, heartbeat 50 ms, lease 250 ms,
deadline Manual thuần 500 ms, ACK timeout 50 ms hoặc watchdog FPGA.
Tại thời điểm lập báo cáo review bên dưới chưa OTA hay thử motor thật; xem
mốc thử sau OTA ở đầu tài liệu để biết trạng thái mới hơn.

## Luồng và quyết định thiết kế

- Tiến đơn: tự né. Tiến+rẽ: ưu tiên ý định người lái, kiểm trước và bên
  cùng hướng. Nhả rẽ khi vẫn giữ Tiến trả về tự né. Xoay tay tại chỗ chỉ
  kiểm bên cùng hướng. Tại baseline `20d8835` tự xoay vẫn kiểm cả hai bên;
  `3c4c19e` tách hai bên nhưng giữ U19 <=200 mm; review sau đã yêu cầu bỏ
  guard U19 để chỉ kiểm bên cùng hướng, xem mục cuối.
- `guard_blocked`, `search_timeout`, `search_blocked` là các pha chờ còn
  hiệu lực giữ, không phải lỗi lease. Chỉ `lease_expired` và `ack_lost` là
  pha yêu cầu nhả/thao tác mới; STOP, mất kết nối và nhả vẫn hủy lệnh.
- Ngân sách 3 s giới hạn đợt tìm lối, không giới hạn thời gian giữ. Duy trì
  lịch sử thử hai bên trước/sau tối đa một bước lùi trong cùng lượt gặp
  vật cản. Sau 3 s, tiếp tục khảo sát; hướng chưa thử vừa khả dụng có thể
  mở đợt mới. Không tự xóa lịch sử chỉ vì thời gian trôi qua. Nếu mọi hướng
  đã thử, chờ trước thông thoáng hoặc người lái thay đổi ý định; không có
  bản đồ/định vị để bảo đảm tìm được mọi đường khả thi.
- Giữ tự xoay 200 ms, lùi 150 ms, ACK 0, settle tối thiểu 250 ms, hai mẫu
  MPU yên; khảo sát tối đa 250 ms. MPU mới tối đa 150 ms, poll 100 ms.
  Mất MPU cắt bước tự né và không cho tiếp tục từ pha khảo sát đến khi đủ
  điều kiện dừng/đo lại. Không dùng gyro suy ra góc quay đã hiệu chuẩn.
- Bỏ thời gian chờ bổ sung 100/300 ms khi đổi lệnh tay: dùng mẫu hợp lệ
  trực tiếp, tối đa 250 ms tuổi. Sau settle, mẫu trước mới >= ngưỡng+50 mm
  cho tiến ngay, không chờ hai bên. Mẫu không dùng được là fail-open theo
  quyết định người dùng, không phải số đo giả hoặc xác nhận đường trống.
- Xem [reflex](../esp/motion/main/reflex/README.md) và
  [dashboard](dashboard.md). Trạng thái chờ giữ nguyên tên wire cũ để tương thích.

## Đối chiếu log firmware trước sửa

`build/private/lease-info-repeat.log` ghi firmware `simplev1-c772e0650762`.
26 bản ghi lặp cùng sự kiện cuối; bộ đếm expiry 27, rx/batch 1601/1601,
coalesced 0, max queue age 3729 us, max WS send 6185 us, WS errors 0.
Sự kiện cuối receive-age: quyết định sau 253251 us, zero/disable 253566 us.
Không đủ chứng cứ gán nguyên nhân cho cả 27 sự kiện; `hold_seq` và
`client_ms` đều 0, chưa phân biệt nhả thật, browser hay transport.
MPU ID -1 trong log này. Sau khi sửa code, truy vấn `info motion` chỉ đọc
xác nhận firmware đang chạy vẫn là `simplev1-c772e0650762`, OTA `valid`,
uptime 1989928 ms, MPU ID 116, az 1032. Đây là một mẫu cho thấy MPU có
phản hồi trở lại, chưa xác nhận độ ổn định hoặc gyro khi xe xoay.
Không thay ngưỡng lease để che triệu chứng.
Thu `window.awcarHoldDiagnostics()` cùng `hold_diag` trước khi reload nếu
tái hiện. Đối chiếu timestamp nhận, xử lý, nhả/cancel và ACK riêng biệt.

## Kiểm thử và thời gian mô phỏng

| Bộ thử | Kết quả |
|---|---|
| C++ host | 112840 assertions; 10240 tổ hợp cảm biến, 5120 chuyển tiếp, 1400 quality/age |
| Native reflex | 146 kịch bản, gồm 8 ca giữ liên tục mới |
| Dashboard Playwright | 53/53, cả layout, keyboard/touch, release, STOP, reload/reconnect |
| Sa bàn 2D | 53/53, thêm 1 hazard fail-open dự kiến được tái hiện |
| Unittest | 59 pass, 1 skip opt-in browser (đã chạy riêng) |
| Build Motion | PASS, `simplev1-fdab2782b00f`, 1172800 bytes |
| Build Brain | PASS, `simplev1-ce867c8e8f1c` |
| RTL FPGA | 4/4 PASS, gồm watchdog đúng 13500000 clock (500 ms) |

Không yêu cầu nhấn lại ở các ca giữ hợp lệ sau chặn; ca mất lease/ACK vẫn
dừng và không replay. Sa bàn giữ touch qua timeout rồi bỏ vật cản ở cả trang
chính và cockpit; kiểm cả tổ hợp, xoay một bên, MPU phục hồi, VL và lỗi mẫu.
Giữ Manual tắt né 6 s và tất cả hướng đều đạt. Host kiểm đứng chờ 14 s
không lặp lại bước trong cảnh không đổi. Đây không phải nghiệm thu xe thật.

| Chặng (native, 132 sweep vật trước) | Thời gian |
|---|---:|
| Vật xuất hiện đến zero command/driver | 3–134 ms |
| Publish mẫu đến quyết định/zero | 0 ms (cùng tick fixture) |
| Publish mẫu đến ACK zero | 5 ms |
| Mất heartbeat đến zero (native / sa bàn) | 250 / 255 ms |

264 ca mỗi chuyển hướng: Tiến->xoay tay trước 73–142 ms, sau 36–48 ms;
Tiến->tiến rẽ trước 0–209 ms, sau cùng tick (0 ms). Lùi->xoay trước 38–142
ms, sau 36–48 ms; Lùi->lùi rẽ trước 0–207 ms, sau cùng tick.
Sa bàn khi tiếp tục sau mẫu trước mới: trang chính publish->decision/PWM/ACK
0/16/22 ms, cockpit 0/8/16 ms, MPU phục hồi 0/15/25 ms. Các mốc lượng tử
theo tick mô phỏng, không khẳng định phản ứng tức thời hay độ trễ motor.

Kết quả chi tiết dưới `build/front-avoidance-continuous-review`,
`build/vehicle-continuous-review`, `build/dashboard-continuous-review`.
Sa bàn tái hiện va chạm dự kiến khi cảm biến trước mất mẫu: fail-open có
rủi ro thực tế, đặc biệt khi dây tuột, góc mù hoặc vật ngoài tầm. Cần đo MPU,
thời gian nhận mẫu/ACK, gia tốc, góc và quãng trôi trên xe trước nghiệm thu.

## Review P1 trên baseline `20d8835`

`can_spin` xét từng hướng; `choose_turn` lọc mặt nạ hướng khả dụng và chưa
thử, `opportunities` theo dõi riêng hai bên khi đứng chờ. Khi đang tự xoay,
chỉ mẫu hợp lệ cùng hướng <= ngưỡng được dùng để chặn/cắt theo ngưỡng bên.
Bên đối diện không veto. Ưu tiên mẫu mới hợp lệ xa nhất, sau đó probe hướng
không có mẫu dùng được (không ghi thành số đo). Nếu cả hai bên gần, xét VL
để lùi hoặc chờ. Không xóa lịch sử bước khi hết 3 s; giữ lease/ACK/MPU,
ga, envelope, 200 ms xoay, 150 ms lùi, settle và Manual không né như cũ.

**Lịch sử `3c4c19e` (không đạt review):** giữ bảo vệ độc lập U19 có mẫu hợp lệ <=200 mm khi
tự xoay, kể cả nếu bên được chọn trống. U19 >200 mm không veto xoay theo
ngưỡng bên. Mẫu U19 không hợp lệ bị bỏ qua; U19 xa/no-echo trong bước
không làm kết thúc sớm chỉ để tiến. Không thay đổi quy tắc xoay tay.
Host kiểm biên U19 199/200/201 mm và cắt bước khi mẫu trở về 200 mm.
Hai mẫu MPU yên, ACK 0, settle và survey mới vẫn cần trước bước tiếp.

| Kiểm thử P1 | Kết quả |
|---|---|
| C++ host | 113484 assertions; 620 ca ma trận tự xoay từng hướng |
| Native reflex | 148 kịch bản, 28 ca tìm lối, 197 pha nhả |
| Dashboard | 53/53 PASS |
| Sa bàn | 63/63 PASS, 1 hazard fail-open dự kiến |
| Unittest | 59 PASS, 1 skip opt-in browser đã chạy riêng |
| Motion build | PASS `simplev1-3a0edb88c249` (1172720 bytes) |
| Brain build | PASS `simplev1-ce867c8e8f1c` |

Sa bàn dùng hình học ray cho vật trước + bên đối diện, mất ECHO/yếu/lỗi
đối xứng; thêm fixture `turn_injection` chỉ local để tiêm mẫu hợp lệ
500 mm ngay khi đã có PWM tự xoay, ghi `turn_injected_us` vào CSV. Không
đánh đồng phép tiêm tại publication với thời gian thu mẫu siêu âm.

| Ca | Entry -> mẫu tiêm | Entry -> zero |
|---|---:|---:|
| Trái, vật trái | 16 ms | 16 ms |
| Trái, vật phải | 16 ms | 201 ms |
| Phải, vật phải | 21 ms | 21 ms |
| Phải, vật trái | 22 ms | 200 ms |

Native kiểm mở riêng trái/phải sau 5.5 s, không nhấn lại và không lặp
bước trên cảnh cố định; host kiểm mở lần lượt từng bên đến 14 s. Mất
heartbeat đến zero: native 250 ms, sa bàn 258 ms. ACK, STOP, nhả, reload,
reconnect và Manual tắt né hồi quy đạt. Mốc 200/201 ms là lượng tử tick,
không gia hạn deadline. Các kết quả không đo motor thật. Không sửa RTL;
không chạy lại RTL/Gowin ở bản P1 (baseline trước RTL 4/4 gồm watchdog).
Không push, OTA, flash hay thử xe thật. Log/timing nằm trong
`build/front-avoidance-directional-review`, `build/vehicle-directional-review`,
`build/dashboard-directional-review`.

## Review tiếp theo trên baseline `3c4c19e`: chỉ xét bên cùng hướng

Theo yêu cầu chốt, bỏ hẳn `kMinSpinClearanceMm` và kiểm U19 trong `can_spin`.
Hàm này chỉ nhận **một** `UltrasonicRange`, là U20 khi xoay trái, U21 khi
xoay phải. Cả ba đường `opportunities`, `choose_turn`, `SearchStep`/`SearchProbe`
đều truyền mẫu riêng bên đó. Mẫu hợp lệ <= ngưỡng chặn/cắt; không ECHO,
yếu, lỗi, thiếu hoặc quá hạn không chặn và không biến thành số đo. U19,
VL và bên đối diện không veto xoay. U19 vẫn dùng để dừng Tiến, quyết định
tiến lại sau survey; VL vẫn guard lùi. Không bỏ ACK 0, settle >=250 ms,
hai mẫu gyro yên, survey mới, STOP/nhả/lease/ACK/MPU/budget. Survey có thể
đợi đủ các mẫu hoặc tới deadline 250 ms; đây không phải guard khoảng cách
U19 cho xoay. Giữ lịch sử mỗi bên một lần trước/sau tối đa một bước lùi,
deadline 200 ms xoay và 150 ms lùi, không gia hạn vì ACK/wake.

| Kiểm thử | Kết quả |
|---|---|
| Host C++ | 117944 assertions, 785 ca ma trận recovery |
| Native | 160 kịch bản, 40 ca tìm lối, 197 mốc nhả |
| Sa bàn | 81/81 ca thông thường, 1 hazard fail-open dự kiến |
| Dashboard | 53/53 PASS |
| Unittest | 59 PASS, 1 skip opt-in đã chạy riêng |
| RTL | 4/4 PASS, gồm watchdog 13.5 triệu clock (500 ms) |
| Motion | build PASS `simplev1-7a39ee5c71cb`, 1172640 bytes |
| Brain | build PASS `simplev1-ce867c8e8f1c` |

Host kiểm U19 199/200/201 mm ở cả hai hướng và mọi mức ngưỡng; chọn hướng
đo được hoặc probe với 5 dạng mẫu không dùng được, VL và bên đối diện gần,
U19 đổi/mất ECHO giữa bước, dừng đúng 200 ms. Native kiểm 12 ca tương ứng
và mở riêng trái/phải sau 5.5 s khi U19 vẫn 199/200 mm, giữ Tiến liên tục,
không nhấn lại, không lặp trên cảnh cố định. Sa bàn thêm 12 ca hình học
199/200/201 mm (đo được và no-echo hai hướng) và 6 ca tiêm U19 vào bước
đang có PWM. Mẫu tiêm không mô phỏng thời gian thu echo.

| Mẫu tiêm giữa bước | Trái: entry -> zero | Phải: entry -> zero |
|---|---:|---:|
| U19 199 mm | 205 ms | 201 ms |
| U19 200 mm | 212 ms | 202 ms |
| U19 201 mm | 203 ms | 202 ms |
| Bên đối diện 500 mm | 204 ms | 202 ms |
| Bên cùng hướng 500 mm | 16 ms | 15 ms |

Ở cả 6 ca U19, mẫu tiêm tới sau entry 15–23 ms, vẫn có PWM sau mẫu;
deadline 200 ms, sa bàn localhost quan sát trễ 1–12 ms do nhịp tick/jitter,
không thay đổi deadline. Mẫu cùng hướng cắt về zero ở tick tiêm mẫu.
Native deadline quan sát trong 200–205 ms; host kiểm đúng biên 200 ms.
Mất heartbeat tới zero trong sa bàn 256 ms, native 250 ms. Hồi quy nhả,
STOP, ACK, MPU, reload/reconnect, Manual không né và lệnh kết hợp đạt.
Không coi vùng bên trống là đủ khoảng hở cả thân xe; bỏ guard U19 theo
yêu cầu đồng nghĩa có thể xoay sát vật trước. Không đo xe thật, không
push/OTA/flash. Không sửa RTL, không chạy lại tổng hợp Gowin. Log local ở
`build/front-avoidance-side-only-review`, `build/vehicle-side-only-review`,
`build/dashboard-side-only-review`.
