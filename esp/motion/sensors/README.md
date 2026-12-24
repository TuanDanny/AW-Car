# Cảm biến AW-Car V4

Mã đọc cảm biến Motion nằm ngay trong thư mục này: `ultrasonic.cpp` đọc ba
HC-SR04, `laser_diag.cpp` đọc VL53L0X và `sensor_telemetry.cpp` đọc MPU, đầu
vào dò mép và tổng hợp dữ liệu. `ultrasonic_schedule.hpp` quy định lịch đo;
logic quyết định né nằm trong [reflex](../main/reflex/README.md). Encoder được
đọc ở FPGA, không có driver encoder ESP trong thư mục này.

**Nhánh thử nghiệm:** các HC-SR04 phát luân phiên theo slot tối thiểu 33 ms,
cửa sổ ECHO 30 ms. Cùng một module được phát lại sau ít nhất 66 ms. Cần đo
chồng sóng và thời gian thực tế trên cụm cảm biến trước khi điều khiển xe.
Lịch thực tế còn phụ thuộc tick FreeRTOS và thời gian xử lý.
VL53L0X trong nhánh thử giảm thời gian nghỉ sau mỗi phép đo từ 100 ms xuống
10 ms, giữ nguyên cấu hình phép đo. Tốc độ và độ tin cậy cần đo trên xe.
Khi một hướng đã xoay theo mẫu hợp lệ chuyển sang không ECHO, các mẫu mới
ổn định trong ít nhất 100 ms cho phép một lượt xoay dò bổ sung. Mất nguồn hay
đứt dây có thể tạo cùng trạng thái, theo chính sách thử nghiệm fail-open.
Sau lượt dò này, không ECHO kéo dài không tự cấp thêm lượt dò cùng hướng.

Xe hiện dùng **3 siêu âm HC-SR04, 1 laser VL53L0X, 1 MPU 6 trục và 1 encoder bánh xe**.
Motion đọc năm cảm biến đầu. Tang Nano 9K đọc encoder và gửi số đếm về Motion qua SPI.

Hướng lắp ba siêu âm đã chốt theo trục dọc xe, chiều trái dương: **U19 0°**,
**U20 +45°**, **U21 −45°**. Đây là hướng trục cảm biến. Vị trí lắp và vùng
quét thực tế của thân xe cần được kiểm tra khi hiệu chuẩn.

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
· [Driver Motion](ultrasonic.cpp)

