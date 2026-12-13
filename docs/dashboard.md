# Dashboard Motion simplev1

Trang tiếng Việt tại `esp/motion/web/index.html`, một file chứa HTML/CSS/JS,
không CDN, font tải ngoài, framework hay bước build frontend. Motion phục vụ
HTTP `/` và WebSocket `/ws` trên cùng host; dùng `wss` nếu trang được mở bằng
HTTPS. AP Motion: `AW-CAR` / `123456789`, địa chỉ `http://192.168.4.1`.
Điều khiển chỉ nhận qua interface AP. Router/STA không cung cấp dashboard hoặc `/ws` lái xe.
Đọc `protocol.md` để xem contract phía Motion/Brain/FPGA.

## Sử dụng

- Trang tự mở đúng một WebSocket khi tải. Chỉ một trang được điều khiển.
  Mở tab mới làm Motion hủy mục tiêu, chuyển Manual, thay phiên cũ; tab cũ
  hiển thị `1001 · controller_replaced`. Chọn **Kết nối lại** để tạo phiên mới.
- **Manual**: giữ **Tiến**, **Lùi**, **Quay trái**, **Quay phải** hoặc W/S/A/D.
  Trái/phải quay tại chỗ. Chọn **Bật điều khiển ngang** để mở màn hình lái riêng:
  Tiến/Lùi bên trái, Trái/Phải bên phải và thanh ga sát mép phải. Giữ Tiến/Lùi
  đồng thời Trái/Phải để rẽ. Điện thoại cần xoay ngang; thoát màn hình hoặc xoay
  về dọc hủy thao tác giữ. Mở nhóm **Rẽ cong & quay quanh một bên** để dùng sáu động tác bổ sung.
  Thanh trên cùng có chọn Manual/AI, mức ga và PWM hai bên. Tốc độ thực ghi
  chưa đo cho tới khi có đủ dữ liệu và hiệu chuẩn; phần trăm ga không phải km/h.
- **Thanh ga** 0–100%, mặc định 1%. Ga 0% gửi duty mục tiêu 0%.
  Dải ga 1–100% được quy đổi tuyến tính sang duty mục tiêu 64–100% và làm tròn
  đến phần trăm nguyên. Ga 1% mới tương ứng ga 35% cũ. PWM trái/phải dùng thang ±1350
  và có thể cao hơn duty mục tiêu trong lúc đề-pa.
- Nhấn **STOP** hoặc Space ngoài ô nhập để gửi STOP ngay. Motion chuyển
  Manual và đổi generation; Web chờ STATUS xác nhận, không tự báo đã dừng.
  Thanh STOP cố định dưới màn hình, kể cả khi cuộn trên điện thoại.
- **AI** khóa bốn nút Manual. STOP, đổi mode, Bắt đầu nghe và Dừng nghe vẫn
  dùng được. Web không phân xử lệnh AI và không kéo dài thời lượng AI.
- **Wi-Fi AI và quản trị** lưu mạng trên Motion và gửi tên mạng/mật khẩu tới Brain.
  Không đổi kết nối AP của điện thoại. SSID 1–32 byte, mật khẩu 0–64 byte UTF-8;
  mật khẩu trống dành cho mạng mở. Trang xóa ô mật khẩu ngay khi gửi, không
  log, lưu localStorage/cookie, ghi URL hay hiển thị lại mật khẩu. Trạng thái
  Brain trả về cho biết mạng/IP và kết quả kết nối. Không tự gửi lại khi nối lại.

## Vòng đời thao tác và kết nối

Ở ga mặc định 1%, bấm Tiến gửi `{"t":"drive","action":"forward","speed":64}`
ngay và lặp mỗi 50 ms khi giữ. Giữ đồng thời ga và hướng gửi lệnh rẽ cong;
nhả hướng khi còn giữ ga trở về đi thẳng. Nhả ga dừng và xóa cả hướng đang giữ,
tránh quay tại chỗ bất ngờ. Tiến và Lùi đồng thời hủy lệnh và phải nhấn lại;
khi giữ một bàn đạp, hai hướng rẽ chồng nhau ưu tiên hướng nhấn sau. Nếu chỉ
quay tại chỗ, hai hướng đối nhau vẫn hủy lệnh.
Không có hàng đợi MOVE hoặc khôi phục thao tác sau STOP/đổi mode.

