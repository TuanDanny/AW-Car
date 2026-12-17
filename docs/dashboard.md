# Dashboard Motion simplev1

## Review tích hợp thiết kế người dùng (15/12/2026)

Baseline `79863da6f46c3e3b5fd088934c253487ca1dbf96`. Nguồn thiết kế
`web-tu-chinh/index.html` (SHA-256
`e105179b3e09e7239602b20ea9fdb05f175550c7f1367b6bb9336949123ec17c`)
giữ nguyên và không đưa vào commit. Dùng HTML/CSS của người dùng, giữ
JavaScript Motion từ baseline nguyên văn (đối chiếu script sau chuẩn hóa
xuống dòng). Không đổi contract WS, firmware điều khiển, sensor hay Wi-Fi.

Giữ màu xanh–trắng, logo/header, card điều khiển và Brain, Wi-Fi, telemetry,
footer dự án/liên hệ, dock STOP; cockpit nền xanh đậm, sơ đồ xe và bốn ô
theo hướng, mũi tên, menu động tác dưới cụm nút góc phải. Chỉnh nhỏ để
giữ chức năng: h1 cho tên AW-CAR, nhãn MÔ PHỎNG, đơn vị mm và tên cảm biến,
hiển thị trạng thái lỗi thay cho khoảng cách, điều chỉnh kích thước/vị trí
ô và vùng nút trên màn nhỏ, STOP tổng quan tối thiểu 54 px, mở sẵn lịch sử
Wi-Fi. Giữ cảnh báo DO thô và PWM không phải tốc độ. Sơ đồ không theo tỷ lệ,
không suy góc, vị trí hay vùng quét từ hình. Các ID/nút điều khiển của
thiết kế đã có chức năng tương ứng trong Motion; không thêm backend giả.
Footer trường/khoa, email, điện thoại/Zalo vẫn là nội dung chờ tác giả
cung cấp; không phải chức năng gửi liên hệ. Không thêm thông tin cá nhân.

| Kiểm thử | Kết quả |
|---|---|
| Browser riêng 8843 | 61/61 PASS, 131,240 s |
| Sa bàn riêng 8844 | 82 cảnh PASS; 1 hazard fail-open dự kiến |
| Native sim | 178 cảnh PASS, gồm các ca lịch sử né của 79863da |
| Host C++ / unittest | 135771 assertions PASS; 59 PASS + 1 skip browser opt-in |
| Motion build | PASS `simplev1-a0a0e820273e`, 1204528 bytes |
| Brain build | PASS `simplev1-ce867c8e8f1c` |
| RTL/Gowin | Không chạy lại, không đổi RTL/constraints |

Ca60 nay kiểm sơ đồ đúng hướng, ô không chồng nhau, hiển thị lỗi, hit-test
nút chính và từng nút bổ sung khi mở menu ở 844×390, 667×375, 568×320.
Ca15 kiểm desktop/mobile/320 px, STOP cố định. Ca61 giữ kiểm ngón thứ hai
mở/đóng cài đặt, STOP, neutral và không replay. Các test WS/timeout/AI/Wi-Fi
khác giữ nguyên. Hai lần thử targeted ban đầu phát hiện h1 thiếu và kiểm
chữ PWM phân biệt hoa/thường; bổ sung h1 và điều chỉnh phép so chữ không
phân biệt hoa/thường, không nới kiểm điều khiển. Sa bàn lần đầu kết nối
bị từ chối khi server chưa sẵn sàng; kiểm HTTP 200 rồi chạy lại đạt.
Mốc mất heartbeat tới zero mô hình 255000 us, hidden FIFO 264000 us,
không hồi sinh hold; không phải đo xe thật.

Kiểm tra cấu trúc trực tiếp báo lỗi do thư mục nguồn thiết kế riêng
`web-tu-chinh/` chưa track ở root. Giữ thư mục người dùng, không sửa
validator hoặc bỏ kiểm. Xuất Git index vào `build/custom-web-index-review/`
và chạy nguyên `utils/check_repo.py` + unittest trên snapshot các file
được commit: PASS. Không tính hai README đang chỉnh dở và bản thiết kế
riêng vào snapshot. Build Motion trên worktree thực tế trước commit,
gồm hai README đang dở; không coi build ID là bằng chứng checkout sạch.

