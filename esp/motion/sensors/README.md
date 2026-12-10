# Cảm biến AW-Car V4

Xe hiện dùng **3 siêu âm HC-SR04, 1 laser VL53L0X, 1 MPU 6 trục và 1 encoder bánh xe**.
Motion đọc năm cảm biến đầu. Tang Nano 9K đọc encoder và gửi số đếm về Motion qua SPI.

> **Chính sách thử nghiệm:** khi bật Né tránh, Motion bỏ qua mọi mẫu khoảng cách
> không dùng được, kể cả khi cảm biến mất nguồn hoặc dây tuột. Xe có thể đi vào
> vật không được phát hiện; không dùng trạng thái này làm bằng chứng đường trống.

| Cảm biến | Mục đích trên xe | Chân trên PCB V4 |
| --- | --- | --- |
| HC-SR04 trước · U19 | Phát hiện vật cản trên đường tiến. Chặn Tiến ở ngưỡng đã chọn, mặc định **50 cm** khi bật Né tránh. | Motion `TRIG GPIO1` và `ECHO GPIO15` qua chia áp |
| HC-SR04 trái · U20 | Xét hướng trái khi mẫu hợp lệ vượt ngưỡng đã chọn. | Motion `TRIG GPIO2` và `ECHO GPIO16` qua chia áp |
| HC-SR04 phải · U21 | Xét hướng phải khi mẫu hợp lệ vượt ngưỡng đã chọn. | Motion `TRIG GPIO21` và `ECHO GPIO4` qua chia áp |
| VL53L0X · U12 | Chặn lùi trong Manual theo ngưỡng chung. Cần xác nhận hướng lắp nhìn về sau. | Motion `SDA GPIO11`, `SCL GPIO12`, `3V3_PERIPH` |
| MPU 6 trục | Đọc gia tốc và tốc độ xoay thân xe. Có thể dùng để ước tính góc xoay khi né sau khi hiệu chuẩn. | Motion `SDA GPIO6`, `SCL GPIO7`, `3V3_PERIPH` |
| Encoder một kênh OUT | Đếm xung một bên bánh để ước tính tốc độ và quãng đường sau khi hiệu chuẩn. | Tang `P49` trái, `P48` phải, qua chuyển mức 3,3 V |

## Thông số và cách đấu

