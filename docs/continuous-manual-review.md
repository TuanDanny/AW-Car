# Review: Manual giữ liên tục khi bật Né tránh

## Phân biệt quyền fail-open và bằng chứng U19 thông thoáng (14/12/2026)

Baseline: `4a2f521bc7d9b0dec9f289c01e50a038d1408262` trên
`codex/ultrasonic-sensors`. Motion đang chạy theo ghi nhận OTA ở
[current-release.md](current-release.md): `simplev1-f7a29b1946fd`. Lượt này
chỉ kiểm thử phần mềm; không truy cập xe, không OTA/flash, không đổi Brain/RTL.

**Tái hiện RED trước sửa:** thêm `front_clear_evidence()` trong
`test/host_tests.cpp` và chạy `python utils/build_host.py` khi source Motion
vẫn nguyên baseline. Test gọi cùng đường chuyển đổi `guard_sample` như
`runtime.cpp`, rồi `FrontAvoidance::update` với quan sát thô riêng biệt.
Giữ Tiến liên tục, heartbeat 50 ms, ACK/gyro giả lập hợp lệ, ngưỡng 500 mm,
U19 báo 400 mm, chỉ một hướng khả dụng 900 mm (hai bên còn lại 400 mm,
VL chặn tại 600 mm nếu không phải hướng cần thử). Sau 5 s có đúng một bước
và đang đứng chờ. Hai lần cho U19 không dùng được trong 1,5 s, mỗi lần sau
đó khôi phục mẫu 400 mm trong 4 s; các hướng và vật cản vẫn cố định.
Tiến khi U19 lỗi phải vẫn được phép. Sau khi số đo gần trở lại, không được
tự cấp lại bước đã dùng chỉ vì mất mẫu. Ba hướng độc lập × bảy loại lỗi
(no echo, weak, unavailable, stale >250 ms, chưa có mẫu, timestamp tương lai,
mm=0) đều sai: mỗi tổ hợp thêm hai bước thừa (42 tổng), exit 1 tại
`failures==0`. Đây là số bước lệnh mô hình, không phải số lần xe thật xoay.

**Nguyên nhân và sửa:** `guard_sample` cũ trả `clearance+50` và timestamp
hiện tại, quality mặc định Measured. `FrontAvoidance::update` vì vậy tính
đủ 1 s thông thoáng giả và xóa lịch sử trái/phải/sau. Mẫu guard không dùng
được nay trả `{0,0,RangeQuality::Unavailable}` (không phải đo 0 mm);
không tạo khoảng cách/timestamp mới. Bỏ tham số clearance thừa ở helper;
Runtime và fixture `test/sim_api.cpp` cùng gọi helper. Quan sát thô và
telemetry không thay đổi. Các guard vốn chỉ chặn khi có mẫu Measured còn
mới và gần, nên fail-open vẫn cho đi; nhánh xác nhận U19 thông thoáng chỉ
chấp nhận mẫu đo thật còn mới. Quy tắc đóng/mở từng hướng vẫn dùng quan sát
thô. Không thay ngưỡng 300–700 mm, hysteresis 150 mm, xác nhận 100 ms,
reset encounter 1 s, pulse xoay 200 ms/lùi 150 ms, settle 250 ms, PWM,
lease 250/500 ms, STOP, ACK, AI hoặc protocol/dashboard.

**GREEN:** cùng 21 tổ hợp không còn bước thừa; mỗi tổ hợp vẫn có đúng một
bước khi hướng liên quan đóng/mở thật và một bước khi U19 đo 900 mm liên
tục 1,5 s rồi gặp vật mới. Kiểm cả mẫu guard thiếu/không hợp lệ không có
mm/timestamp và biên tuổi 249999/250000/250001 us trên ma trận 1.400 ca.
Mô phỏng xác định thêm ba cảnh 31 s `front_evidence_left/right/backward`,
theo nhịp thu mẫu mô hình và ACK gói trước. U19 no echo ở 5–7 s và 11–13 s,
gần lại ở 7/13 s, hướng đóng 17 s, mở 19 s, U19 thật sự xa 24–26 s rồi
gần. Kết quả chỉ có ba bước mỗi cảnh: ban đầu 928 ms; mở hướng
19213/19279/19186 ms; sau U19 thật sự xa rồi gần 26470 ms. Không nhả/nhấn
lại, không expiry/ACK loss; fail-open vẫn có lệnh Tiến ở cả hai cửa sổ
no echo; cuối cảnh đứng chờ. Xem CSV và summary trong
`build/front-clear-evidence-review/` (không commit log sinh tự động).