SHA-256 app Motion:
`bf53db6206c3be24ec51a4289f47585317037b6806d10886eae11b281a454cde`.
Ảnh review `build/custom-web-review/`, log sa bàn
`build/custom-web-vehicle-review/`, native `build/custom-web-native-review/`.
Demo riêng: `python utils/simulator.py --port 8843`,
http://127.0.0.1:8843. Không chiếm 8837/8842. Dừng riêng server kiểm sa bàn
8844 sau khi xong. Không commit ảnh/build/log, không push, OTA, flash hay
truy cập xe. Chưa kiểm điện thoại vật lý, motor, timing ESP/Wi-Fi thực;
fail-open vẫn có nguy cơ va chạm. Chờ review và phê duyệt trước OTA.

## Hướng dẫn hiện hành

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
- **Manual**: trang tổng quan chỉ chọn chế độ, cài ga/né tránh và mở cockpit;
  không có nút hướng và không gửi lệnh lái bằng W/S/A/D. Chọn **Mở điều khiển ngang**,
  sau đó giữ **Tiến**, **Lùi**, **Quay trái**, **Quay phải** hoặc W/S/A/D.
  Trái/phải quay tại chỗ. Trong cockpit:
  Mũi tên Tiến/Lùi bên trái, Trái/Phải bên phải. Giữ Tiến/Lùi
  đồng thời Trái/Phải để rẽ. Điện thoại cần xoay ngang; thoát màn hình hoặc xoay
  về dọc hủy thao tác giữ. Điện thoại có con trỏ cảm ứng chính ở chế độ dọc chỉ
  hiện yêu cầu xoay, không giả xoay; desktop không bị khóa do tỷ lệ cửa sổ.
  Mở nhóm động tác bổ sung trong cockpit để dùng sáu động tác cung/pivot.
  Góc trên trái có sơ đồ xe nhìn từ trên với bốn ô: U19 trước, U20 trái,
  U21 phải và VL sau. Sơ đồ minh họa hướng, không theo tỷ lệ hay vùng quét thật.
  Mỗi ô chỉ hiện mm nếu mẫu hợp lệ, nếu không thì hiện trạng thái
  mất ECHO, tín hiệu yếu, quá hạn/lỗi/thiếu; không biến mẫu lỗi thành số đo.
  Góc trên phải có bánh răng Cài đặt, STOP, X thoát; nhóm sáu động tác bổ sung
  mở dưới cụm ba nút. Popup chứa Manual/AI,
  Né tránh, ngưỡng, thanh ga và giá trị ga, PWM và nối lại khi mất kết nối.
  STOP trong tiêu đề popup luôn thao tác được khi cuộn. Mở/đóng popup hoặc
  đổi ga hủy giữ; phải thao tác mới, không tự chạy lại. Phần trăm ga không phải km/h.
  Bánh răng và nút đóng popup xử lý ngay pointerdown, kể cả ngón thứ hai khi
  đang giữ Tiến; không chờ click tổng hợp. Vẫn hỗ trợ kích hoạt bằng bàn phím.
- **Thanh ga** 0–100%, mặc định 1%. Ga 0% gửi duty mục tiêu 0%.
  Dải ga 1–100% được quy đổi tuyến tính sang duty mục tiêu 64–100% và làm tròn
  đến phần trăm nguyên. Ga 1% mới tương ứng ga 35% cũ. PWM trái/phải dùng thang ±1350
  và có thể cao hơn duty mục tiêu trong lúc đề-pa.
- Nhấn **STOP** hoặc Space ngoài ô nhập để gửi STOP ngay. Motion chuyển
  Manual và đổi generation; Web chờ STATUS xác nhận, không tự báo đã dừng.
  Thanh STOP cố định dưới màn hình tổng quan; cockpit có STOP, thông báo lỗi và
  nút nối lại trong popup. Thoát cockpit hủy giữ; phím đang giữ phải nhả trước khi lái lại.
- **AI** khóa bốn nút Manual. STOP, đổi mode, Bắt đầu nghe và Dừng nghe vẫn
  dùng được. Web không phân xử lệnh AI và không kéo dài thời lượng AI.
