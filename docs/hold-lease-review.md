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

## Điều tra tiếp trên f1a4733 sau lần thử thực tế 13/12/2026

Motion đang chạy theo ghi nhận OTA `simplev1-eaff7db31aa8` (source `92b3881`),
app SHA-256 `11c32686acaeb1c72bcbb9b108cd492f70e75b04e9ad97a8dc36cd37dd3f123b`.
Phiên điều phối cung cấp sự kiện `receive gap` 253439 us, seq319, pha
`search_settle`, và bộ đếm sau đó từng lên 19 từ boot. Người dùng không thấy
nút tự nhả hoặc dashboard báo hết hạn trước lúc nhả. Không có timestamp tay
nhả/browser đồng bộ; không xác định nguyên nhân của gap từ thông tin này.

### Đối chiếu hai file còn lưu cục bộ

Đã đọc và lọc số liệu từ `build/private/motion-92b3881-info.jsonl` và
`build/private/motion-92b3881-hold.log`, không commit log thô. Hai file không
chứa bản ghi chi tiết seq319 hoặc bộ đếm 19 để kiểm lại sự kiện đã báo.

| File | Kết quả đọc |
|---|---|
| info.jsonl | 120 snapshot cùng build/boot, uptime 24100–196598 ms, khoảng poll 1326–1725 ms (median 1434 ms); 118 idle, 1 forward, 1 search_settle |
| hold.log | 448 snapshot uptime 24304–263677 ms; poll 499–875 ms (median 500 ms); 341 released, 103 takeover, 4 active; không có hold_diag/seq/client_ms/phase |
| info hold_diag | rx 79, batches 79, coalesced 0, max batch 1, max queue 1729 us, max WS send 6186 us; seq cuối 81 |
| info WS/SPI | opened 1/closed 0; status request 1758/reply 1759 (có status handshake); WS send/recv lỗi 0, SPI IO/frame/ACK 0 trong các snapshot |
| info expiry | 79 snapshot lặp cùng sự kiện #1, seq4, reason 2 (receive age), pha forward; không phải 79 sự kiện |

Sự kiện seq4 có previous/last 82425701 us, quyết định 82679678 us: tuổi
253977 us; zero local 82679735 us (57 us sau snapshot quyết định). Không có
batch mới ở quyết định này. Đây là tuổi lệnh ở phía Motion, không phải thời
gian từ lúc tay nhả hoặc thời gian motor dừng. Hai cặp seq liên tiếp quan sát
được (3→4, 4→5) có khoảng client lần lượt 1632/1817 ms, khoảng receipt
1631,756/1822,433 ms; không biết chúng thuộc cùng lượt giữ hay hai lần bấm.
Không trừ hai đồng hồ tuyệt đối. Cực đại queue/send ở mẫu lưu nhỏ, nhưng không
bao quát event seq319, không loại trừ nghẽn HTTPD/transport chưa được ghi.

### Rà đường lệnh và phép thử phân biệt

| Ranh giới | Cơ chế đang có / kết luận |
|---|---|
| Touch/keyboard | pointer capture, pointerup/cancel/lost capture; keyup, repeat, blur, visibility/pagehide, focus input, đổi chế độ đều có thể hủy giữ theo thiết kế. `lastEnd` giúp phân biệt, chưa có trace từ lần thử xe. |
| Timer/WS browser | setTimeout 50 ms sau mỗi send; send gap >=250/500 ms hoặc backpressure >=150 ms hủy, gửi neutral nếu có thể; không catch-up. `bufferedAmount=0` và send trả thành công không phải ACK Motion. STATUS mỗi 100 ms, stale >1 s; lệnh/status dùng cùng WS/TCP. |
| HTTPD Motion | Một server task core 0/priority 4; nhận hết frame mới lấy `received_us`, sau đó parse/validate, `Runtime::drive`, gửi result đồng bộ; status snapshot/JSON/send cũng đồng bộ; recv/send timeout 2/1 s, TCP_NODELAY. HOL blocking/scheduling/transport là giả thuyết có thể xảy ra, không chứng minh bằng max send cũ. Async probe work cũng chạy trong server task; không đo thời gian chờ trong TCP/lwIP. |
| Mailbox/control | `HoldBatch` giữ first/last/max_gap; control core 1/priority 12 nhận notification hoặc tick 5 ms, copy/clear pending và lấy lease_now cùng critical section. `renew` kiểm gap giữa batch hoặc trong batch; `update` kiểm receive age tại snapshot, không tại timestamp sensor muộn hơn. ACK 50 ms độc lập. Không phát hiện lại lỗi scalar coalescing ở baseline này. |
| Cảnh báo | Phase live có thể bị neutral xóa trước STATUS tiếp theo; `hold_diag.expired/expiry` vẫn sticky. Cockpit có thể không hiện thông báo timer/backpressure ở `#notice` của trang chính. Hai lỗi hiển thị tái hiện riêng dưới đây. |

