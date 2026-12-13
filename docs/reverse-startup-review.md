# Điều tra tự lùi tìm đường — bản thử Manual

Tài liệu lịch sử của commit tự lùi. Bản thử tự xoay sau đó được mô tả riêng
tại [spin-startup-review.md](spin-startup-review.md); thông số xoay 75 ms
không còn là cấu hình mới nhất. Tự lùi 150 ms giữ nguyên.

Nền `91d5df423f5ace4a0e4ef0a4fd5a700eb988799d`, nhánh `codex/ultrasonic-sensors`.
Người thử báo motor muốn quay nhưng không khởi động khi tự lùi; ACK từng ghi
-932/-932 tới -1350/-1350 khi VM ngắt. Đây là thông tin người dùng cung cấp,
không có trace đồng bộ chân PWM/dòng điện/bánh để xác định nguyên nhân vật lý.

## Đường điều khiển và đơn vị

| Chặng | Source | Giá trị / hành vi |
| --- | --- | --- |
| Thanh ga / nút | `esp/motion/web/index.html` | 0→0; 1..100→64+round((T-1)*36/99) %. Thanh ga 1/50/100 tương ứng speed 64/82/100. Nút và bàn phím kết hợp thành action; cockpit đồng bộ thanh ga. |
| WS | `esp/motion/main/web.cpp` | `drive` gồm action, speed nguyên 0..100, avoid, generation; gửi ngay rồi lặp 50 ms; kiểm mode, link, generation; STOP và neutral riêng. |
| Mailbox | `esp/motion/main/runtime.cpp`, `.hpp` | `command_us` là mốc nhận lệnh mới nhất, khác `probe_us`. STOP/neutral/mode/disconnect/đổi ngưỡng hủy phản xạ. Control task core 1 chờ thông báo tối đa nhịp 5 ms (không phải cam kết realtime); thời gian us từ esp_timer, Control dùng ms. |
| Phản xạ | `reflex/front_avoidance.cpp`, `recovery.cpp`, `ranges.hpp`, `timing.hpp` | Lease 250 ms; ACK timeout 50 ms; settle >=250 ms kể từ zero ACK, gyro yên và survey mới; ngưỡng chung 300..700 mm (bản sửa P1 chỉ kiểm bên cùng hướng xoay); trước tối thiểu 200 mm khi tự xoay. Tự lùi một lần/lượt khi VL không dùng được hoặc mẫu mới > ngưỡng+100 mm; mẫu hợp lệ <= biên cắt dừng, lỗi bị bỏ qua. |
| Điều khiển | `esp/shared/src/control.cpp`, `include/simple/primitives.hpp` | speed % thành F=round(speed*1350/100); H=round(speed*1350/200). Tiến (+F,+F), lùi (-F,-F), trái (-F,+F), phải (+F,-F); cung/pivot theo bảng protocol. PID không tham gia. Guard đảo chiều 40 ms từ duty khác 0 cuối cùng, thức driver với deadline now_ms+1, rồi mới áp dụng envelope. |
| GPIO/SPI | `runtime.cpp`, `esp/shared/src/protocol.cpp` | GPIO10 STBY đặt trước gửi SPI. SPI2 mode 0, 1 MHz, 32 byte = 256 us dữ liệu; CS setup/hold 2 us, firmware đợi tối thiểu 4 us sau lần truyền trước. TX magic 53 31, version, seq u16 LE, left/right i16 LE, CRC16 CCITT-FALSE. RX magic 53 52, applied_seq, encoder/status, CRC; kiểm seq khớp khung trước. |
| FPGA | `fpga/rtl/spi32.sv`, `simplev1_core.sv`, `pwm_pair.sv` | SPI oversample 27 MHz; đủ 256 bit + CRC + range [-1350,1350] + reserved/version đúng mới commit nguyên tử khi CS lên. RX snapshot tại CS xuống, ACK không phải đo chân PWM. Watchdog 13.500.000 tick = 500 ms, invalid không refresh. PWM 1350 tick/chu kỳ = 50 us = 20 kHz; chốt tại biên, đảo dấu trực tiếp thêm một chu kỳ zero, watchdog/reset cắt; duty âm IN2 PWM, IN1 LOW, dương ngược lại. |
| Tang/DRV | `fpga/targets/tang_nano9k/simplev1_nano9k.sv`, `.cst`, README root V4 | POR/S2 mask chân output; không có phép đổi duty thêm. DRV nhận IN1/IN2 cùng STBY từ Motion. AO/BO, VM, dòng và ma sát mới quyết định bánh có quay. |

