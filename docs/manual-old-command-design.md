# Thiết kế thử nghiệm: lệnh Manual đến muộn

## Mục tiêu và trạng thái

Khi người lái đã nhả hoặc mất kết nối, lệnh cũ không được tự khởi động lại xe.
Khi người lái vẫn giữ và đường truyền bình thường, xe phải tiếp tục nhận lệnh
mượt; hướng rẽ có thể thay đổi trong cùng lượt giữ. STOP và mất ACK vẫn ưu tiên
dừng. Không thay ngưỡng cảm biến, chính sách fail-open, UART/SPI hay ga.

Đây là **thiết kế và fixture thử nghiệm**, chưa phải thay đổi firmware. Thử lại
trên nền `e726f3e` và bộ lab từ `28d39e6`; fixture dùng Control/FrontAvoidance
thật cùng scheduler, HTTP và ACK mô phỏng, không chạy Runtime/HTTPD ESP thật.
Không suy ra trạng thái flash hoặc cho phép OTA từ kết quả này.

## Vấn đề đã tái hiện

Ở baseline, Manual đặt hạn 500 ms tính từ lúc xử lý. Hết hạn đưa target về 0
nhưng không đổi generation; neutral cũng không tạo rào chắn cho lệnh tiến cũ
phía sau trong FIFO. Né tránh có latch 250 ms, nhưng neutral hủy latch. Lab
đã tái hiện PWM trở lại sau neutral trong cả hai chế độ, sau khi thao tác cũ
đã được nhả. Đây là phản chứng mô phỏng, chưa chứng minh đã xảy ra trên xe.

## Phương án đề xuất theo từng bước

1. **Đo trước:** khi được phép thử riêng, ghi trace có giới hạn, không mật khẩu,
   cho input, kết nối, nhận đủ frame, enqueue, consume, deadline, dừng và SPI
   ACK. Giữ các đồng hồ riêng, ghép bằng session/generation/sequence; không
   kết luận nguyên nhân `lease_expired` từ giá trị cực đại của một boot khác.
2. **Rào chắn epoch:** mỗi lượt Manual gắn session chủ sở hữu và generation.
   Đổi generation khi hết hạn, ngắt kết nối, STOP hoặc có barrier nhả đã xử lý.
   Sau khi hết hạn, đưa output về 0 trước khi xét lệnh khác; bỏ pending thuộc
   generation cũ và kiểm lại generation ngay tại task điều khiển. Chỉ nhận
   lệnh có generation hợp lệ, không lấy generation hiện tại thay cho trường
   thiếu. Client giữ generation cố định trong lượt nhấn, xóa held khi generation
   đổi, yêu cầu nhả rồi nhấn mới; không tự restamp hoặc gửi lại lệnh cũ.
3. **Tuổi nhận và thứ tự:** dùng thời gian Motion nhận đủ frame hợp lệ để kiểm
   gap/age, tách biệt `now` xử lý và thời gian ACK. Không gia hạn từ lệnh đã quá
   hạn tại consume, không để lệnh đến sau che mất cạnh hết hạn. Giữ thông tin
   continuity của HoldBatch; không dùng `hold_ms` của trình duyệt làm đồng hồ
   tin cậy. Xử lý race tại biên trước/đúng/sau hạn mà không trì hoãn lệnh 0.
4. **Tính tươi từ trước khi Motion nhận:** nếu cần giới hạn cả lệnh đầu bị kẹt
   trước server, nghiên cứu quyền ngắn hạn do server cấp và ràng buộc session,
   generation, seq và thời điểm hết hạn theo đồng hồ server. Xác nhận thêm chi
   phí chờ, gián đoạn khi giữ và khả năng tương thích trước khi chọn TTL hay
   cadence. Một quyền còn hạn vẫn có thể đến sau khi người dùng đã nhả.