Host test thêm lịch nhận 253439 us trong `SearchSettle`: thiếu receipt giữa
hai lệnh -> `ReceiveGap`, output neutral, lệnh muộn không revive trước release.
Cùng hai đầu mốc nhưng có acquisition lệnh mỗi 50000 us trong batch -> không
hết lease, vẫn search_settle. Đây là kiểm thử bằng chính `FrontAvoidance`,
không phải phục dựng gói tin thật. Nếu control kiểm tuổi trước khi gói muộn
đến thì có thể ghi `ReceiveAge` thay vì `ReceiveGap`; cả hai là dừng đúng ở
ranh giới nhận. Lỗi giả chỉ được xác nhận nếu receipt hợp lệ thực sự đã đến
trước hạn nhưng bị đánh mất trong đường xử lý; chưa có bằng chứng như vậy.

### Sửa tối thiểu đã tái hiện: quan sát cảnh báo, không sửa thuật toán lease

`test_54_expiry_history_survives_release_before_status`: trên HTML baseline,
STATUS `idle` sau release có sticky expiry #1/seq của hold trước, nhưng
không hiển thị lịch sử; FAIL. `test_55_cockpit_client_gap_notice`: browser
stall 300 ms khi giữ Tiến bật né, `lastEnd=send_gap`, cockpit vẫn báo
Manual sẵn sàng; FAIL. Không suy hai lỗi này đã xảy ra ở lượt thử xe.

Bản review chỉ đổi HTML: hiện bộ đếm **Hết lease từ boot** riêng với pha live
ở cả hai layout khi STATUS còn fresh; trace `expiry_seen` khi quan sát count
thay đổi (seq/generation/phase/reason/gap, heldAtStatus tại lúc nhận STATUS,
không phải tại lúc xảy ra). Lịch sử không điều khiển xe, không hủy lượt giữ
mới hoặc quy một sự kiện cũ vào lượt hiện tại. Không gửi thêm frame hay tăng
nhịp polling. Cockpit hiện lý do client hủy vì gap/backpressure, giữ tới thao
tác mới hoặc thay đổi ngữ cảnh; cảnh báo lease/ACK live vẫn giữ nguyên hành vi
hủy giữ. Không đổi C++ Runtime/HTTPD, giao thức, timer, lease, STOP/neutral,
generation, watchdog, ACK, policy cảm biến/fail-open hoặc AI. Cả hai test
mục tiêu đạt sau sửa; test kiểm thêm lịch sử muộn khi bắt đầu hold mới không
gửi neutral/hủy giữ. Không gọi đây là sửa nguyên nhân `lease_expired`.

### Bằng chứng còn thiếu và kế hoạch thử khi được duyệt