**VL53L0X.** Laser ToF **940 nm**, góc nhìn **25°**, địa chỉ I²C 7 bit **0x29**.
IC có tầm danh định tới **2 m** với điều kiện đo phù hợp. Xe từng hiển thị
**1.000 mm** khi thử. Giắc U12 có thứ tự **1 GND, 2 VIN/VCC 3,3 V từ buck
ngoại vi, 3 SCL, 4 SDA**. Firmware dùng I²C0 **100 kHz**, đo từng lần rồi đợi
thêm **10 ms** sau mỗi mẫu. Cần xác nhận hướng lắp nhìn về sau và tính nhịp
đọc khi thử chức năng chặn lùi.
[Datasheet ST](https://www.st.com/resource/en/datasheet/vl53l0x.pdf)
· [Driver Motion](laser_diag.cpp)

**MPU 6 trục.** Ba trục gia tốc và ba trục con quay. Firmware đặt thang
**±2 g** và **±250°/s**, đọc khoảng **100 ms/lần** qua I²C1 **100 kHz**.
Board trả lời ở địa chỉ **0x68** và có mã nhận dạng **0x74**, tương ứng
MPU6515 theo bảng mã của driver Linux. Dữ liệu hiện dùng cho dashboard
và chẩn đoán.
[Bảng mã nhận dạng MPU của Linux](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/1334d2a3b3235d062e5e1f51aebe7a64ed57cf72/drivers/iio/imu/inv_mpu6050/inv_mpu_iio.h)
· [Driver Motion](sensor_telemetry.cpp)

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
  **33 ms** nên U19 được đọc lại khoảng **66 ms**.
- Khi U19 đo hợp lệ bằng hoặc dưới ngưỡng, Motion cắt lệnh rồi vào pha tìm
  lối. Mỗi lần chọn hướng đợi ACK PWM 0, chờ ít nhất 250 ms, xác nhận gyro
  báo yên và lấy mẫu bắt đầu sau khi xe dừng. Nhả nút, STOP hoặc thiếu lệnh
  giữ trong 250 ms hủy lượt né. Mất ACK SPI trong 50 ms cũng dừng lượt.
- Ngày 10/12/2026 OTA Motion `simplev1-4587fb76984f`, xác nhận `valid`.
  Khi VM ngắt, siêu âm trái không ECHO vẫn cho quay trái và FPGA xác nhận PWM;
  khi trái báo 212 mm ở ngưỡng 500 mm, Motion chặn và ACK về 0. SPI I/O,
  khung và ACK đều 0 trong lượt theo dõi. Các kết quả này chưa chứng minh
  khoảng dừng hoặc hiệu quả tránh vật trên xe chạy có tải.

## Giới hạn cần đo trên xe

- Ba đầu siêu âm phát luân phiên để hạn chế nhận nhầm tiếng vọng. Khi tiến, U19
  có lượt tối thiểu khoảng 66 ms. Mô phỏng quét 68 mốc cho thấy mất tối đa 70 ms để
  cắt duty khi có mẫu hợp lệ ở 50 cm. Đây là thời gian mô phỏng trước lúc cắt
  lệnh, chưa gồm quãng trôi của bánh và độ trễ ngoài mô hình; không ECHO không
  còn được dùng làm điều kiện dừng theo chính sách hiện tại.
- Vật nhỏ, bề mặt nghiêng hoặc vùng nằm giữa hai hướng đo có thể trả ECHO yếu
  hoặc không trả ECHO. Cần kiểm thực tế vùng trước hai góc thân xe ở mốc 50 cm.
  Từ bản sửa này, không ECHO mới cho phép xe chạy theo lựa chọn người dùng.
- ACK duty 0 xác nhận FPGA đã nhận lệnh. Cần đo thời gian xe đứng hẳn và
  khoảng hở thực tế trong khi xoay từng xung thử 200 ms có đề-pa hoặc tự lùi từng xung
  thử 120–250 ms có đề-pa. Quãng dịch chuyển và quãng trôi cần đo lại.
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
- Giữ **Tiến** và bật **Né tránh** để dùng luồng tìm lối bên dưới. Lệnh lùi
  do người lái yêu cầu dùng ngưỡng chung và chính sách bỏ qua mẫu lỗi. Lùi
  tự động để thoát vật cản cho phép VL không có mẫu dùng được; nếu có mẫu hợp
  lệ thì cần mẫu mới trên ngưỡng cộng 100 mm. Trong bước lùi, mẫu hợp lệ bằng
  hoặc dưới biên này cắt/chốt dừng; mất mẫu không tự cắt bước.
- Khi bật Né tránh: xoay tại chỗ chỉ kiểm **bên cùng hướng**, không dùng trước/sau;
  tiến cong kiểm trước và bên rẽ; lùi cong kiểm sau và bên đuôi quét tới
  (đầu trái → đuôi phải, đầu phải → đuôi trái). Quay quanh một bánh theo tay
  dùng trước và bên rẽ. Mẫu hợp lệ ở ngưỡng hoặc thấp hơn sẽ chặn; lệnh giữ
  hợp lệ có thể tiếp tục khi hướng không còn bị chặn. Mẫu không dùng được bị bỏ qua.
  Nhả nút trong lúc chờ hủy lệnh. Lùi dùng thanh ga và đề-pa như lái tay.
  Đổi ngưỡng sẽ dừng và hủy lệnh trước đó.

## Bản build thử — xoay từng bước để tìm lối

Motion ưu tiên bên có số đo mới xa nhất trên ngưỡng, rồi xét bên không có
mẫu dùng được. Khi chọn và duy trì bước xoay, chỉ U20 (trái) hoặc U21 (phải)
cùng hướng có mẫu hợp lệ <= ngưỡng chung 300–700 mm mới chặn/cắt xoay.
Bên đối diện, U19 (kể cả <=200 mm) và VL không veto. Mẫu cùng hướng không
dùng được cho phép thử xoay, không phải số đo khoảng cách;
tiếp tục tiến sau dừng dùng mẫu mới >= ngưỡng +50 mm hoặc trước không có mẫu
dùng được. Nếu vẫn bí, xét lùi một bước khi VL không có mẫu dùng được hoặc
có mẫu mới hợp lệ > ngưỡng +100 mm. Xe dừng, đo lại và có thể xét lại hai bên.
Đây là fail-open thử nghiệm, không chứng minh có đủ khoảng hở thực tế.
Nếu chưa có hướng phù hợp mà người lái vẫn giữ Tiến, Motion tiếp tục đo
trong ngân sách mỗi đợt 3 giây. Hết ngân sách vẫn đứng đo tiếp khi lease còn
hợp lệ, hướng chưa thử vừa mở có thể tiếp tục; giữ lịch sử để tránh lặp.

Xem cấu hình từng bước, điều kiện dừng và cách đo trong
[README phản xạ](../main/reflex/README.md).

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
Không có mẫu không chứng minh không có vật cản.

Mô phỏng luồng phản xạ kiểm lựa chọn bên rộng hơn, thử phía không ECHO,
điều kiện lùi với VL, một bên mở khi đang giữ Tiến, nhả nút, mất gyro và
mất ACK. Kiểm thêm 197 mốc nhả trong một xung xoay thử 200 ms. Các số liệu mô phỏng và
trace từng pha nằm trong `build/front-avoidance/summary.json` sau khi chạy
`python utils/front_avoidance_sim.py`.

#### Đối chiếu trước khi bỏ xoay liên tục ở ga 80%

- Khi rời pha Tiến, HC-SR04 phát luân phiên cả ba đầu, mỗi lượt dự kiến
  65 ms. Mỗi hướng có lần phát mới sau khoảng **195 ms**, cộng thời gian
  lấy ECHO và lập lịch. Mất ECHO có thể cần thêm khoảng **30 ms** để xác
  định. Vòng điều khiển có nhịp chờ 5 ms và SPI trả ACK của gói trước.
  Nhịp hiển thị 500 ms trên Web không tham gia đường quyết định này.
- Ở bản trước, VL53L0X nghỉ **200 ms** sau mỗi phép đo. Với thời gian đo điển hình
  **33 ms** theo ST, ước tính khoảng **233 ms** mỗi mẫu nếu điều kiện đo
  tương ứng. Bản thử tại thời điểm đó giảm thời gian nghỉ còn **100 ms**. Giới hạn tuổi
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
| Lối chỉ xuất hiện giữa hai lần đo hoặc nằm ở góc khuất | Khi thử xe thật, người thử phải xác nhận đủ khoảng hở cho cả thân xe quét qua. Firmware fail-open không chứng minh lối trống ở vùng chưa nhìn thấy. |
| Mất ECHO, ECHO kẹt, laser lỗi hoặc đọc nhầm sang đầu siêu âm khác | Chính sách hiện tại bỏ qua mẫu lỗi và quá hạn; phải kiểm thực tế vì không thể chứng minh đường trống từ các mẫu này. |
| Mẫu xa đến đúng lúc dừng quay | Không cắt bước chỉ vì phía trước mở; sau zero ACK và settle, mẫu hợp lệ dùng để cho tiến phải **bắt đầu đo sau mốc survey**. Mẫu không dùng được vẫn bị bỏ qua sau lượt đo có giới hạn. Timestamp công bố sau lúc dừng chưa chứng minh phép đo bắt đầu sau lúc dừng. Hai mẫu gyro yên chưa chứng minh thân xe dừng hẳn trên sàn. |
| Thấy lối rồi lối bị che, số đo dao động quanh ngưỡng hoặc hai bên bằng nhau | Giữ dừng nếu lượt đo lại không xác nhận được hướng đi. |
| Driver đã tắt nhưng xe còn xoay, lệch tâm hoặc kẹt một bên bánh | Đo dư góc và độ xê dịch thực tế sau khi cắt PWM. ACK duty 0 chỉ là xác nhận điện tử. |
| STOP, nhả nút, mất Wi‑Fi/SPI, reset, sụt nguồn hoặc đổi ngưỡng giữa lượt | Hủy lượt trong giới hạn đã thử. Gói cũ hoặc kết nối lại không tự kích hoạt quay. Hết thời gian mà chưa có lối thì giữ dừng. |

Trước khi duyệt quay trên mặt sàn, cần đo góc mỗi bước, góc trôi,
độ xê dịch và kiểm vùng khuất ở các mức pin và mặt sàn. Bắt đầu với thanh ga
thấp nhất, thử với xe được giữ an toàn. Tốc độ xoay phụ thuộc thanh ga; ở mức
cao, xung thử 200 ms có đề-pa có thể khiến xe xoay nhanh hơn và trôi xa hơn.
Mọi số đo/trạng thái U19 trong lúc xoay không tự kết thúc bước, kể cả <=200 mm.
Cần đo góc thật, không suy từ ACK hoặc timer. Trong thời gian tìm lối, xe có thể chỉ quét
được một phần xung quanh.

Thông số đối chiếu từ [HC-SR04 ElecFreaks](https://cdn.sparkfun.com/datasheets/Sensors/Proximity/HCSR04.pdf)
và [VL53L0X ST](https://www.st.com/resource/en/datasheet/vl53l0x.pdf).

Dashboard `http://192.168.4.1/` hiển thị số đo. Lệnh `awcarctl.py info motion`
có `us_mm` theo thứ tự trước/trái/phải, `avoid` cho pha và động tác,
`pwm_ack` cho duty FPGA xác nhận. Xem thêm
[mô phỏng Python](../../../utils/README.md) và [chi tiết Motion](../main/README.md).
