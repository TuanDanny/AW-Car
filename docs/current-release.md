> **Motion ghi nhận ngày 17/12/2026:** OTA `simplev1-8f10704e4401` đã được
> xác nhận `valid`, SHA-256 app lúc nạp
> `1bec6bef7e61c20954672e998103c77053b7329c4c74d811720ce9f21fb25604`.
> Build được tạo từ worktree có thay đổi chưa commit; mã nguồn firmware đã
> đối chiếu với build trước khi cập nhật README. README được sửa sau khi nạp,
> nên phép tính build ID từ cây hiện tại có thể khác dù mã thực thi không đổi.
> Người dùng đánh giá chuyển động hiện tại tốt. Bản dùng slot siêu âm 33 ms,
> nghỉ VL53L0X 10 ms và lùi tìm đường 120–250 ms theo khoảng cách gần nhất.
> Lượt ghi giữ Tiến ghi nhận các lần PWM về 0 khi gặp vật cản và SPI không lỗi.
> Người dùng cũng báo xe có va chạm khi chạy nhanh. Quãng dừng, chồng sóng
> và lỗi lệnh cũ khi nghẽn chưa được nghiệm thu. Chính sách bỏ qua mẫu lỗi,
> mất ECHO hoặc quá hạn vẫn được áp dụng. Xem các mốc bên dưới như lịch sử.
>