**Chưa xác định được nguồn gốc gap seq319.** Không nới lease 250 ms né / 500
ms Manual hoặc đổi transport chỉ từ một sticky event. Receipt timestamp không
phải thời điểm client phát; backlog dưới WS có thể tạo khoảng nhận dài hoặc
đẩy các lệnh cũ đến gần nhau. Lease né đã latch thì drive muộn không revive
trước neutral; generation/owner ngăn frame từ phiên cũ sau takeover/STOP.
Không tuyên bố loại trừ mọi backlog cùng generation (đặc biệt lệnh đầu chưa
đến hoặc Manual thuần dùng processing-time). Không thiết kế lại protocol khi
chưa có bằng chứng; cần review nếu muốn thêm xác thực độ tuổi end-to-end.

Đề nghị phiên điều phối duyệt lượt thu chẩn đoán **VM motor ngắt vật lý**,
chỉ cấp nguồn logic theo quy trình phần cứng hiện hành. Không cần OTA để thu
trace cũ. Chưa được phép thực hiện trên xe trong phiên này:

1. Xác nhận VM ngắt và người phụ trách phần cứng đã cho phép; ghi build/boot,
   trang chính hay cockpit, touch hay keyboard, trạng thái né, thiết bị/browser.
2. Trên chính tab điều khiển giữ Tiến theo từng lượt có đánh dấu lúc bấm/nhả;
   dùng đồng hồ `performance.now()` của tab và event trace, không lấy timestamp
   video hoặc đồng hồ điện thoại làm timestamp receipt ESP. Thu
   `window.awcarHoldDiagnostics()` trước reload/đóng tab, ngay khi thấy dừng;
   giữ nguyên `events`, `lastEnd`, `motion`. Trace 256 event có thể bị ghi đè.
3. Đồng thời thu management info chỉ đọc đã được duyệt, giữ `build`, `boot`,
   `uptime_ms`, `hold_diag`, `ws`, `spi_diag`, `avoid` và PWM ACK; không đưa
   Wi-Fi/key ID/log thô lên Git. Lấy snapshot ngay sau lỗi trước sự kiện khác
   ghi đè `expiry`. Ghép theo generation/seq; `expiry.seq` là seq cuối batch,
   không nhất thiết gói tại gap lớn nhất nếu batch có nhiều lệnh.
4. Nếu `lastEnd` là pointerup/keyup trước gap, xem xét nhả thật; nếu browser
   trace send_gap/backpressure/pointercancel/focus/hidden, khoanh client; nếu
   client send liên tục mà rx có gap, cần đo transport/HTTPD (frame receive,
   parse, enqueue, thời gian send STATUS/result và scheduling, dùng mốc ESP);
   nếu rx đều nhưng consume gap, khoanh mailbox/control. Không suy lỗi từ
   một counter hoặc một đồng hồ. Test gián đoạn có chủ ý và no-replay chỉ
   thực hiện sau khi VM ngắt, dưới quyền người phụ trách.
5. Dừng ở bước cần bằng chứng nếu không tái hiện được. Chỉ đề xuất sửa đường
   lệnh khi có trace độc lập xác định ranh giới và test trước/sau; review
   trước OTA. Không tự nạp hoặc điều khiển xe.

### Hồi quy và build ứng viên review

Sa bàn thêm `hidden_fifo_lease_no_replay`: giữ lệnh từ browser, tiêm FIFO
340 ms bên dưới `WebSocket.send` (giữ thứ tự mọi frame, cả STATUS và drive),
không làm tăng `bufferedAmount`. Browser vẫn giữ nút và phát heartbeat;
đo gap send lớn nhất 63 ms. Sau 262000 us kể từ receipt cuối, C++ đã
lease_expired, zero command/driver, SPI lỗi không tăng. Xả FIFO 11 frame,
trong đó 7 drive seq1097–1103; không hồi sinh hold đã latch, STATUS dẫn đến
client end `lease_expired` và neutral. Đây là fault injection phần mềm,
không phải bắt gói TCP hay đo HTTPD trên ESP. Nó chứng minh một đường gây gap
có thể tồn tại dù UI chưa nhả, không chứng minh FIFO gây ra seq319 trên xe.
Ca bỏ heartbeat sau parse với SPI khỏe đạt zero sau 254000 us. Native
đối chứng: Né tránh last receive 450 ms, zero 700 ms, ACK zero 705 ms;
Manual thuần zero 950 ms. Giữ đúng các deadline gốc.

