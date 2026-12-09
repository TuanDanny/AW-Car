# Cảm biến AW-Car V4

Xe hiện dùng **3 siêu âm HC-SR04, 1 laser VL53L0X, 1 MPU 6 trục và 1 encoder bánh xe**.
Motion đọc năm cảm biến đầu. Tang Nano 9K đọc encoder và gửi số đếm về Motion qua SPI.

| Cảm biến | Mục đích trên xe | Chân trên PCB V4 |
| --- | --- | --- |
| HC-SR04 trước · U19 | Phát hiện vật cản trên đường tiến. Bản tự né ra lệnh dừng ở khoảng cách ≤ **50 cm**. | Motion `TRIG GPIO1` và `ECHO GPIO15` qua chia áp |
| HC-SR04 trái · U20 | Xét hướng né trái khi có mẫu hợp lệ > **50 cm**. | Motion `TRIG GPIO2` và `ECHO GPIO16` qua chia áp |
| HC-SR04 phải · U21 | Xét hướng né phải khi có mẫu hợp lệ > **50 cm**. | Motion `TRIG GPIO21` và `ECHO GPIO4` qua chia áp |
| VL53L0X · U12 | Đo khoảng cách. Dự kiến hướng ra sau để chặn lùi ở ngưỡng **25 cm**. | Motion `SDA GPIO11`, `SCL GPIO12`, `3V3_PERIPH` |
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
thêm **200 ms** sau mỗi mẫu. Cần xác nhận hướng lắp nhìn về sau và tính nhịp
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

## Tự né và tình trạng kiểm chứng

- Giữ nút **Giữ để tự né phía trước** trên dashboard. Khi tiến, Motion đo
  theo vòng **U19 → U20 → U19 → U21**. Mỗi lượt phát cách nhau ít nhất khoảng
  **65 ms** nên U19 được đọc lại khoảng **130 ms**.
- Khi U19 đo ≤ 50 cm hoặc mất mẫu, Motion cắt lệnh motor. Sau khi có ACK duty 0
  và đã chờ đủ 250 ms tính từ lệnh dừng, Motion xét mẫu mới của hai bên. Nếu
  cả hai bên đủ khoảng cách, chọn bên rộng hơn. Khi U19 đo ≤ 20 cm, xe giữ
  dừng để chừa khoảng hở cho đầu xe.
- Mỗi đoạn quay quanh một bên tối đa 180 ms, tối đa ba đoạn liên tiếp cho đến
  khi phía trước thoáng. Nhả nút, STOP hoặc quá 150 ms kể từ lần gia hạn cuối
  hủy lượt né. Duty mục tiêu tối đa 45% trong bản thử, với cấu hình đề-pa hiện có.
- Motion đã OTA bản `simplev1-6ce35d4908b9`. Lượt kiểm trên bàn ghi được
  trạng thái đứng yên, PWM và ACK bằng 0. Hiệu quả né và quãng trôi trên xe
  còn chờ thử. VL53L0X đã đọc được khoảng cách, logic chặn lùi ở 25 cm chưa
  được tích hợp vào bản OTA này.

Dashboard `http://192.168.4.1/` hiển thị số đo. Lệnh `awcarctl.py info motion`
có `us_mm` theo thứ tự trước/trái/phải, `avoid` cho pha và động tác,
`pwm_ack` cho duty FPGA xác nhận. Xem thêm
[mô phỏng Python](../../../utils/README.md) và [chi tiết Motion](../main/README.md).