> **Mốc Motion trước, 14/12/2026:** OTA `simplev1-f7a29b1946fd`,
> trạng thái `valid`; app SHA-256 lúc nạp
> `0051c117bc311812f3452076a74d67ed269ea0ae02f3f683bb5d4ba23bb76751`.
> Mã và giao diện tương ứng đã được commit tới `1557032`; bản build được tạo
> trước commit và version ghi `dirty`, nên không coi chuỗi version là bằng chứng
> build từ checkout sạch. Hash file build trùng manifest và kết quả OTA.
> Người dùng đánh giá skill né hiện khá ổn. Lượt kiểm tra gần nhất giữ VM ngắt:
> ghi được một đoạn giữ lệnh khoảng 10 giây, 880 heartbeat, `lease_expired` 0;
> 26.309 giao dịch SPI, lỗi IO/frame/ACK đều 0. Đây là bộ đếm từ lần khởi động
> gần nhất, không chứng minh xe đã thử né với motor trên bản build này. VL phía
> sau có lúc không có mẫu hợp lệ; cần đối chiếu với bố trí cảm biến thực tế.
> Brain và Tang chưa đối chiếu lại firmware trong lượt này.
>
> **Mốc Motion trước trên nhánh cảm biến, 13/12/2026:** OTA
> `simplev1-eaff7db31aa8`, source `92b3881`, SHA-256 app
> `11c32686acaeb1c72bcbb9b108cd492f70e75b04e9ad97a8dc36cd37dd3f123b`.
> Người dùng đã giữ Tiến và báo không thấy nút tự nhả hoặc dashboard báo hết
> hạn trước khi nhả. Log vẫn ghi `lease_expired`; sự kiện gần nhất có khoảng
> cách hai lệnh 253,4 ms trong `search_settle`, bộ đếm sau đó từng lên 19 từ
> boot. Chưa xác định thời điểm nhả hay nguyên nhân, không quy tất cả vào một
> lượt giữ. SPI IO/frame/ACK bằng 0 tại lần kiểm tra, không phải nghiệm thu
> toàn bộ flow. Xem [ghi nhận thực tế và giới hạn](continuous-manual-review.md#ghi-nhận-thử-thực-tế-motion-eaff7db31aa8)
> và [hồi quy phần mềm](continuous-manual-review.md#review-trên-baseline-b793241-quyền-theo-chu-kỳ-đóngmở).
> Fail-open vẫn có nguy cơ va chạm; chưa có số đo motor/góc/độ trễ thực tế
> hay xác nhận đầy đủ các bước tự né trên firmware mới.
>
> Mốc Motion `simplev1-7a39ee5c71cb` (`7e11a83`) và quan sát tự dò/thoát góc chết
> thuộc [lượt thử trước](continuous-manual-review.md#ghi-nhận-thử-trên-xe-ngày-13122026).
> Brain và FPGA bên dưới vẫn là mốc lịch sử, chưa được đối chiếu lại tại lượt
> thử mới; manifest ba board ngày 19/11 giữ nguyên, không phải manifest OTA mới.
>
> Cập nhật phần cứng ngày 29/11/2026: [PCB ủi V4 đã được người dùng chế tạo và đang hàn linh kiện](pcb-etch-status.md). Bằng chứng firmware dưới đây là mốc lịch sử, không phải kết quả kiểm tra Flash mới.
>
> Pinout V4 đang tích hợp: SPI Motion GPIO42/41/40/39, FPGA encoder
> P49/P48 và DRV P51/P35/P31/P32. Bằng chứng trong tài liệu dưới đây
> thuộc mốc prototype trước đó và không xác nhận firmware V4 trong Flash.

# Mốc tích hợp AW-Car ngày 19/11/2026

## Firmware tại mốc lịch sử 19/11/2026

| Board | Firmware | Bằng chứng đối chiếu |
| --- | --- | --- |
| Brain ESP32-S3 | `simplev1-446be7f0109d` | OTA xác nhận build, hash ELF và trạng thái `valid` |
| Motion ESP32-S3 | `simplev1-7c10f8dbd4db` | OTA xác nhận build, hash ELF và trạng thái `valid` |
| Tang Nano9K | UserCode `0x0000A6C1` từ lần nạp trước | Cây RTL và constraints trùng `prototype-v2:fpga`. Motion nhận SPI ACK trên xe. |

Mã build của hai ESP khớp với cây source tích hợp. Hash app, hash ELF và
thông số cấu hình nằm trong [manifest](../data/current-release.json). Khi đối
chiếu Brain, sinh `lang_config.h` theo cấu hình tiếng Trung trong
`esp/brain/main/CMakeLists.txt`. Bitstream Tang lưu từ lần nạp trước còn
khớp hash. Build Gowin lần này tạo cùng payload cấu hình, đạt timing ở 27 MHz
và vượt mô phỏng RTL lẫn netlist. Bằng chứng trên xe gồm ACK SPI hiện tại và
lần xác minh nạp Tang đã lưu. Chưa có lượt đọc từng byte Flash Tang.
Xem [mốc prototype v2](https://github.com/TuanDanny/AW-Car/blob/prototype-v2/docs/current-release.md)
để phục hồi bản cũ.

## Kiểm thử phần mềm

Build ESP-IDF của hai ESP đạt. Kiểm thử host đạt 56 ca. Bộ trình duyệt
chạy riêng trên simulator đạt 34 ca, gồm giữ/nhả, STOP, quy đổi Thanh ga
và nhận ACK. FPGA đạt 4 testbench RTL, mô phỏng netlist và Gowin PnR/STA
với 0 vi phạm setup và hold tại 27 MHz. Chạy lại báo cáo Gowin bằng
`python utils/build_fpga.py --report build/fpga/release-check.json`.
Khi cần tái tạo mốc này, checkout commit chứa bản manifest ngày 19/11/2026
rồi làm theo [hướng dẫn build](build.md).

## Phạm vi tại mốc lịch sử

- Người dùng xác nhận xe chạy với đề-pa hàm mũ hệ số **1,40** và **150 ms**.
  Bản thử trên nhánh này đặt Thanh ga mặc định **1%**, gửi duty mục tiêu **64%**.
  Dải 1–100% tương ứng 64–100% duty mục tiêu, ga 0% gửi duty 0%; cần thử trên xe.
- Web và AI cùng dùng các động tác tiến/lùi, quay tại chỗ, rẽ cong và quay
  quanh một bên. AI dùng cùng thang Thanh ga với Web và mặc định 1% trong
  3 giây. PID đang tắt.
- Laser và MPU đã đọc được trên Motion. Laser có mẫu hợp lệ xen lỗi pha.
  Kênh mép trái đã đổi mức đúng trên Web, có sàn là 1 và hở mép là 0.
  Mốc khoảng 43 mm là kết quả thử với mặt sàn và biến trở hiện tại.
  Firmware hiển thị cảm biến, chức năng tự dừng theo cảm biến đang chờ thử riêng.
- OTA giữ chế độ Manual với PWM hai bên bằng 0 lúc khởi động. Số đo Web,
  FPGA ACK và thời gian xe thực sự dừng là ba phép đo riêng.
- Khi Motion đứng yên, bộ đếm lỗi SPI tăng 112 trong khoảng 8 giây ở một
  đoạn log. Liên kết vẫn có ACK. Cần đo đường SPI trên xe để đánh giá độ
  ổn định trước khi coi phần truyền động đã nghiệm thu đầy đủ.

## Chân cảm biến và phần cứng chờ bổ sung

| Kênh | Chân theo firmware | Trạng thái |
| --- | --- | --- |
| VL53L0X | Motion SDA11 / SCL12 | Đã đọc |
| MPU mã thiết bị `0x74` | Motion SDA6 / SCL7 | Đã đọc tại địa chỉ I²C `0x68` |
| TCRT5000 trái | Motion DO → GPIO8 | Đã thấy đổi mức 1↔0 |
| TCRT5000 phải | Motion DO → GPIO9 | Chờ lắp và đo cực tính |
| Encoder phải | OUT qua chuyển mức → Tang P28 | Đã gắn, đếm một OUT |
| Encoder trái | OUT qua chuyển mức → Tang P27 | Chờ lắp. Xác nhận pull-up của module và cấu hình chân trước khi chạy. |

Đợt KiCad tiếp theo bổ sung kênh encoder trái, TCRT5000 phải và rail
`3V3_PERIPH` từ buck riêng cho các module cần 3,3 V. Dùng GND chung,
giữ hai đầu ra 3,3 V của buck và ESP32 tách riêng. Cần xác nhận điện áp
từng module, rail kéo lên SDA/SCL và trạng thái khi Motion mất nguồn trước
khi chốt mạch. [Đặc tả I²C](https://www.nxp.com/docs/en/user-guide/UM10204.pdf)
· [Datasheet ESP32-S3](https://www.espressif.com/sites/default/files/documentation/esp32-s3_datasheet_en.pdf#page=65)

Lượt tích hợp này dùng source phần mềm đã kiểm chứng. Schematic và PCB
đang chỉnh tay chờ chốt đấu nối theo bảng trên trên
[nhánh KiCad](https://github.com/TuanDanny/AW-Car/pull/18).