| Hạng mục | Kết quả cuối |
|---|---|
| Host C++ | PASS 123009 assertions (thêm lịch gap 253439 us và đối chứng batch) |
| Native reflex | PASS 175 kịch bản, 40 ca tìm lối, 197 mốc nhả |
| Python unittest | 59 PASS, 1 skip opt-in browser đã chạy riêng |
| Dashboard | 55/55 PASS, gồm pointercancel, blur/hidden, reload, mất WS, backpressure, stall, đổi hướng, STOP/AI và hai ca warning mới |
| Sa bàn | 82 kịch bản PASS, 1 hazard fail-open dự kiến tái hiện |
| RTL | 4/4 PASS, watchdog 13500000 clock (500 ms), CRC sai không refresh |
| Motion build | PASS `simplev1-0d967d44b0d8`, 1175104 bytes |
| Brain build | PASS `simplev1-ce867c8e8f1c` |
| Kiểm tra cấu trúc, anchor tài liệu, diff | PASS |

Ghi nhận hai lần chạy hồi quy đầu không đạt: browser `test_19` trong lúc
build/RTL/sa bàn chạy song song hủy giữ vì backpressure (khoảng 234 ms từ
drive cuối tới neutral, dù fixture định clear busy sau 60 ms); không kết luận
chính xác thời gian busy thực hoặc quy cho xe. Chạy lại sau build/RTL đạt
55/55, không nới timer. Sa bàn lần đầu log entry/end một bước xoay chênh
199 ms: fixture dùng clock riêng sau tính hình học thay vì timestamp `us`
truyền vào C++; đã sửa chỉ timestamp log `elapsed_ms=us//1000`, giữ nguyên
assert 200–240 ms và thuật toán. Chạy lại đạt 82 ca. Không bỏ các kết quả
FAIL ban đầu, không coi rerun PASS là chứng minh realtime.

Motion app SHA-256 ứng viên: `ff2423312d439dd99a131210e77941baf9cf4c5e84b7cd33789f195706ea6ad0`.
Đã đối chiếu file binary cục bộ. Build trước commit source; ứng viên chưa OTA.
Bằng chứng local: `build/dashboard-lease-field-before`,
`build/dashboard-lease-field-isolated`, `build/vehicle-lease-field-isolated`,
`build/front-avoidance-lease-field/summary.json`, `build/fpga/build-report.json`.
Không chạy lại Gowin vì RTL không đổi. Không push/merge/OTA/flash, không
truy cập board/VM hoặc điều khiển xe. Blocker duy nhất để xác định nguyên nhân
thật vẫn là trace đồng bộ input/browser/receipt của lượt lỗi; đề nghị review
ứng viên quan sát và duyệt riêng lượt thu chẩn đoán khi VM ngắt vật lý.

## Lease lab ngày 15/12/2026 trên 8bd5894

Mốc source `8bd58949a832ad7f30efe68f3d1350e03c1ff918`. Phiên điều phối
báo Motion chạy `simplev1-6d905bb97d4f`, một snapshot đếm 19 lần hết lease
từ boot, sự kiện gần nhất có receive gap 250321 us; cực đại WS send từng
khoảng 1,995 s. Đây là thông tin được cung cấp, không phải lượt đọc board
mới của lab. Không ghép cực đại send với event gần nhất khi chưa có
timestamp/seq tương ứng, không biết tay còn giữ ở từng event. Không gộp
số đếm này với các boot lịch sử phía trên.

### Môi trường tái hiện và chứng cứ

