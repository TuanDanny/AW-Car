# Điều tra lease Manual của Motion (bản review, chưa OTA)

Đây là hồ sơ review lịch sử. Ghi nhận sau OTA Motion `simplev1-eaff7db31aa8`
ngày 13/12/2026 nằm tại [review Manual](continuous-manual-review.md#ghi-nhận-thử-thực-tế-motion-eaff7db31aa8);
không gộp số đếm lease giữa các boot/firmware hoặc kết luận nguyên nhân từ
các mẫu log thiếu timeline đồng bộ.

## Bằng chứng và giới hạn

Log cục bộ `build/outputs/manual-0c04640/live-test.ndjson` của firmware
`simplev1-d7d550aaf313` (commit `0c04640`) có 1533 mẫu trong khoảng
2026-12-13 10:14:52–10:16:57 UTC+7. Có 5 lần vào `lease_expired`
(6 mẫu), uptime 58064, 63720, 79411, 120170, 132385 ms. SPI ACK/IO/frame
không ghi nhận lỗi trong các cửa sổ này; WS opened=1, closed=0, send/recv
errors=0. Pha trước lỗi bao gồm forward, guarded và search_settle.
ACK phản hồi khung SPI trước nên có thể còn khác zero trong một mẫu sau
khi GPIO driver đã xuống thấp. Log cũ không ghi từng drive/nhả nút/consume;
không thể kết luận người dùng nhả nút, browser trễ, TCP/HTTPD nghẽn, hay
mailbox đã gây ra các sự kiện thật. RTT công cụ thu status không phải RTT
heartbeat. Không đưa log thô vào Git.

## Lỗi mã đã tái hiện và phạm vi sửa

Một timestamp cuối trong single-slot Pending có thể làm mất continuity:
consume lúc 100 ms, nhận tiếp 150/200/250/300/350 ms, nhưng scalar renew
chỉ thấy 350−100=250 ms và hết lease. Host test tái hiện hành vi scalar;
batch cùng lịch nhận được chấp nhận khi ACK vẫn hợp lệ. Đây là lỗi thuật
toán, không phải chứng minh nó đã xảy ra trên xe. Nếu control task thực
sự ngừng chạy đủ lâu, kiểm ACK 50 ms vẫn phải dừng độc lập.

`HoldBatch` giữ first/last/max_gap/count/invalid. Chỉ gộp Manual cùng
generation và cùng lựa chọn Né tránh; latest action/speed vẫn có hiệu lực.
Kiểm gap từ lần consume trước đến gói đầu và gap nội bộ; gap >=250000 us
hoặc tuổi gói cuối >=250000 us chốt LeaseExpired. Timestamp sai thứ tự
cũng chốt dừng. Receipt là thời điểm WS handler đọc đủ frame trên Motion,
không phải thời gian RF hoặc đồng hồ browser. Snapshot mailbox và đồng hồ
lease lấy cùng critical section; nếu quá hạn sau snapshot trong lúc đọc
sensor, xuất neutral cho lượt đó và quyết định latch ở snapshot kế tiếp.
AI sai mode/generation không được ghi đè mailbox Manual; control vẫn
kiểm quyền lần nữa. STOP/neutral/mode/disconnect/clearance vẫn ưu tiên.

Dashboard giữ lịch 50 ms và ngưỡng backpressure 150 ms. Theo dõi thời
điểm send thành công gần nhất qua cả thay đổi hướng; nếu timer trễ tới
250 ms (Né tránh) hoặc 500 ms (Manual thuần), xóa hold, gửi neutral khi
có thể và yêu cầu thao tác mới. Không catch-up burst; OPEN và bufferedAmount
bằng zero không chứng minh Motion đã nhận. Manual thuần giữ Control 500 ms
tính theo processing timestamp như trước; đây không phải thiết kế lại
giao thức Manual thuần hay chứng minh mọi trường hợp TCP backlog an toàn.

Không đổi policy cảm biến, spin 200 ms, reverse 150 ms, settle 250 ms,
search 3 s, ACK 50 ms, FPGA watchdog 500 ms hoặc envelope đề-pa.

## Thu chẩn đoán khi được phép thử phần cứng

Không nạp bản review hoặc điều khiển xe nếu chưa có phép thử. Trong tab
dashboard đang thử, mở DevTools Console và thu `window.awcarHoldDiagnostics()`
(Chromium có thể dùng `copy(JSON.stringify(window.awcarHoldDiagnostics(), null, 2))`).
Trace chỉ giữ 256 event gần nhất và lastEnd; không lưu Wi-Fi/URL/raw frame.
Trace nằm trong RAM của trang, nên thu trước reload/đóng tab. `send` chỉ
xác nhận WebSocket.send không ném lỗi; `skip_busy` và `end` ghi nguyên nhân
client (pointerup, keyup, lost_capture, pointercancel, blur, hidden,
send_gap, backpressure, reconnect/socket_close, status_stale, server_reject,
lease_expired, ack_lost hoặc thao tác giao diện). `hold_seq` và `hold_ms`
được thêm vào drive hiện có, không gửi frame chẩn đoán riêng. Chúng không
tham gia quyết định lease. Legacy client không có trường này vẫn hợp lệ.

Web STATUS và management info `status.hold_diag` có:

- `rx`, `seq`, `client_ms`, `generation`, `rx_us`: số drive nonzero được
  Web chuyển vào Runtime và thông tin gói cuối (chưa chắc control đã nhận).
- `batches`, `coalesced`, `last_batch`, `max_batch`, `consume_seq`,
  `consume_rx_us`, `consume_us`, `queue_us`, `max_queue_us`: số batch đã lấy
  khỏi mailbox, số gói gộp, timestamp gói cuối được lấy, timestamp snapshot,
  tuổi gói cuối và tuổi gói đầu lớn nhất. Batch bị STOP/generation từ chối
  không được coi là renew hợp lệ.
- `expired` và `expiry`: sticky sự kiện gần nhất kể cả sau khi về idle;
  `reason` 1=receive gap, 2=receive age, 3=invalid timestamp, 0=none.
  `previous_us`, `first_us`, `last_us`, `gap_us`, `at_us`, `zero_us`,
  `seq`, `generation`, `phase` cho biết ranh giới quyết định. `first_us=0`
  khi không dùng batch mới; `zero_us` là lúc GPIO disable/lệnh zero local,
  không phải xác nhận vật lý PWM hay motor dừng. Đối chiếu riêng `pwm_ack`.
- `ws_send_max_us` (Web diag hoặc management hold_diag): cực đại thời gian
  gọi gửi đồng bộ trong HTTPD, không phải latency mạng một chiều.

Đối chiếu cùng generation và seq: nếu trace không có send hoặc end do
input/focus thì lỗi phía client; nếu browser có send mà Motion rx không
tiến, điều tra transport/HTTPD/validation; nếu rx tiến mà consume bị chậm
thì điều tra mailbox/control. Không trừ trực tiếp hai đồng hồ browser và
ESP để tính latency một chiều. Chỉ thêm số liệu có giới hạn vào frame
status hiện có và tăng dung lượng JSON management để giữ các trường cũ.

## Kiểm thử phần mềm

Các phép thử là C++ host, browser/sa bàn và RTL mô phỏng, không phải phép
đo bánh xe thật. Native fixture kiểm last receive 450 ms, zero command và
driver 700 ms (250 ms), zero ACK 705 ms (255 ms); Manual không Né tránh
zero 950 ms (500 ms). Khoảng mất 200 ms khi giữ qua các pha search không
chốt lease. Kiểm độc lập ACK mất dù batch liên tục, gap đúng ngưỡng,
timestamp đảo thứ tự và cấm timer cũ phát lại. Kết quả chạy lưu dưới build
riêng `front-avoidance-lease-review`, `dashboard-lease-review`,
`vehicle-lease-review`, `fpga/lease-review-rtl.json` (không commit output).

Kết quả review: 111676 assertions C++; 59/60 unittest đạt, 1 skip opt-in
(browser chạy riêng 53/53); native 138 kịch bản đã lưu và các sweep bổ sung;
sa bàn 44/44 bình thường, 1 hazard fail-open dự kiến. Hai ca giữ 6 giây
có max receive gap lần lượt 125 ms (Né tránh) và 126 ms (Manual thuần).
Ca fault bỏ heartbeat sau WS parse ghi last receive 209760000 us, zero
command/driver 210018000 us (258 ms), ACK zero 210025000 us (265 ms).
SPI error counter tích lũy từ ca fault ACK trước đó không tăng trong ca
mất heartbeat. Browser test thêm stall ngắn 100 ms và stall 300/550 ms,
kiểm không replay ở hai chế độ. Chưa có phép đo scheduling/heap/stack
hoặc RF/motor trên xe với firmware mới; cần lấy chẩn đoán thực tế sau khi
được duyệt thử. Hai README hướng cảm biến đang chỉnh sửa ngoài phạm vi.

## Build và hồi quy cuối

- Motion build PASS: `simplev1-c772e0650762`, application 1172288 bytes, SHA256 `ad2af8f210a7c39d0ebf81ff67b7e0e9b72df50498a241b2678ffd5aafaf1b34`.
- Brain build PASS: `simplev1-ce867c8e8f1c` (kiểm tra thay đổi buffer management dùng chung). Không nạp Brain.
- RTL PASS 4/4, gồm watchdog mặc định 13.500.000 clocks (500 ms), CRC sai không gia hạn và ngắt output trong tối đa một clock. Không chạy Gowin vì không đổi RTL sản phẩm.
- Chưa xác minh trên phần cứng: scheduling thực tế, RF/WebSocket, heap/stack và PWM vật lý. Timeout Manual thuần vẫn dựa trên processing-time như bản trước. Không OTA, flash, cấp VM, điều khiển động cơ, push hoặc merge.