Các chân source/CST đối chiếu bảng V4: GPIO42→P25 MOSI, GPIO41←P26 MISO,
GPIO40→P29 SCLK, GPIO39→P30 CS; GPIO10 qua hai nhánh đến STBY trái/phải.
Tang P51/P35→IN1/IN2 trái, P31/P32→IN1/IN2 phải; mỗi IN nối AIN/BIN tương
ứng, AO/BO riêng cho hai motor. Encoder P49/P48 qua chuyển mức, một OUT
mỗi bên không cho chiều. Pxx là số package, không phải chân header.
`docs/esp-startup-trial.md` ghi bánh quay trong thử xung tiến ngắn khi treo
xe và có VM ở mốc firmware cũ. README cảm biến có bằng chứng ACK khi VM ngắt.
Các chân ở đây chỉ đối chiếu code/tài liệu V4; không xác nhận dây/Flash/scope
trên xe hiện tại. Không lấy bảng pin trước V4 làm pinout đang dùng.

## Trước/sau và lựa chọn thử

Pha cũ đếm 75 ms từ lúc `step_since_us_` được đặt, trước `Control::tick`,
GPIO và SPI. Không đề-pa. Bản mới chỉ đổi `kReverseStepUs=150000` và cho
`boost_allowed()` đúng trong SearchReverse; SearchStep/Probe giữ 75 ms và
không boost. Không gia hạn timer từ PWM hoặc ACK, không kéo dài ngân sách 3 s.
Gain/tau hiện hành lấy từ cấu hình Motion, không ghi cứng mức ga mới. Envelope
g(t)=1+(min(1.4,1350/F)-1)*exp(-t/150ms), tính từ lần output đầu tiên;
giữ dấu và clamp 1350. 100% đã bão hòa, chỉ tăng thời gian có thể giúp.
Đây là thử nghiệm 150 ms (một tau), không phải giá trị breakaway đã đo.

| T (%) | speed (%) | Duty cũ mỗi bên | Đỉnh mới | HIGH cũ / đỉnh mới (us) |
| --- | --- | --- | --- | --- |
| 1 | 64 | -864 | -1210 | 32.00 / 44.81 |
| 50 | 82 | -1107 | -1350 | 41.00 / 50.00 |
| 100 | 100 | -1350 | -1350 | 50.00 / 50.00 |

Độ rộng HIGH = abs(duty)/27 us; 1350 là HIGH liên tục, không phải xung rời.
ACK -932 là 69.04% setpoint, không phải tốc độ hoặc đo dòng. ACK chỉ xác
nhận FPGA đã chốt seq; pin PWM chờ biên tối đa một chu kỳ 50 us nếu từ zero,
đảo dấu trực tiếp có thêm 50 us. Nếu STOP/guard/deadline xảy ra trước lần
tick đầu có PWM, hoặc khung khác 0 bị lỗi, không bảo đảm pin có xung.
GPIO STBY được yêu cầu HIGH trước SPI, guard 1 ms là đồng hồ phần mềm,
chưa đo thời gian thức driver thật. Khi đã chờ zero ACK và settle 250 ms,
guard 40 ms đã hết theo đồng hồ Control, kể cả sau xoay có đổi dấu một bên.
Không bỏ guard cho đổi chiều trực tiếp. Zero gửi và GPIO LOW đi trước ACK zero.

Host baseline thu trước sửa từ cùng `simulate()` trên commit nền. Tất cả
ba duty cho cùng timeline dưới đây (ms đồng hồ mô phỏng; ACK tổng hợp):

| Ca | Phiên bản | Entry / driver ON | PWM đầu | ACK đầu | zero / zero ACK | cửa sổ lệnh PWM |
| --- | --- | --- | --- | --- | --- | --- |
| Sau dừng | cũ | 928 | 933 | 938 | 1005 / 1010 | 72 ms |
| Sau dừng | mới | 928 | 933 | 938 | 1080 / 1085 | 147 ms |
| Sau xoay | cũ | 2185 | 2190 | 2195 | 2261 / 2266 | 71 ms |
| Sau xoay | mới | 2185 | 2190 | 2195 | 2339 / 2344 | 149 ms |