- **Wi-Fi AI và quản trị** lưu mạng trên Motion và gửi tên mạng/mật khẩu tới Brain.
  Không đổi kết nối AP của điện thoại. SSID 1–32 byte, mật khẩu 0–64 byte UTF-8;
  mật khẩu trống dành cho mạng mở. Trang xóa ô mật khẩu ngay khi gửi, không
  log, lưu localStorage/cookie, ghi URL hay hiển thị lại mật khẩu. Trạng thái
  Brain trả về cho biết mạng/IP và kết quả kết nối. Không tự gửi lại khi nối lại.

## Mạng hiện tại và lịch sử Wi-Fi

AP điều khiển AW-CAR (192.168.4.1) khác STA kết nối router. Hai thẻ Motion/Brain
đọc riêng SSID và IPv4 từ STATUS hiện có, không suy một board theo board kia.
Motion cần `motion_network.online`; Brain cần `brain.connected` (UART còn
mới) và `brain.wifi`. IP rỗng/0.0.0.0/không hợp lệ hoặc STATUS quá hạn không
được hiển thị như kết nối hiện tại. Mất UART không kết luận Brain mất Wi-Fi.
Không tăng nhịp polling; các trạng thái vẫn theo telemetry firmware, không
phải kiểm tra kết nối router độc lập từ trình duyệt.

Lịch sử trên trình duyệt (`awcar-wifi-history-v1` trong localStorage) chỉ lưu tối đa
10 SSID phân biệt, ưu tiên mạng mới quan sát thấy kết nối thành công (có SSID và
IPv4 hợp lệ), không lưu IP, mật khẩu, hay yêu cầu kết nối thất bại. Chọn tên mạng
chỉ điền SSID và xóa ô mật khẩu; người dùng nhập lại rồi bấm Kết nối Wi-Fi.
Xóa từng tên hoặc cả danh sách không xóa cấu hình trên board. Mạng đang nối có
thể được ghi lại sau reload/kết nối mới; khi localStorage bị chặn, danh sách chỉ
tồn tại trong phiên trang và có thông báo. Lịch sử không đồng bộ giữa thiết bị
hoặc origin khác nhau.

Khảo sát firmware: Motion dùng `simple_sta` trong NVS, một cấu hình STA hiện tại;
Brain dùng kho `wifi` của SsidManager, tối đa 10 cấu hình ứng viên kèm mật khẩu,
không phải nhật ký đã kết nối thành công. STATUS chỉ công bố trạng thái hiện tại,
không xuất danh sách cấu hình Brain. Vì vậy không thể phục hồi đầy đủ lịch sử
trước bản dashboard này hoặc các mạng chưa từng quan sát; không đọc thêm NVS,
không xuất mật khẩu, không thay cơ chế lưu credentials hay tự kết nối của hai board.
Form gửi Wi-Fi hiện có vẫn gửi cấu hình cho cả hai board khi người dùng yêu cầu.
Không đưa ra cam kết mới về mã hóa credentials lưu sẵn trên firmware.

## Vòng đời thao tác và kết nối

Ở ga mặc định 1%, bấm Tiến gửi `{"t":"drive","action":"forward","speed":64}`
ngay và lặp mỗi 50 ms khi giữ. Giữ đồng thời ga và hướng gửi lệnh rẽ cong;
nhả hướng khi còn giữ ga trở về đi thẳng. Nhả ga dừng và xóa cả hướng đang giữ,
tránh quay tại chỗ bất ngờ. Tiến và Lùi đồng thời hủy lệnh và phải nhấn lại;
khi giữ một bàn đạp, hai hướng rẽ chồng nhau ưu tiên hướng nhấn sau. Nếu chỉ
quay tại chỗ, hai hướng đối nhau vẫn hủy lệnh.
Không có hàng đợi MOVE hoặc khôi phục thao tác sau STOP/đổi mode.

**Bật né tránh** có trên trang chính và trong popup màn hình ngang khi Motion hỗ trợ.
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

Mở [bảng đo độ trễ Web đến FPGA ACK](latency-measurement.md) bằng `/#latency`,
vào cockpit để thao tác và thoát cockpit để xem bảng đo.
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