5. **Đường dừng:** luôn ưu tiên STOP/neutral hợp lệ ngay khi nhận. Một đường
   zero riêng có thể giảm ảnh hưởng FIFO nhưng không độc lập với mất Wi-Fi,
   CPU hay server; xử lý bản sao trùng và owner cũ, đồng thời chấp nhận rằng
   neutral cũ khác ID có thể gây dừng nhầm. Không chờ STATUS để thực hiện STOP.

Giữ lease né 250 ms, Manual 500 ms, ACK né 50 ms và watchdog FPGA 500 ms như
baseline; không nới các hạn để làm test đạt. Client cũ thiếu generation sẽ
không còn lái được nếu chọn kiểm tra nghiêm ngặt: cần chốt và cập nhật contract
trước khi triển khai. Các mốc thời gian này là deadline logic, không phải cam kết
độ trễ dừng cơ khí hay dừng ngay khi Wi-Fi không truyền được.

## Bằng chứng và giới hạn

| Phép thử trên nền hiện tại | Kết quả |
| --- | --- |
| `run_native.py` | 129 assertions, 290 dòng trace |
| `replay_review.py` | Manual thuần tái hiện hai lượt cũ; Né tránh chặn lượt đầu sau hết hạn nhưng nhận lại lượt cũ sau neutral |
| `epoch_race.py` | 16 ca; bao gồm phản chứng cố ý, không phải toàn bộ ca an toàn |
| `epoch_browser.py`, `epoch_browser_edges.py` | Kiểm backlog, generation, pointer, mode và takeover; vẫn tái hiện lệnh trước cutoff và lệnh đầu chưa tới server |
| `rolling_browser.py` | Kiểm 12 lượt đo và các phản chứng; một số lượt giữ né bị gián đoạn dưới jitter/stress giả lập |
| `rolling_browser.py stream` | Kiểm 10 lượt đo trên hai seed và 17 tình huống; còn phản chứng lệnh tới sau nhả |
| `transport_policy_sweep.py` | 792 lịch mô phỏng; gồm các phản chứng được chờ đợi |
| `rolling_ui_edges.py` | Sáu nhóm cảm ứng, mode/reload và takeover trong fixture |
| `run_browser.py --skip-existing-suite` | Tái hiện trễ response `result` và `status` trên relay loopback |
| Unittest, kiểm cấu trúc và build Motion baseline | 62 unittest, 1 skip browser; cấu trúc và build đạt |

Các test browser có thể in `WinError 10054` và thông báo transport đang đóng khi
kết thúc kết nối; phải xem exit code và trace từng ca, không gọi các dòng đó là
lỗi SPI trên xe. Các ca phản chứng PASS nghĩa là tái hiện được rủi ro.

Không có cách phần mềm phía Motion biết ngay người dùng vừa nhả nếu tín hiệu
nhả chưa đến. Epoch ngăn lệnh của phiên đã bị vô hiệu nhưng không chứng minh
một frame đầu hay frame còn quyền là mới tại thời điểm nhả. Không tuyên bố hết
replay hoặc an toàn cơ khí. Cần đo mạng, scheduling, nguồn, PWM và quãng dừng
trên phần cứng trước khi chọn giải pháp và thử công suất.

## Tiêu chí trước khi đề xuất firmware/OTA

- Đối chiếu từng phản chứng với đường nhận WebSocket, mailbox và Control thật;
  thiết kế và test race zero/neutral/STOP, timeout, ACK, session, reload,
  takeover, AI, multi-touch, mất frame, jitter và wrap của bộ đếm.
- Đo thời gian giữ, tỷ lệ dừng sai, CPU/RAM và độ trễ trên Motion; xác minh
  client dashboard hiện tại cùng bất kỳ client khác sau thay đổi generation.
- Không đổi firmware từ fixture trong RAM hoặc chỉ dựa vào kết quả loopback.
  Cần review diff firmware, build, test và được duyệt riêng trước OTA; VM ngắt
  khi nạp và kiểm tra lệnh, sau đó chỉ thử motor theo lượt có kiểm soát.