| Kiểm tra trên bản sửa | Kết quả |
| --- | --- |
| Host C++ | 135771 assertions PASS, gồm 21 ca mới; native DLL `simple_sim_ec4927847842.dll` |
| Unittest | 59 PASS, 1 skip browser opt-in |
| Mô phỏng xác định | 178 cảnh PASS, gồm ba cảnh mới |
| Browser riêng, cổng 8840 | 61/61 PASS (132,419 s); ảnh tại `build/front-clear-evidence-browser/` |
| Sa bàn riêng, cổng 8841 | 82 cảnh PASS; 1 hazard fail-open dự kiến tái hiện, không tính vào tránh va chạm thành công |
| Motion và Brain | Build PASS, không flash |
| RTL/Gowin | Không chạy lại: không đổi RTL/constraints |

Sa bàn kiểm mất mẫu/yếu/quá hạn cả bốn hướng, STOP/nhả/ACK, mất lease
và không replay. Mất heartbeat tới zero mô hình 266000 us; hidden FIFO
253000 us, gap gửi tối đa 64 ms. Đây là thời gian host có jitter, không
phải đo motor. Browser kết thúc exit 0 dù server Windows có log
`WinError 10054` khi kết nối đóng. Hai server thử đã dừng riêng sau test.

Motion candidate `simplev1-0d8a209c42b8`:
`build/motion/simplev1_motion.bin`, 1188496 bytes, SHA-256
`5a17f8a201587836e3a6e1475ab8c343b95669d74877554e0cf12acc88320314`.
SDK config SHA-256
`6a8a5d99f7f1c8c1b346cd55356002138b6f4dbe8c12b3bd228d5da546e67f3b`.
Build thực hiện trên worktree trước commit, gồm bản sửa source và hai
README trục cảm biến đang chỉnh dở (không đưa vào commit này).
Hash app đối chiếu trực tiếp với manifest; `flashed:false`.
Brain source không đổi, build lại PASS `simplev1-ce867c8e8f1c`.
Không dùng chuỗi build ID để khẳng định checkout sạch. Mốc Motion đang
chạy trên xe vẫn là mốc được ghi nhận trước đó, không phải candidate này.

**Giới hạn:** mất ECHO/weak/lỗi vẫn có thể dẫn tới va chạm hoặc cho tiến
vào vật đang tồn tại; không coi là an toàn tuyệt đối. Nếu môi trường thực
sự đổi trong lúc U19 không đo được, lịch sử không tự reset; cần bằng chứng
đóng/mở hợp lệ hoặc U19 thoáng thật, hoặc lượt giữ mới. Nhiễu kéo dài giả
dạng chuỗi mẫu Measured hợp lệ vẫn không phân biệt được với vật thật.
Chưa thử phần cứng, chưa đo quãng dừng/góc xoay; người dùng ghi nhận
ước khoảng 35–45° trên xe trước đây, không phải kết quả đo của bản sửa.
Không thay thời gian xoay 200 ms. Bản sửa cần review độc lập trước OTA.

## Ghi nhận thử thực tế Motion eaff7db31aa8

Ngày 13/12/2026, trên nhánh `codex/ultrasonic-sensors`, Motion đã được OTA
firmware `simplev1-eaff7db31aa8`, tương ứng source commit `92b3881`
(`92b38819440c4d4c2d001eb6957398246dc9f95a`). SHA-256 app:
`11c32686acaeb1c72bcbb9b108cd492f70e75b04e9ad97a8dc36cd37dd3f123b`.
Đây là mốc Motion mới hơn, không phải xác nhận lại phiên bản Brain hoặc FPGA.
Build được thực hiện trước commit source; không dùng riêng chuỗi Git nhúng
để xác định nội dung firmware.