**Bật né tránh** có trên trang chính và màn hình ngang khi Motion hỗ trợ.
Bật công tắc khi Manual đang kết nối, sau đó giữ Tiến hoặc phím W để Motion
tự chọn hướng né. Lệnh tiến kết hợp Trái/Phải ưu tiên hướng người lái,
kiểm trước và bên tương ứng. Nhả hướng nhưng vẫn giữ Tiến thì trở lại tự né.
Xoay tại chỗ bằng tay và tự xoay đều chỉ xét cảm biến bên cùng hướng;
U19 và VL không chặn/cắt xoay. U19 vẫn quyết định tiến, VL quyết định lùi.
Khi chưa có lối, xe đứng đo tiếp và có thể tự đi lại mà không cần nhả/bấm
nếu heartbeat còn hợp lệ. Hết lease hoặc mất ACK vẫn phải thao tác mới.
Đổi công tắc hủy lần giữ hiện tại. Nhả ga hoặc bấm STOP để dừng. Trang đặt
lại công tắc khi mất kết nối, đổi sang AI hoặc Motion vào bảo trì.
Bản thử hiển thị pha xoay từng bước, tìm đường/đo lại và đứng chờ lối trên
cả trang chính và màn hình ngang. `search_timeout` là tên wire tương thích
của trạng thái đứng chờ, không phải mất lệnh; `lease_expired`/`ack_lost` vẫn
báo lỗi thật và yêu cầu thao tác mới. Xem chính sách thử lại trong
[review Manual: quyền theo chu kỳ đóng/mở](continuous-manual-review.md#review-trên-baseline-b793241-quyền-theo-chu-kỳ-đóngmở).
Số đo cảm biến gửi mỗi 500 ms. Phản hồi trạng thái điều khiển vẫn mỗi 100 ms.
Mốc Motion mới `simplev1-eaff7db31aa8` (source `92b3881`, 13/12/2026) đã OTA;
người dùng báo giữ Tiến không thấy nút tự nhả hoặc dashboard báo hết hạn trước
khi nhả. Log vẫn có `lease_expired`, chưa xác định nguyên nhân hay thời điểm
tay nhả. Xem [ghi nhận thực tế và giới hạn](continuous-manual-review.md#ghi-nhận-thử-thực-tế-motion-eaff7db31aa8).
Không coi quan sát đó là xác nhận đầy đủ xoay, lùi, tự né và các chu kỳ mới
trên xe. `simplev1-9695e541ea89` là mốc OTA lịch sử.
Trong bản review sau `f1a4733` (chưa OTA), bộ đếm hết lease từ boot được hiển
thị riêng ở cả hai layout khi STATUS fresh, kể cả nếu phase đã về idle trước
khi nhận STATUS. Đó là lịch sử tích lũy, không phải lỗi của lượt giữ đang chạy.
Cockpit cũng hiện lý do client tự hủy do nhịp gửi gián đoạn/backpressure.
Không thay đổi lease/ACK/STOP hoặc coi sửa hiển thị là sửa nguyên nhân gap;
xem [điều tra lease](hold-lease-review.md#điều-tra-tiếp-trên-f1a4733-sau-lần-thử-thực-tế-13122026).
Nút **Cài đặt** ở cả hai giao diện mở cùng một hộp chọn **30 / 40 / 50 / 60 / 70 cm**.
Mặc định 50 cm khi Motion khởi động. Đổi mức sẽ dừng lượt đang giữ và chỉ
hiển thị đã áp dụng sau khi Motion trả STATUS với ngưỡng mới. **Tắt Né tránh**
trả cả bốn hướng về lái tay. Khi bật, Motion chặn hướng theo cảm biến và có thể
tự chọn hướng khi giữ Tiến.

Socket bận ngắn thì bỏ lần lặp đó, giữ thao tác vật lý; không xếp thêm MOVE.
Tắc liên tục150ms thì hủy giữ, gửi neutral và cần nhấn lại. STATUS cũng không
xếp thêm vào socket đang bận. ACK lặp không ghi lại thông báo/DOM mỗi20Hz;
nhả, cancel, STOP và deadline500ms của Motion giữ nguyên.

Pointer capture giữ được sự kiện nhả ngoài nút. Pointer cancel, mất capture,
blur, trang hidden, đóng trang và focus ô nhập đều xóa thao tác giữ. Phím repeat
không tạo lượt giữ mới. WSAD và Space không điều khiển khi đang nhập liệu.
Thay mode/generation từ STATUS cũng xóa giữ, không phát lại lệnh cũ.
Các phím hướng còn giữ được ghi trong sessionStorage của tab; sau khi tải lại,
đổi kết nối hoặc quay về tab, phải nhả hết các phím hướng đã giữ rồi mới lái
bằng phím tiếp. Nếu nhả ngoài cửa sổ và trang không nhận sự kiện nhả, bấm rồi
nhả lại từng phím đang giữ trước đó. Nếu trình duyệt chặn sessionStorage, Motion
vẫn có cơ chế ngắt kết nối và deadline độc lập; không dựa vào lưu phím để dừng.

Trang yêu cầu `{"t":"status"}` mỗi 100 ms. Sau 1000 ms không có STATUS hợp lệ,
Web xóa giữ và gửi đúng một neutral nếu trạng thái cuối là Manual; không gửi
STOP lặp, không gửi neutral trong AI. Phản hồi mới cho phép bấm lại nhưng không
khôi phục giữ. Deadline Manual **500 ms thuộc Motion**, độc lập heartbeat và
thời gian chạy JavaScript. Web không thay thế deadline này.

Khi WebSocket đóng, Web xóa thao tác giữ, khóa nút lái và hiển thị lý do.
Trang thử nối lại sau lỗi đường truyền. Nếu tab khác tiếp quản hoặc phiên
bị chặn, dùng nút **Kết nối lại**. Mỗi lần nối lại cần thao tác lái mới.
AI tiếp tục theo deadline riêng khi Web ngắt.

## Dữ liệu hiển thị

Mở [bảng đo độ trễ Web đến FPGA ACK](latency-measurement.md) bằng `/#latency`.
Mục **Cảm biến Motion** hiển thị khoảng cách laser, mức DO dò mép và dữ liệu
MPU. Mục **Thông tin kết nối & chẩn đoán** hiển thị cấu hình đề-pa.

`status` dùng đúng shape firmware: `build`, `mode`, `action`, `speed`, `left`,
`right`, `reason`, `generation`; `fpga` gồm connected/applied_seq/count/seen;
`brain` gồm connected/wifi/cloud/listening/speaking/ssid/ip/wifi_result;
`diag` gồm UART, SPI, latency_count/p50/p95/p99/max (µs), heap (byte), uptime_ms.
Chi tiết nằm trong mục chẩn đoán thu gọn. Không có pin, tuning, ARM hoặc PIN.
Encoder một OUT chỉ đếm cạnh lên, không suy chiều từ duty.

`simulator:true` luôn hiện **MÔ PHỎNG · Không phải xe thật**. Trang không tự
tạo số đo, không giả ACK hoặc chèn logic phân xử. `result` chỉ báo nhận/từ chối
yêu cầu; mode/action/PWM vẫn lấy từ STATUS. Không echo reason thô của result
để tránh một phản hồi Wi-Fi chứa thông tin nhập bị hiển thị lại.

## Kiểm thử và ảnh

```powershell
python -m pip install -r test/browser/requirements.txt
python -m playwright install chromium
# Khởi động utils/simulator.py theo README của utils, dùng cổng 8783.
python test/browser/test_dashboard.py --port 8783
```

Suite chỉ gửi lệnh khi STATUS có `simulator:true`. Server cần FPGA/Brain/cloud
khỏe để thử cả mode AI; chạy tuần tự, không dùng chung cổng với một browser
suite khác vì cơ chế takeover. Proxy Playwright của test mất STATUS chỉ lọc
phản hồi từ server thật; không tạo dữ liệu hoặc phân xử thay lõi C++.

Ảnh sau khi chạy server thật: `test/browser/output/dashboard-desktop.png`,
`dashboard-mobile.png`, `dashboard-desktop-viewport.png`,
`dashboard-mobile-viewport.png`. Thư mục output là
bằng chứng sinh ra, không commit. `--output` đổi vị trí, `--only` lọc test.
`--layout-only` chỉ kiểm bố cục file tĩnh ở 1440/390/320 px; ảnh mang tiền tố
`layout-offline-`, không được coi là kiểm thử tích hợp điều khiển.

Các phép thử bao gồm bấm ngay, giữ 20 Hz, thả, nhiều phím, cancel/lost capture,
blur/hidden/input focus, STOP/Space, mode/listen, Wi-Fi, STATUS quá hạn Manual
và AI, takeover, refresh, reconnect tường minh, đúng dấu bốn hướng, STOP luôn
trong viewport và không tràn ngang. Browser test/build không thay nghiệm thu
FPGA, motor, reset, mất liên kết hoặc dừng vật lý trên xe.

## Lịch sử nghiệm thu ngày 10/11

Xem [mốc tích hợp hiện tại](current-release.md) cho bản đang chạy.

- Ngày 10/11/2026: 17/17 browser tests đạt với `simplev1-host`, server cổng
  8783 dùng lõi C++ native. Ảnh desktop/mobile đã chụp và xem trực tiếp.
- Bấm ngay và chu kỳ giữ được đo trên browser/host; không phải số đo độ trễ
  ESP32, UART, SPI hay motor. Các trường latency chưa đo hiển thị `—`.
- Layout tĩnh 1440/390/320 px, cú pháp JS/Python, README và khoảng trắng đạt.
- Lượt sửa giữ nút:22/22 ca browser đạt, gồm backpressure ngắn/dài, giữ touch3s
  và AI mặc định3s. Có tái hiện FAIL của code cũ bằng WebSocket native trước sửa;
  không dùng các số host này để công bố độ trễ Wi-Fi thật.
- Người dùng xác nhận trên điện thoại sau nạp: giữ/nhả mượt, hết chập chờn;
  AI mặc định khoảng3giây rồi về0, thử với VM ngắt và chưa motor.
- Native DLL dùng tên theo hash nên chạy lại suite trong khi simulator mở được;
  unittest/cấu trúc đã được chạy lại và đạt. Browser chuẩn không cần mở COM.
- Web phần cứng đã được người dùng kiểm bốn hướng ở30%; AI trái/phải khớp log
  Motion −405/+405 và +405/−405, sau khoảng1s về0. Các số là duty/ACK, VM còn ngắt.
- Firmware/RTL và bằng chứng board tổng hợp ở [verification.md](verification.md).