Chỉ thêm source test/trace và tài liệu, không đổi firmware hoặc dashboard
sản phẩm. Xem [Lease lab](../test/lease_lab/README.md) để chạy lại.
Timeline ghi input/send/full-frame receive/enqueue/consume/decision/PWM/ACK;
ghép generation/hold_seq, phân biệt clock browser, host monotonic và clock
mô phỏng. ACK SPI là của frame TX trước, không phải WebSocket result. Không
ghi mật khẩu, không lưu raw log vào Git. Native dùng `FrontAvoidance`,
`HoldBatch`, `Control` và codec protocol thật với lịch sự kiện xác định;
không chạy Runtime FreeRTOS. Relay loopback giữ FIFO, chặn dispatcher duy
nhất giữa lúc nhận response sa bàn và gửi về browser; mô phỏng HOL của
HTTPD, không phải thực thi `httpd_ws_send_frame` trên ESP-IDF.

| Đối chứng native | Kết quả |
| --- | --- |
| ReceiveGap/ReceiveAge 249999 us | Chưa hết lease |
| ReceiveGap/ReceiveAge 250000/250001 us | Hết lease, zero |
| Heartbeat 50 ms gộp batch so với chỉ giữ scalar cuối | HoldBatch giữ continuity; scalar có thể hết lease giả |
| Frame đọc đủ trước hạn, enqueue sau lúc quyết định | Baseline latch; mô hình oracle phân biệt được frame đã nhận trước hạn |
| Browser gửi trước nhưng Motion đọc đủ sau hạn | Không được coi là renew trước hạn |
| ACK quá 50 ms, receive vẫn tươi | ACK lost độc lập, không đổi thành lease_expired |
| Manual thuần tiêu thụ sau 400/499/501 ms | Baseline cấp lại deadline 500 ms từ consume; test-only receive-origin không cấp lại toàn bộ thời gian, ở 501 ms không PWM |

Native runner ban đầu PASS 93 assertions, 214 dòng timeline, lặp lại cho kết
quả xác định. Bản cuối thêm đối chứng epoch, PASS 129 assertions và 290 dòng
timeline CSV/JSON, có generation và ACK seq. Oracle deferral là phản chứng có thêm thông tin mà Runtime thật
chưa có; nó còn cho phép trì hoãn quyết định, **không được đưa vào firmware**
như một grace period. Receive-origin chỉ cô lập nguồn deadline trong test;
không truyền clock cũ vào `Control::manual` thật vì cùng tham số `now` còn
dùng kiểm ACK/wake và trạng thái. Chưa chứng minh parse/enqueue trễ đã xảy ra
trên board.

Relay final `build/lease_lab/browser_transport/20261215-225936/`:

| Delay cấu hình 350 ms | Chặn thực (host) | Max gap send browser | Max gap receive mô phỏng | Max FIFO | Kết quả |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| drive → result | 357,05 ms | 125,3 ms | 359 ms | 8 | Lease expired, neutral, PWM 0 |
| status → status | 357,73 ms | 117,1 ms | 403 ms | 8 | Lease expired, neutral, PWM 0 |

FIFO đúng thứ tự, trace không tràn; browser end `lease_expired` chứ không
phải timer gap trong hai ca này. Không coi các tick ở pha expired là nhiều
sự kiện vật lý. Cả hai cơ chế response đều có thể làm gián đoạn receipt
trong mô hình dù browser còn phát đều dưới ngưỡng 250 ms. Không kết luận
STATUS hay result là thủ phạm của event trên xe. C++ dừng vì receipt thật
trong miền clock mô hình đã quá hạn là hành vi an toàn, không phải lỗi
so sánh 250 ms. Mô hình không đo RF/TCP/lwIP, HTTPD thực, task scheduling,
SPI điện hay motor.

### Phản chứng độc lập: replay Manual thuần sau timeout

`manual_backlog.py` giữ FIFO dưới WebSocket.send trong 650 ms, chờ zero,
nhả W trước khi xả từng frame cũ. Hai ca dùng dashboard và native sa bàn
hiện hành, `build/lease_lab/manual_backlog/summary.json` (15/12):

- Tắt Né: phase trước xả `idle`, drive cũ seq4/generation3 đã được queue
  trước nhả, xả sau nhả làm PWM khác 0; neutral cuối FIFO dừng lại.