| Bằng chứng của lượt thử/kiểm tra | Phạm vi kết luận |
|---|---|
| Người dùng đã giữ Tiến và báo không thấy nút tự nhả hoặc dashboard báo hết hạn trước khi nhả | Quan sát thực tế của người dùng, không phải timeline đầy đủ của sự kiện input/WebSocket |
| Log có `lease_expired`; sự kiện gần nhất ghi khoảng cách giữa hai lệnh 253,4 ms trong `search_settle` | Có ghi nhận hết lease; khoảng cách vượt lease 250 ms, không xác định được thời điểm tay nhả hoặc nguyên nhân |
| Bộ đếm expiry sau đó từng lên 19 từ boot | Bộ đếm tích lũy, không quy cả 19 lần vào một lượt giữ Tiến |
| Bộ đếm SPI IO/frame/ACK đều 0 tại lần kiểm tra | Không ghi nhận lỗi thuộc các bộ đếm đó tại mẫu kiểm tra; không chứng minh toàn bộ flow hoặc độ ổn định SPI mọi thời điểm |

Hai loại bằng chứng (quan sát trên dashboard và log) được giữ độc lập: không
đủ timeline đồng bộ để kết luận hết lease xảy ra trước hay sau khi người dùng
nhả, hoặc quy lỗi cho browser, mạng, mailbox hay firmware. Không kết luận
lease đã hết lỗi; không thay đổi deadline chỉ từ ghi nhận này. Xem
[điều tra lease tiếp theo](hold-lease-review.md#điều-tra-tiếp-trên-f1a4733-sau-lần-thử-thực-tế-13122026)
để biết đối chiếu file còn lưu, lỗi hiển thị tái hiện độc lập và kế hoạch thu
chẩn đoán (chưa xác định nguồn gốc gap trên xe; chưa OTA bản review).

Phạm vi thử thực tế được ghi nhận ở đây chỉ là giữ Tiến và quan sát nút/trạng
thái dashboard như trên; không có dữ liệu xác nhận riêng từng nhánh tự né,
chu kỳ đóng/mở, xoay, lùi, STOP/ACK/watchdog, hay số đo motor, góc, quãng dừng,
độ trễ Wi-Fi/SPI trên xe. Các kết quả hồi quy và build tại
[review quyền theo chu kỳ](#review-trên-baseline-b793241-quyền-theo-chu-kỳ-đóngmở)
là bằng chứng phần mềm/mô phỏng, không thay thế thử phần cứng. Mẫu không dùng
được vẫn fail-open, không phải bằng chứng đường trống; xoay chỉ xét bên cùng
hướng nên không bảo đảm khoảng hở toàn thân xe. Hysteresis 150 mm/100 ms chưa
hiệu chuẩn; nhiễu dài tạo chuỗi acquisition giống vật chuyển vẫn có thể cấp
quyền bước mới. Không khẳng định đã nghiệm thu an toàn tránh va chạm.

## Ghi nhận thử trên xe ngày 13/12/2026

Mốc lịch sử trước firmware `simplev1-eaff7db31aa8`; không gộp quan sát thoát
góc chết ở mốc này với lần giữ Tiến trên firmware mới.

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
  guard U19 để chỉ kiểm bên cùng hướng, xem các mục review bên dưới.
- `guard_blocked`, `search_timeout`, `search_blocked` là các pha chờ còn
  hiệu lực giữ, không phải lỗi lease. Chỉ `lease_expired` và `ack_lost` là
  pha yêu cầu nhả/thao tác mới; STOP, mất kết nối và nhả vẫn hủy lệnh.
- Ngân sách 3 s giới hạn đợt tìm lối, không giới hạn thời gian giữ. Duy trì
  lịch sử thử hai bên trước/sau tối đa một bước lùi trong cùng lượt gặp
  vật cản. Sau 3 s, tiếp tục khảo sát; hướng chưa thử vừa khả dụng có thể
  mở đợt mới. Không tự xóa lịch sử chỉ vì thời gian trôi qua. Nếu mọi hướng
  đã thử, chờ trước thông thoáng hoặc người lái thay đổi ý định; không có
  bản đồ/định vị để bảo đảm tìm được mọi đường khả thi. Giới hạn số lần thử
  ở đây là thiết kế lịch sử; bản `92b3881` thay bằng
  [quyền theo chu kỳ](#review-trên-baseline-b793241-quyền-theo-chu-kỳ-đóngmở).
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

## Review trên baseline 5347d4b: thử lại có bằng chứng

Chỉ thay đổi Manual tự né và diễn đạt trạng thái Web; không đổi giao thức,
thời hạn an toàn, ga/đề-pa, điều khiển kết hợp hay Manual tắt né. Giữ nguyên
hai README đang sửa dở của người khác; mục này thay chính sách lịch sử thử
trước/sau lùi trong tài liệu cũ, không thay các quy tắc trục cảm biến.

- Hết 3 s chuyển trạng thái đứng chờ còn hiệu lực, vẫn xử lý survey. Hướng
  chưa thử được xét mỗi lần dừng ổn định, kể cả MPU phục hồi mà mask khoảng
  trống không đổi. Chọn bên có mẫu mới hợp lệ xa nhất, rồi probe bên thiếu
  số đo. Nếu không đủ ngân sách cho xoay, chờ đợt mới thay vì ưu tiên lùi.
- Lưu khoảng cách bên lúc thử. Cho thử thêm tối đa một lần mỗi bên khi hai
  acquisition mới, hợp lệ, độc lập timestamp cùng xác nhận tăng >=150 mm
  và >= ngưỡng+50 mm. Hai mẫu giảm >=150 mm cập nhật mốc thấp để nhận ra
  trường hợp bị chặn rồi mở lại. Nếu lần đầu là probe thì hai mẫu hợp lệ
  thiết lập mốc, không tự coi chuyển từ no-echo sang đo được là thay đổi tư thế.
  Mẫu cũ/lỗi, nhiều tick đọc cùng timestamp và thời gian PWM không chứng minh
  thay đổi. Mất ổn định, ACK zero hoặc gyro hợp lệ làm mất xác nhận đang dở.
- Tối đa hai lần xoay mỗi bên và một lần lùi trong cùng lượt gặp vật. Ra
  lệnh lùi, kể cả bị cắt giữa bước, không xóa lịch sử. Sau lùi vẫn khảo sát
  từ dừng; phía chưa thử có thể thử, phía đã thử cần bằng chứng mới. Không
  dùng PWM để suy ra đã đổi vị trí hoặc góc.
- Khi trước cho phép tiến, không xóa lịch sử ngay. Chỉ làm mới khi đang tiến
  với U19 hợp lệ >= ngưỡng+50 mm liên tục 1 s. Fail-open và thoáng clear
  không reset lịch sử; vẫn có thể tiến/dừng theo chất lượng U19 như chính sách
  đã chốt. Không bảo đảm không dao động nếu cảm biến trước chập chờn. 150 mm,
  hai mẫu, 1 s và giới hạn retry là quyết định thiết kế thử nghiệm, chưa đo
  trên xe; có thể đứng chờ dù còn đường mà ba tia không quan sát được.

Đối chiếu log cũ: 26 bản ghi lặp của sự kiện receive-age cuối (27 lần tích
lũy), không phải 26 sự kiện độc lập; timeline thao tác không đủ. Mốc thử
`7e11a83` có bộ đếm 20 từ boot nhưng không biết lần nào thuộc lượt giữ thực
tế. Không nới timeout hoặc quy lỗi cho Wi-Fi/MPU/browser khi thiếu chứng cứ.

Native (5 ms tick, lịch phát/thu mẫu giả lập): thay đổi môi trường lúc
5500 ms -> vào pha thử lại trái 5750 ms, phải 5816 ms; sau lùi 5750 ms.
Hướng chưa thử mở trái 5551 ms, phải 5617 ms; VL mở 5620 ms; trước mở
5684 ms. MPU phục hồi lúc 5000 ms -> bước đầu 5284 ms. Vật trước xuất hiện
-> zero 3–134 ms (132 sweep), publish -> zero cùng tick và ACK zero 5 ms;
heartbeat mất -> zero 250 ms. Các số trên là từ fixture/CSV, không phải
latency Wi-Fi, SPI điện, motor, góc hoặc quãng dừng trên xe thật.

| Kiểm thử bản cuối | Kết quả |
|---|---|
| Host C++ | PASS 119348 assertions, 785 ca recovery, 10240 tổ hợp và 5120 chuyển tiếp, 1400 quality/age |
| Native reflex | PASS 166 kịch bản, 40 ca tìm lối, 15 ca giữ dài, 197 mốc nhả |
| Unittest | 59 PASS, 1 skip opt-in browser đã chạy riêng |
| Dashboard | 53/53 PASS trên localhost |
| Sa bàn 2D | 81/81 PASS, 1 hazard fail-open dự kiến tái hiện; mất heartbeat tới zero 257 ms |
| RTL FPGA | 4/4 PASS, watchdog đúng 13500000 clock (500 ms) |
| Motion build | PASS `simplev1-8c1adc1e9298`, 1173264 bytes |
| Brain build | PASS `simplev1-ce867c8e8f1c` |

Motion app SHA-256 `f7ab08a3a26340831248ec9bb10c62b412f44301477a723ced2a47e5806687c3`.
Build trước commit source; không nhận dạng source chỉ bằng chuỗi Git nhúng.
Log local: `build/front-avoidance-retry-review`, `build/dashboard-retry-final`,
`build/vehicle-retry-final`. Không đổi RTL, không chạy tổng hợp Gowin lần này.
Không push, merge, OTA, flash, truy cập board hay thử xe thật.

## Review trên baseline b793241: quyền theo chu kỳ đóng/mở

Mục này thay giới hạn hai lần xoay/một lần lùi trong cùng encounter của mục
trước. Tái hiện baseline bằng host test đối xứng: sau bước đầu và một retry,
U19 vẫn 400 mm, bên đã thử đóng rồi mở lại; cả trái và phải chỉ đạt 2/3 bước.
Không cần reset U19 hoặc nhấn lại để cấp quyền cho một chu kỳ mới.

`RetryEvidence` riêng cho trái, phải, sau: `Untried` cho bước đầu theo chính
sách cũ (kể cả fail-open); `AwaitClose` đợi đóng; `AwaitOpen` đợi mở. Xác nhận
mỗi nửa chu kỳ bằng ít nhất hai acquisition hợp lệ có timestamp tăng, trải
>=100 ms, khoảng cách giữa acquisition không quá TTL 250 ms, thu sau khi
ACK zero, MPU yên và settle. Ngưỡng đóng <= ngưỡng hướng, ngưỡng mở >= ngưỡng
hướng+150 mm. Ngưỡng chọn 500 mm tương ứng trái/phải 500/650 mm, VL 600/750 mm.
Mẫu vùng giữa, lỗi, quá hạn, timestamp lặp không hoàn thành xác nhận. Mất
điều kiện dừng/MPU hoặc bắt đầu bước mới xóa xác nhận đang dở; quyền của hướng
được tiêu thụ ngay khi vào pha chuyển động, kể cả khi bị cắt sớm. Không tích
lũy nhiều quyền, không làm mới do hết 3 s. Riêng lần xoay đầu có số đo hợp lệ
giữ ngoại lệ `InitialChange`: có thể thử lại một lần nếu tăng >=150 mm so với
mốc lúc thử, đạt ngưỡng mở, và cùng điều kiện acquisition; mọi bước tiếp theo
cần chu kỳ đóng/mở. Probe và lùi không có ngoại lệ tăng khoảng cách này.
150 mm/100 ms là thông số thiết kế thử nghiệm, không phải giá trị hiệu chuẩn.

Vẫn chọn xa nhất trong các hướng đủ quyền; thiếu mẫu chỉ cho bước đầu theo
fail-open, không phải bằng chứng cấp quyền mới. Không thay đổi guard trong bước
xoay (chỉ bên cùng hướng) hoặc lùi, 200/150 ms, settle 250 ms, lease/ACK/STOP,
watchdog, Manual kết hợp/tắt né, dashboard wire. Giữ reset encounter khi U19
thoáng hợp lệ liên tục 1 s; không còn phụ thuộc reset này để cấp chu kỳ mới.
Không suy góc/tư thế từ PWM; không có bằng chứng chuyển động vật lý chỉ vì số
đo thay đổi. Nếu khoảng trống không đạt ngưỡng mở hoặc không quan sát được
chu kỳ đóng thì vẫn có thể đứng chờ dù đường vật lý tồn tại.

Host kiểm 6 bước mỗi bên và 5 bước lùi (kể cả lùi đầu với mẫu thiếu), không
repress; nhiễu xen kẽ mỗi 50 ms, timestamp cached, no-echo/weak/error, vùng
hysteresis và cảnh tĩnh không tạo bước mới. Native chạy mỗi cảnh 21 s:

| Hướng | Tĩnh: số bước | 4 chu kỳ: số bước | Mở tới entry (ms) |
|---|---:|---:|---:|
| Trái | 1 | 5 | 231–351 |
| Phải | 1 | 5 | 219–377 |
| Sau | 1 | 5 | 191–221 |

**Phản ví dụ nhiễu dài:** cùng chuỗi khoảng cách, thời điểm và chất lượng đầu
vào có thể do vật di chuyển hoặc cảm biến lỗi trong cảnh vật lý không đổi.
Ba ca `cycle_false_report_*` có đúng năm bước và entry giống ba ca `cycle_*`
(lịch mở 5000/9000/13000/17000 ms); không thể phân biệt bằng tín hiệu hiện có.
Hysteresis lọc nhiễu ngắn nhưng không bảo đảm chống lặp nếu lỗi dài liên tục
tạo chu kỳ hợp lệ. Không tuyên bố giới hạn tổng số bước trong trường hợp đó;
chỉ giới hạn mỗi quyền một bước, deadline mỗi bước và dừng/đo lại giữa bước.
Đây là phản chứng về quan sát, không phải va chạm được đo hoặc xác suất lỗi.
Fail-open vẫn có nguy cơ va chạm. Không đo motor, góc, quãng trôi hoặc latency
Wi-Fi/SPI thật; số liệu trên chỉ từ fixture native.

### Kết quả hồi quy và build bàn giao

| Hạng mục | Kết quả trên bản sửa chu kỳ |
|---|---|
| Host C++ | PASS 122993 assertions; 785 recovery, 10240 tổ hợp cảm biến, 5120 chuyển tiếp, 1400 quality/age |
| Native reflex | PASS 175 kịch bản, gồm 9 ca chu kỳ/đối chứng/phản ví dụ |
| Unittest | 59 PASS, 1 skip opt-in browser (đã chạy riêng) |
| Dashboard Playwright | 53/53 PASS |
| Sa bàn 2D | 81 kịch bản PASS; 1 hazard fail-open dự kiến tái hiện, không coi là né an toàn |
| RTL FPGA | 4/4 PASS; watchdog 13500000 clock (500 ms), CRC lỗi không refresh, kill <=1 clock |
| Motion build | PASS `simplev1-eaff7db31aa8`, 1173664 bytes |
| Brain build | PASS `simplev1-ce867c8e8f1c` |
| Kiểm tra repository / diff | PASS |

Sa bàn đo từ receive cuối đến zero command/driver: 251 ms trong fixture.
Motion app SHA-256: `11c32686acaeb1c72bcbb9b108cd492f70e75b04e9ad97a8dc36cd37dd3f123b`.
Đã đối chiếu SHA-256 với file app trên đĩa. Build trước commit source;
không nhận dạng source chỉ bằng chuỗi Git nhúng.
Kết quả local: `build/front-avoidance-cycles-review/summary.json`,
`build/dashboard-cycles-review`, `build/vehicle-cycles-review/summary.json`,
`build/fpga/build-report.json`. Không chạy tổng hợp Gowin vì RTL không đổi.
Trong đợt kiểm thử/build này không push, merge, OTA, flash, truy cập board
hoặc điều khiển xe thật. Xem [ghi nhận thực tế sau đó](#ghi-nhận-thử-thực-tế-motion-eaff7db31aa8).