Tại mốc zero, model cắt driver cùng tick, ACK zero ở tick sau. Mốc pha có
thể quá 150 ms một phần nhịp 5 ms; không phải giới hạn thời gian cứng trên
ESP32 nếu scheduler treo. Khi test bỏ lỡ toàn bước, zero và không gửi PWM
muộn. Release/STOP ở entry+25 ms cắt tại +25; lease cắt +25; mất ACK được
tiêm +10 và cắt +57; VL đổi sang số hợp lệ 600 mm, cắt lúc publish +37.
Với ga 1, last duty mới khoảng -998/-996; ga 50 khoảng -1201/-1200.
Mô phỏng giữ 3 s nên một kịch bản xoay→probe→lùi→xoay không còn đủ thời gian
cho probe cuối. Không đổi policy cảm biến, thời gian xoay hay Manual thường.

## Đo thực tế sau khi review (không thực hiện trong lượt này)

1. Giữ VM ngắt, xác minh firmware ID và pinout thực tế; dùng logic analyzer
   mức logic 3.3 V/GND chung trên GPIO10, CS/SCLK/MOSI/MISO và IN1/IN2 hai bên.
   Trigger vào cạnh STBY, lưu đủ trước/sau khoảng 300 ms và decode SPI seq/CRC.
   Xác nhận từ zero ACK tới STBY, từ STBY tới frame âm, từ CS lên tới xung
   IN2 đầu, frame ACK tiếp theo, zero/ACK zero; đếm chu kỳ 50 us và duty HIGH.
   Log STATUS/management 100/500 ms có thể bỏ lỡ cả bước; không dùng log
   polling làm phép đo cạnh. Kiểm thiếu khung, STBY LOW, PWM sai dấu, lỗi ACK.
2. Chỉ sau khi người dùng duyệt thử có VM: xe cố định/treo chắc, khoảng trống,
   ngắt nguồn khẩn cấp sẵn, dòng/VM trong giới hạn linh kiện. Đo VM tại driver,
   dòng khởi động và điện áp motor bằng dụng cụ phù hợp, không nối mass scope
   vào đầu cầu H đang chuyển mạch. Quay video/encoder đồng bộ dấu mốc; encoder
   một OUT không chứng minh chiều, video đánh dấu bánh bổ sung. So sánh Manual
   lùi và tự lùi cùng T=1/50/100, cùng pin/tải; đo thời gian breakaway, quãng
   lùi/trôi, sụt VM, reset/driver fault. Nếu PWM đúng mà bánh không quay, kiểm
   nguồn, driver, dây, motor/ma sát; không tự tăng gain/duration hoặc giữ motor
   kẹt. Không coi 100% PWM là 100% tốc độ, không lấy ACK làm bằng chứng bánh quay.
3. Trước khi thử trên sàn, xác nhận khoảng hở/vùng mù và quãng dừng ở từng ga.
   Với giả định 0,45 m/s của sa bàn, lệnh 150 ms có thể đi 67,5 mm nếu đạt
   tốc độ đó ngay, so với 33,75 mm ở 75 ms; còn quãng trôi, tốc độ thực chưa
   đo. Đây không phải chặn trên quãng đường xe thật. VL vẫn lấy mẫu hữu hạn,
   fail-open còn nguy cơ va chạm khi mất mẫu. Xoay cũng có thể thiếu breakaway
   nhưng giữ nguyên cho tới khi có đo góc và dòng riêng, không xoay liên tục.

## Tái hiện

`python -m unittest discover -s test`; `python utils/front_avoidance_sim.py
--output build/front-avoidance-reverse-review` (summary `reverse_startup`, CSV);
`python test/vehicle_sim/check_lab.py` với server localhost riêng;
`python test/browser/test_dashboard.py` với simulator; `python
utils/build_fpga.py --rtl-only`. Native dùng đúng source reflex/Control,
ACK fixture là khung trước giả lập, không chạy FreeRTOS hay SPI điện; RTL
kiểm SPI và pin logic, không phải test motor. Sa bàn không có ma sát tĩnh,
giới hạn dòng hoặc sụt nguồn. Bản thử không thay đổi FPGA RTL, pinout hay protocol.