- Bật Né: phase trước xả `lease_expired`, drive cũ không làm PWM trở lại;
  neutral kết thúc hold đã latch.
- Đối chứng dương: lượt nhấn thật mới sau neutral chạy được ở cả hai ca,
  nhả mới về zero. Không coi PWM mô phỏng là chuyển động motor thật.

Đây là lỗi no-replay có thể tái hiện ở Manual thuần trong mô hình, khác
với nguyên nhân gây mất heartbeat khi bật Né. Đọc source thấy
`runtime.cpp` nhánh Manual không Né dùng `core_.manual(...,now)` tại consume;
`Control::manual` đặt `deadline_=now+500`; `tick` timeout clear target
không đổi generation. Cùng generation hợp lệ đến sau timeout có thể được
nhận lại. Đổi sang receive-origin chỉ xử lý tuổi **sau khi đọc frame**;
frame cũ kẹt trước handler được timestamp mới vẫn không phân biệt được.
Không dùng hold_seq tăng dần, `hold_ms` tự báo hay so clock tuyệt đối để
khẳng định input còn mới. Cùng lý do, neutral không phải chứng cứ của
một lượt nhấn mới nếu cả neutral và DRIVE sau đó nằm trong backlog.

### Đề xuất review tối giản, chưa sửa production

1. Giữ nguyên timeout 250/500 ms, ACK 50 ms và watchdog. Bổ sung trace
   giới hạn RAM ở Motion, record theo owner/generation/seq: full-frame
   read, validate, enqueue, snapshot/consume, quyết định, GPIO/PWM, ACK;
   riêng WS ghi type/status-result, start/end, duration/return code của
   send và ring sequence. Không tăng STATUS polling, không log credential;
   thu bản ghi cùng event trước khi bị overwrite. Trước test phần cứng
   phải có phê duyệt riêng và VM motor ngắt vật lý. Không lấy max send từ
   boot làm bằng chứng nhân quả.
2. Nếu xác nhận nghẽn response cùng lượt lỗi, ưu tiên giảm đường gửi đồng
   bộ không thiết yếu: coalesce STATUS mới nhất và tránh tích lũy request
   STATUS khi response đang pending; review riêng result của heartbeat
   vì rejection phải vẫn đến được UI. Kiểm trước/sau cả STATUS và result,
   giữ heartbeat độc lập, STOP, disconnect, generation, ACK, không replay.
   Không coi `httpd_ws_send_frame_async` mặc nhiên là không blocking; nếu
   vẫn chặn cùng task thì cần thiết kế đường gửi có giới hạn/đóng phiên lỗi
   và chứng minh bằng trace. Không tăng queue để che HOL. Chưa chọn patch
   transport vì chưa có trace thực định danh thủ phạm.
3. Nếu tái hiện pre-deadline valid receive nhưng enqueue trễ, ưu tiên rút
   ngắn/đưa validate+publish vào cùng ranh giới nhận có thể quan sát được;
   tuyệt đối không renew từ frame chưa validate hoặc dời deadline để chờ.
   Giữ zero khi không có chứng cứ hợp lệ. Test race trước/đúng/sau deadline,
   invalid frame, STOP, owner/mode/generation, ACK. Oracle chỉ là đối chứng.