**HC-SR04.** Dải danh định **2–400 cm**, góc đo công bố **15°**, sóng siêu âm
**40 kHz**, nguồn **5 V**, dòng danh định **15 mA/module**. Cả ba giắc có thứ
tự chân **1 5V_AUX, 2 TRIG, 3 ECHO, 4 GND**. TRIG nhận xung 3,3 V từ Motion.
Mỗi ECHO đi qua một bộ chia gồm **10 kΩ nối tiếp và 15 kΩ xuống GND**. Ba cặp
lần lượt là R5/R6, R7/R8 và R9/R10. Với ECHO cao 5,1 V, điện áp sau chia là
khoảng 3,06 V. Code phát xung TRIG 12 µs và chờ ECHO khoảng 30 ms tối đa mỗi
lượt. Xung ECHO ở mốc 50 cm dài khoảng 2,9 ms.
[Datasheet ElecFreaks](https://cdn.sparkfun.com/datasheets/Sensors/Proximity/HCSR04.pdf)
· [Driver Motion](../main/ultrasonic.cpp)

**VL53L0X.** Laser ToF **940 nm**, góc nhìn **25°**, địa chỉ I²C 7 bit **0x29**.
IC có tầm danh định tới **2 m** với điều kiện đo phù hợp. Xe từng hiển thị
**1.000 mm** khi thử. Giắc U12 có thứ tự **1 GND, 2 VIN/VCC 3,3 V từ buck
ngoại vi, 3 SCL, 4 SDA**. Firmware dùng I²C0 **100 kHz**, đo từng lần rồi đợi
thêm **100 ms** sau mỗi mẫu. Cần xác nhận hướng lắp nhìn về sau và tính nhịp
đọc khi thử chức năng chặn lùi.
[Datasheet ST](https://www.st.com/resource/en/datasheet/vl53l0x.pdf)
· [Driver Motion](../main/laser_diag.cpp)

**MPU 6 trục.** Ba trục gia tốc và ba trục con quay. Firmware đặt thang
**±2 g** và **±250°/s**, đọc khoảng **100 ms/lần** qua I²C1 **100 kHz**.
Board trả lời ở địa chỉ **0x68** và có mã nhận dạng **0x74**, tương ứng
MPU6515 theo bảng mã của driver Linux. Dữ liệu hiện dùng cho dashboard
và chẩn đoán.
[Bảng mã nhận dạng MPU của Linux](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/1334d2a3b3235d062e5e1f51aebe7a64ed57cf72/drivers/iio/imu/inv_mpu6050/inv_mpu_iio.h)
· [Driver Motion](../main/sensor_telemetry.cpp)

**Encoder.** Giắc U10/U17 trên PCB có thứ tự **1 GND, 2 5V_AUX, 3 OUT**.
Tang dùng clock **27 MHz** để đếm cạnh lên và theo dõi chu kỳ giữa các cạnh.
Một dây OUT cho độ lớn chuyển động. Cần xác nhận bên đã lắp, số xung mỗi vòng
bánh và chu vi lăn trước khi quy đổi ra tốc độ hoặc quãng đường.
[Chân Tang V4](../../../fpga/targets/tang_nano9k/simplev1_nano9k.cst)
· [Giao thức SPI](../../../docs/protocol.md#spi-32-byte-full-duplex-mode-0-1-mhz-msb-first)

Các cảm biến dùng GND chung. TCRT5000 dò mép trái từng được thử riêng.
Tình trạng lắp TCRT5000 trên xe hiện tại chưa được xác nhận.

## Trạng thái dữ liệu

Motion đọc siêu âm trên core 0 rồi đánh thức vòng điều khiển trên core 1 khi
có mẫu mới. Dashboard đọc STATUS khoảng 100 ms/lần. Lệnh dừng xử lý ngay
trên Motion theo mẫu cảm biến.

| Trạng thái | Nghĩa | Cách dùng |
| --- | --- | --- |
| Siêu âm · đang khởi tạo | Kênh chưa có mẫu | Bỏ qua kênh khi điều khiển |
| Siêu âm · hợp lệ | ECHO có hai cạnh và số đo trong dải 20–4.000 mm | Dùng cho tự né nếu mẫu còn mới |
| Siêu âm · không ECHO | Không có xung hoàn chỉnh trong 30 ms hoặc xung cho kết quả trên 4 m | Bỏ qua kênh; không phân biệt được dây tuột hoặc mất nguồn |
| Siêu âm · ECHO cao | Dây ECHO đã cao trước lúc phát TRIG | Loại mẫu, kiểm tra cảm biến và đường ECHO nếu lặp lại |
| Siêu âm · ngoài dải/lỗi bộ đọc | Xung ngoài dải hoặc bộ đo chưa sẵn sàng | Loại mẫu |
| Siêu âm · quá hạn | Tuổi mẫu vượt 250 ms trong tự né, vượt 750 ms trên dashboard và log quản trị | Hiển thị có thể vẫn còn số khi mẫu đã quá cũ cho điều khiển. Motion bỏ mẫu theo ngưỡng 250 ms |
| VL53L0X · hợp lệ, lỗi hoặc quá hạn | RangeStatus 0 là hợp lệ; tuổi mẫu tối đa 250 ms cho điều khiển và 800 ms cho chẩn đoán | Dùng chặn lùi khi hợp lệ; lỗi hoặc quá hạn bị bỏ qua |
| MPU · hợp lệ, lỗi hoặc quá hạn | Mẫu gia tốc và gyro cập nhật khoảng 100 ms/lần, hết hạn sau 500 ms. Firmware thử dò lại sau khoảng 1 s nếu lỗi đọc | Hiển thị chuyển động; gyro còn dùng khi tìm lối từng bước |
| TCRT5000 · mức 0/1 | GPIO chỉ đọc mức logic. Chân kéo xuống cũng có thể hiện 0 khi tháo cảm biến | Cần xác nhận có lắp và cực tính trước khi dùng phát hiện mép |
| Encoder · có cạnh lên | Tang trả số đếm và khoảng thời gian giữa xung. Khi đứng yên, số đếm giữ nguyên | Cần số xung/vòng và chu vi bánh để tính tốc độ |

## Tự né và tình trạng kiểm chứng

Các quy tắc dưới đây mô tả bản thử trên nhánh cảm biến.

- Bật **Bật né tránh** trong Manual và giữ **Tiến** hoặc **W**. Khi tiến, Motion đo
  theo vòng **U19 → U20 → U19 → U21**. Mỗi lượt phát cách nhau ít nhất khoảng
  **65 ms** nên U19 được đọc lại khoảng **130 ms**.
- Khi U19 có số đo hợp lệ bằng hoặc dưới ngưỡng đã chọn, Motion cắt lệnh motor. Sau khi có ACK duty 0
  và đã chờ đủ 250 ms tính từ lệnh dừng, Motion xét mẫu mới của hai bên. Nếu
  cả hai bên đủ khoảng cách, chọn bên rộng hơn. Khi U19 đo ≤ 20 cm, xe giữ
  dừng để chừa khoảng hở cho đầu xe. Sau khi dừng, mẫu hợp lệ U19 phải đạt
  ngưỡng đã chọn cộng 5 cm mới tiến lại; mẫu không dùng được bị bỏ qua.
- Mỗi đoạn quay quanh một bên tối đa 180 ms, tối đa ba đoạn liên tiếp cho đến
  khi phía trước thoáng. Nhả nút, STOP hoặc quá 250 ms kể từ lần gia hạn cuối
  hủy lượt né. Khi đang tiến hoặc né, mất ACK SPI trong 50 ms làm Motion cắt
  lệnh và yêu cầu nhấn lại. Pha tiến và rẽ dùng thanh ga đã quy đổi và đề-pa;
  thời hạn 250 ms tăng khả năng chịu trễ nhưng cũng kéo dài thời gian dừng khi
  gói nhả bị mất, cần kiểm tra thực tế.
- Ngày 10/12/2026 OTA Motion `simplev1-4587fb76984f`, xác nhận `valid`.
  Khi VM ngắt, siêu âm trái không ECHO vẫn cho quay trái và FPGA xác nhận PWM;
  khi trái báo 212 mm ở ngưỡng 500 mm, Motion chặn và ACK về 0. SPI I/O,
  khung và ACK đều 0 trong lượt theo dõi. Các kết quả này chưa chứng minh
  khoảng dừng hoặc hiệu quả tránh vật trên xe chạy có tải.

## Giới hạn cần đo trên xe

- Ba đầu siêu âm phát luân phiên để tránh nhận nhầm tiếng vọng. Khi tiến, U19
  có lượt khoảng 130 ms. Mô phỏng quét 132 mốc cho thấy mất tối đa 134 ms để
  cắt duty khi có mẫu hợp lệ ở 50 cm. Đây là thời gian mô phỏng trước lúc cắt
  lệnh, chưa gồm quãng trôi của bánh và độ trễ ngoài mô hình; không ECHO không
  còn được dùng làm điều kiện dừng theo chính sách hiện tại.
- Vật nhỏ, bề mặt nghiêng hoặc vùng nằm giữa hai hướng đo có thể trả ECHO yếu
  hoặc không trả ECHO. Cần kiểm thực tế vùng trước hai góc thân xe ở mốc 50 cm.
  Từ bản sửa này, không ECHO mới cho phép xe chạy theo lựa chọn người dùng.
- ACK duty 0 xác nhận FPGA đã nhận lệnh. Cần đo thời gian xe đứng hẳn và
  khoảng hở khi xoay trước khi chốt chờ 250 ms và xung né 180 ms.
- Cần đo nhịp lấy mẫu VL53L0X và quãng dừng lùi với hướng lắp thật.

## Ngưỡng chung và chặn lùi

- Một ngưỡng dùng chung cho trước, sau, trái, phải. Chọn **30, 40, 50, 60 hoặc
  70 cm** trong **Cài đặt (SETTING)**, từ màn hình chính hoặc điều khiển ngang.
  Cả hai giao diện đọc và ghi cùng một cài đặt trên Motion. Motion giữ cài đặt
  qua lần đổi màn hình hoặc nối lại và trở về **50 cm** khi khởi động lại.
- Motion xét U19 phía trước, U20 bên trái, U21 bên phải và VL53L0X phía sau.
  Số đo hợp lệ bằng hoặc dưới ngưỡng bị chặn. Theo lựa chọn người dùng,
  mọi mẫu lỗi, không có hoặc quá hạn ở cả bốn hướng được bỏ qua khi điều khiển.
  Điều này bao gồm dây tuột và cảm biến mất nguồn; không chứng minh đường trống.
  Web vẫn hiển thị trạng thái lỗi, không bịa số đo.
- Khi đang giữ **Tiến** và bật **Né tránh**, gặp vật cản phía trước thì dừng.
  Nếu cần rẽ, chọn bên thoáng xa hơn trong các bên vượt ngưỡng. Nếu hai bên
  đều thoáng và số đo bằng nhau, đứng yên đợi lượt đo mới. Lùi do người lái
  yêu cầu và chịu ngưỡng chung qua VL53L0X khi bật Né tránh. Khi tắt, cả bốn hướng
  dùng điều khiển tay bình thường.
- Khi bật Né tránh: xoay tại chỗ kiểm **cả hai bên**, không dùng trước/sau;
  tiến cong kiểm trước và bên rẽ; lùi cong kiểm sau và bên đuôi quét tới
  (đầu trái → đuôi phải, đầu phải → đuôi trái). Quay quanh một bánh theo tay
  dùng trước và bên rẽ. Mẫu hợp lệ ở ngưỡng hoặc thấp hơn sẽ chặn và yêu cầu
  nhả nút; khi không có mẫu dùng được, hướng đó được bỏ qua.
  Nhả nút trong lúc chờ hủy lệnh. Lùi dùng thanh ga và đề-pa như lái tay.
  Đổi ngưỡng sẽ dừng và hủy lệnh trước đó.

## Bản build thử — xoay từng bước để tìm lối

1. Giữ **Tiến/W** khi **Né tránh** đang bật. Sau ba lần né quanh một bên bánh
   mà phía trước vẫn bị chặn, nếu hai bên không có mẫu hợp lệ ở ngưỡng hoặc
   thấp hơn và có dữ liệu gyro cần thiết, Motion có thể bắt đầu lượt tìm lối.
   Một trong hai bên có mẫu hợp lệ ở ngưỡng trở xuống thì xe dừng; mẫu không
   dùng được được bỏ qua. Không dùng VL phía sau để chặn xung xoay.
   Cần kiểm vùng cả thân xe quét qua và hướng lắp cảm biến trước khi chạy với VM.
2. Quay tại chỗ sang phải với duty theo **thanh ga người lái chọn**, không
   cộng đề-pa cho bước tìm lối. Motion yêu cầu cắt sau **75 ms**, chừa
   một nhịp điều khiển danh định 5 ms. Có thể cắt sớm hơn khi mặt trước
   thoáng hoặc khi mất ACK hay mẫu hợp lệ bên giảm dưới ngưỡng. Góc mỗi bước
   phải đo trên xe.
3. Đợi ACK duty 0, ít nhất **250 ms** kể từ ACK 0 và hai mẫu MPU sau
   ACK cùng báo tốc độ góc nhỏ trên ba trục. Sau đó chỉ xét phép đo bắt
   đầu ở hướng mới. Nếu phía trước đạt ngưỡng đã chọn cộng **5 cm**, cho tiến.
   Nếu cần rẽ, xét bên thoáng xa hơn. Hai bên thoáng bằng nhau thì giữ
   dừng chờ số đo tiếp. Không tự lùi.
4. Nếu vẫn bí, có thể xoay thêm một bước trong ngân sách **2 giây cho
   toàn lượt tìm lối**, kể cả thời gian đứng đo. Hết hạn thì giữ dừng
   cho tới lần nhấn mới. Nhả nút, STOP, tắt né hoặc mất liên kết hủy lượt.

Điều khiển dùng tuổi mẫu HC-SR04 và VL53L0X tối đa 250 ms. Tuổi mẫu MPU
khi tìm lối tối đa 150 ms. Web gửi số đo mỗi **500 ms**. Motion nhận thông báo
mẫu ngoài nhịp Web và vẫn có vòng điều khiển 5 ms.

### Kiểm chứng

Ba siêu âm có **2³ = 8 tổ hợp** có/không có dữ liệu. Native test kiểm
**10.240 trường hợp**: tám động tác × bốn trạng thái của mỗi trong bốn cảm biến
(thiếu, dưới, bằng, trên ngưỡng) × năm ngưỡng. Tức X = 4⁴ × 5 = 1.280
ca/động tác, và 8X = 10.240. Kiểm thêm
**5.120 chuyển trạng thái** sang vật gần và 32 mô phỏng mất dữ liệu khi đang
di chuyển. Mô phỏng dùng 0 cho mẫu thiếu; không phân biệt loại lỗi phần cứng.
Không có mẫu không chứng minh không có vật cản. Các phép đo sau đây là kết quả
lịch sử của chính sách trước, không áp dụng cho việc bỏ qua mất dữ liệu.

Mô phỏng chạy đúng C++ của Motion. Đạt **16 kịch bản tìm lối** và quét
**72 thời điểm nhả nút** trong lúc đang có PWM. Mất mẫu bên, mẫu bắt đầu đo
trước thời điểm dừng, mẫu bị đứng, gyro mất hoặc còn báo xoay đều không
cho chạy tiếp. Ở ca bí đường, mô hình chạy ba bước rồi khóa khi hết
2 giây dù người lái vẫn giữ nút. Đạt thêm **94 kịch bản** kiểm cả năm ngưỡng
ở bốn hướng, lùi cong, mẫu lỗi, mất mẫu, mất ACK và đổi ngưỡng. Quét 133 pha
cho từng ca vật cản sau và lỗi laser. Cắt lệnh trong **33–165 ms** theo mô hình
đo 33 ms và nghỉ 100 ms. Thời gian này chưa gồm quãng trôi thực tế.

Khi xoay có bảo vệ, lịch chỉ phát hai cảm biến bên luân phiên; siêu âm trước
không cập nhật trong lượt xoay. Trong mô hình, quét 198 pha cho mỗi bên cho thấy
phát hiện vật tại ngưỡng và cắt lệnh trong 3–134 ms, mất ECHO trong 30–161 ms.
Đó là thời gian mô phỏng đến lệnh 0, không phải thời gian dừng xe thực tế.

#### Đối chiếu trước khi bỏ xoay liên tục ở ga 80%

- Khi rời pha Tiến, HC-SR04 phát luân phiên cả ba đầu, mỗi lượt dự kiến
  65 ms. Mỗi hướng có lần phát mới sau khoảng **195 ms**, cộng thời gian
  lấy ECHO và lập lịch. Mất ECHO có thể cần thêm khoảng **30 ms** để xác
  định. Vòng điều khiển có nhịp chờ 5 ms và SPI trả ACK của gói trước.
  Nhịp hiển thị 500 ms trên Web không tham gia đường quyết định này.
- Ở bản trước, VL53L0X nghỉ **200 ms** sau mỗi phép đo. Với thời gian đo điển hình
  **33 ms** theo ST, ước tính khoảng **233 ms** mỗi mẫu nếu điều kiện đo
  tương ứng. Bản thử hiện giảm thời gian nghỉ còn **100 ms**. Giới hạn tuổi
  mẫu 800 ms chỉ dành cho chẩn đoán laser.
- Quét Python **10.000 pha lấy mẫu mỗi kịch bản**. Giả sử tốc độ quay đều
  **180°/s** và một đầu dò chỉ thấy lối trong cửa sổ góc **15°**, lối xuất
  hiện trong **83 ms** giữa hai lượt đo cách nhau 195 ms. Có **5.726/10.000**
  pha bỏ lỡ lối với riêng đầu dò đó, dù mọi mẫu trong cửa sổ đều hợp lệ.
  Xe đã đổi góc khoảng **35°** giữa hai lần phát. Các góc này là giả định
  của mô hình, chưa đo trên AW-Car.
- Mô phỏng hồi quy luồng né thông thường đạt **13 kịch bản** và quét
  **132 mốc cho mỗi loại lỗi**. Khi tiến, mô hình cắt lệnh trong tối đa
  **134 ms** với vật ở mốc 50 cm, **161 ms** khi mất ECHO. Các số này chưa
  gồm quãng trôi và chưa kiểm chứng chức năng quay tìm lối.

| Tình huống cần thử | Điều kiện đạt |
| --- | --- |
| Lối chỉ xuất hiện giữa hai lần đo hoặc nằm ở góc khuất | Giữ dừng nếu chưa xác nhận đủ khoảng hở cho cả thân xe quét qua. Không suy ra lối trống từ các vùng cảm biến chưa nhìn thấy. |
| Mất ECHO, ECHO kẹt, laser lỗi hoặc đọc nhầm sang đầu siêu âm khác | Chính sách hiện tại bỏ qua mẫu lỗi và quá hạn; phải kiểm thực tế vì không thể chứng minh đường trống từ các mẫu này. |
| Mẫu xa đến đúng lúc dừng quay | Cắt lệnh quay ngay khi có dấu hiệu thấy lối. Chỉ quyết định đi từ mẫu **bắt đầu đo sau khi xe đã đứng hẳn**, ở hướng mới. Timestamp công bố mẫu sau lúc dừng chưa chứng minh phép đo bắt đầu sau lúc dừng. |
| Thấy lối rồi lối bị che, số đo dao động quanh ngưỡng hoặc hai bên bằng nhau | Giữ dừng nếu lượt đo lại không xác nhận được hướng đi. |
| Driver đã tắt nhưng xe còn xoay, lệch tâm hoặc kẹt một bên bánh | Đo dư góc và độ xê dịch thực tế sau khi cắt PWM. ACK duty 0 chỉ là xác nhận điện tử. |
| STOP, nhả nút, mất Wi‑Fi/SPI, reset, sụt nguồn hoặc đổi ngưỡng giữa lượt | Hủy lượt trong giới hạn đã thử. Gói cũ hoặc kết nối lại không tự kích hoạt quay. Hết thời gian mà chưa có lối thì giữ dừng. |

Trước khi duyệt quay trên mặt sàn, cần đo góc mỗi bước, góc trôi,
độ xê dịch và kiểm vùng khuất ở các mức pin và mặt sàn. Bắt đầu với thanh ga
thấp nhất, thử với xe được giữ an toàn. Tốc độ xoay phụ thuộc thanh ga; ở mức
cao, xung 75 ms có thể khiến xe xoay nhanh hơn và trôi xa hơn. Với ngân sách 2 giây, xe có thể chỉ quét
được một phần xung quanh.

Thông số đối chiếu từ [HC-SR04 ElecFreaks](https://cdn.sparkfun.com/datasheets/Sensors/Proximity/HCSR04.pdf)
và [VL53L0X ST](https://www.st.com/resource/en/datasheet/vl53l0x.pdf).

Dashboard `http://192.168.4.1/` hiển thị số đo. Lệnh `awcarctl.py info motion`
có `us_mm` theo thứ tự trước/trái/phải, `avoid` cho pha và động tác,
`pwm_ack` cho duty FPGA xác nhận. Xem thêm
[mô phỏng Python](../../../utils/README.md) và [chi tiết Motion](../main/README.md).