Review giao diện mới (baseline `a06a090`, chưa OTA): browser 58 ca PASS, sau
chỉnh bố cục/nhãn mô phỏng chạy lại ca15 và ca56 PASS. Sa bàn browser 82 cảnh
PASS và 1 nguy cơ fail-open dự kiến tái hiện; không đổi source động lực.
Unittest 60 ca (59 PASS, 1 skip browser opt-in), native 123009 assertions.
Build Motion `simplev1-0b58925e87bc` (1183984 byte), SHA-256
`c2d4b64b9cebc46e5f53810bfcffc8fbcbb9e68207d2ab1ed1b4bc8e8c047646`, Brain
`simplev1-ce867c8e8f1c` PASS; RTL 4/4 PASS (watchdog 500 ms), không chạy lại
Gowin vì không đổi RTL. Không nạp board. Các ảnh và log nằm cục bộ trong
`build/dashboard-overview-review/` và `build/vehicle-overview-review/`, không
commit. Demo xem ở localhost: chạy `python utils/simulator.py --port 8827` rồi
mở `http://127.0.0.1:8827`; chỉ dùng SSID/IP giả lập. Không coi các kết quả
này là nghiệm thu Wi-Fi, flash, NVS, motor hoặc xác định nguyên nhân lease hết hạn
trên xe thật. Giữ lịch sử điều tra `a06a090` riêng.

Review cockpit bốn hàng dọc (baseline `a08dd45`, chưa OTA): bảng cảm biến
ở góc trái trên, ba nút góc phải, ga/chế độ trong popup. Ca đa chạm 61 tái hiện
timeout mở popup trước sửa; sau khi chuyển bánh răng và đóng sang pointerdown,
cả hai nhánh (có/không STOP trước khi đóng) PASS, không phát lại lệnh của ngón 1.
Kiểm cả thao tác mới ngay sau khi đóng: việc hủy giữ diễn ra trước khi đóng,
không nằm trong sự kiện close đến trễ. Ca60 kiểm bảng bốn hàng và hit-test ở
844×390, 667×375, 568×320; desktop và portrait cũng được kiểm.

| Kiểm thử | Kết quả |
|---|---|
| Browser chạy riêng cổng 8839 | 61/61 PASS, 135,601 s |
| Sa bàn cột dọc | 82 cảnh PASS, 1 hazard fail-open dự kiến |
| Host C++ / unittest | 123009 assertions PASS; 59 PASS, 1 skip browser opt-in |
| Motion build | PASS `simplev1-f7a29b1946fd`, 1188496 bytes |
| Brain build, RTL | PASS `simplev1-ce867c8e8f1c`, RTL 4/4 trong đợt cockpit trước chỉnh CSS/đa chạm; source Brain/RTL không đổi |
| Kiểm tra repository / diff | PASS |

Lượt browser chạy song song build/sa bàn đạt 60/61: ca01 đo 112,4 ms từ
pointerdown tới drive đầu, vượt giới hạn 25 ms của fixture. Chạy lại riêng
61/61 PASS, không thay code điều khiển hoặc nới assert giữa hai lượt. Không
quy chắc chắn nguyên nhân lần FAIL cho tải máy và không coi rerun là chứng
minh độ trễ realtime. Sa bàn đo 250000 us từ receipt cuối tới zero khi bỏ
heartbeat; FIFO giả lập 262000 us, không hồi sinh hold đã hết lease. Đây vẫn
là số liệu mô phỏng, không xác định nguyên nhân lease trên xe.

SHA-256 Motion app `0051c117bc311812f3452076a74d67ed269ea0ae02f3f683bb5d4ba23bb76751`
(build trước commit, đã đối chiếu file). Ảnh cuối trong
`build/dashboard-paint-column-isolated/`, sa bàn trong
`build/vehicle-paint-column-final/`; bằng chứng trước/sau đa chạm trong
`build/dashboard-paint-touch-before/` và `build/dashboard-paint-touch-after/`.
Demo hiện dùng `python utils/simulator.py --port 8837` và `http://127.0.0.1:8837`.
Không commit build/log, không chạy lại Gowin vì RTL không đổi, không push,
OTA, flash hay điều khiển xe thật. Hai README chỉnh dở ngoài phạm vi giữ nguyên.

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