4. Xử lý Manual thuần backlog như ticket riêng: tách deadline nhận hợp lệ
   khỏi `now` xử lý/ACK, loại lệnh đã quá 500 ms tại consume. Cần thêm hàng
   rào sau timeout để old DRIVE cùng generation không tự chạy lại. Phương
   án review: đổi epoch/generation tại timeout và yêu cầu browser hủy hold
   cũ, chỉ cấp lượt giữ mới sau status xác nhận epoch mới và thao tác mới;
   từ chối frame thiếu/epoch cũ trong luồng lái được bảo vệ, không âm thầm
   đổi tương thích client cũ. Kiểm cả backlog có neutral và nhiều lượt bấm,
   frame đầu chưa từng tới server, fresh press, reconnect/takeover và STOP.
   Đối chứng native `manual_timeout_old_vs_fresh_input`: baseline PWM trái
   864 ở seq81/82/83 (cũ, cũ sau neutral, thiếu generation); test-only epoch
   cho PWM 0 ở cả ba. Seq84 là nhấn mới sau khi quan sát epoch, PWM 864 ở cả
   hai; seq85 thuộc epoch trước STOP và đến sau STOP, PWM 0 ở cả hai. Dùng
   Control thật, wrapper test gọi stop(ManualTimeout) để đổi epoch, giữ
   neutral/STOP vô điều kiện; không sửa source sản phẩm. Đây chưa phải test
   browser với epoch mới, và oracle input chỉ dùng gán nhãn đối chứng.
   Epoch sau timeout không giải quyết mọi frame cũ trước timeout; muốn
   đảm bảo độ tuổi end-to-end cần cơ chế freshness riêng (không tin clock
   client chưa đồng bộ). Chưa triển khai hoặc tuyên bố proof an toàn.

Kết luận hiện tại: HOL response và biên receive/enqueue có thể tái hiện
độc lập; Manual thuần có phản chứng no-replay. Chưa xác định nguồn gốc
event 250321 us trên Motion. Không sửa thuật toán tránh vật, không đổi
policy fail-open; ca hazard va chạm do cảm biến lỗi vẫn là phản chứng dự kiến.

### Hồi quy và build

| Kiểm tra trên source 8bd5894 + test-only | Kết quả |
| --- | --- |
| `python -B test/lease_lab/run_native.py` | 129 assertions, 290 dòng CSV/JSON PASS |
| `python -B test/lease_lab/run_browser.py` | Hai response stall PASS, 82 cảnh sa bàn PASS + 1 hazard fail-open dự kiến |
| `python -B test/lease_lab/manual_backlog.py --url http://127.0.0.1:8852 --output build/lease_lab/manual_backlog` | Tái hiện Manual thuần, đối chứng Né và nhấn mới PASS |
| `python -B test/browser/test_dashboard.py --port 8853 --lease-trace --output build/lease_lab/dashboard_final` | 61/61 PASS, 132,778 s, server riêng; gồm đa chạm, focus, reload/takeover, stall, STOP, no-replay |
| Host C++ trong unittest | 135771 assertions PASS |
| Native reflex (artifact `build/lease-investigation-rerun-20261215/summary.json`) | 178 cảnh, 40 ca tìm lối, 197 mốc nhả |
| `python -B -m unittest discover -s test` trên workspace chính | 62 test: 60 PASS, 1 skip browser đã chạy riêng, 1 error `test_structure` do thư mục người dùng `web-tu-chinh/` có sẵn |
| Cây review sạch ở `build/lease_lab/review-worktree` (HEAD gốc + đúng 14 file task) | Cấu trúc PASS; 62 unittest: 61 PASS, 1 skip browser đã chạy riêng; cached diff check PASS |
| `python -B utils/build_esp.py motion` | PASS `simplev1-6d905bb97d4f`, 1202896 bytes, SHA256 `20d1d53283a88a432afdfcf092ec1bc765283a986012973604989b40179d6e0b`, flashed=false |
| `python -B utils/build_esp.py brain` | PASS `simplev1-ce867c8e8f1c`, flashed=false |
| `python -B utils/build_fpga.py --rtl-only` | 4/4 PASS; watchdog 500 ms, CRC sai không gia hạn |
| Gowin synth/PnR | Không chạy lại, không thay RTL |

Không thay hai README hướng cảm biến hoặc thư mục `web-tu-chinh/`;
không bỏ qua hook cấu trúc của workspace chính. Build không xác minh
firmware đang chạy trên board. Không push/merge/OTA/flash, không truy cập
board/COM/JTAG/VM hay điều khiển xe. Các output/trace lưu dưới build/.
Commit review được tạo trong detached worktree sạch bằng hook chuẩn;
không đưa commit vào nhánh làm việc khi kiểm tra cấu trúc ở đó còn lỗi.
