# Review: Manual giữ liên tục khi bật Né tránh

## Phạm vi

Nhánh `codex/ultrasonic-sensors`, baseline `1fa103c`. Không thay đổi PWM,
thanh ga, startup envelope, giao thức SPI, heartbeat 50 ms, lease 250 ms,
deadline Manual thuần 500 ms, ACK timeout 50 ms hoặc watchdog FPGA.
Không OTA, flash, push, merge hay thử motor thật.

## Luồng và quyết định thiết kế

- Tiến đơn: tự né. Tiến+rẽ: ưu tiên ý định người lái, kiểm trước và bên
  cùng hướng. Nhả rẽ khi vẫn giữ Tiến trả về tự né. Xoay tay tại chỗ chỉ
  kiểm bên cùng hướng; tự xoay vẫn kiểm cả hai bên và U19 <=200 mm.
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
