# Công cụ

Demo dashboard trên máy tính: từ gốc repo chạy `python utils/simulator.py --port 8827`,
rồi mở `http://127.0.0.1:8827`. Chọn Mở điều khiển ngang để thử lái mô phỏng.
Simulator chỉ nghe localhost, dùng Control C++ native; không truy cập xe, router
hay serial. Hai SSID Demo-Motion/Demo-Brain và IPv4 thuộc dải tài liệu là giả lập,
không phải cấu hình thật. Dừng server bằng Ctrl+C. Không nhập mật khẩu thật.

`motion_primitives_sim.py`: mô phỏng offline động tác, tròn/số 8 và đề-pa mũ.
Thư viện chuẩn cho phép tính/đối chiếu; matplotlib chỉ dùng vẽ hình, cài bằng
`python -m pip install -r utils/requirements-motion-sim.txt` trong venv riêng.
Không gửi UART/SPI, không truy cập board hoặc sửa firmware. Xem
[nghiên cứu và giới hạn mô hình](../docs/motion-primitives-study.md).

`front_avoidance_sim.py` dùng Python phát sự kiện cảm biến, lệnh giữ và ACK
giả lập vào cùng mã C++ của Motion. Chạy từ root với
`python utils/front_avoidance_sim.py --output build/front-avoidance`.
Mỗi kịch bản xuất CSV cho mốc phát/nhận ECHO, pha né, GPIO driver, duty và ACK.
Kịch bản tìm lối phát thêm dữ liệu laser và MPU giả lập để kiểm xoay từng bước,
chờ mẫu từ hướng mới, thử phía mất ECHO, lùi với VL hợp lệ, mất ACK,
nhả nút và tiếp tục quan sát khi hết ngân sách tìm lối 3 giây. Các ca giữ dài
kiểm thử lại hai bên có bằng chứng, sau lùi, nhiễu nhỏ, mất mẫu không tạo
bằng chứng, mở lối sau và MPU phục hồi; không yêu cầu nhấn lại khi còn lease.
`reopening_cycles` trong summary kiểm 21 s giữ liên tục: bốn chu kỳ đóng/mở
mới từng hướng trái/phải/sau, đối chứng số đo tĩnh và chuỗi số đo lỗi kéo dài
giống hệt vật chuyển. Ghi latency từ lúc báo cáo môi trường đổi đến entry
bước; không suy tư thế hoặc góc xe từ PWM, không coi phản ví dụ là né an toàn.
Bộ kiểm ngưỡng so sánh dưới, đúng và trên mức ở cả bốn hướng. Mô hình laser
lấy thời gian nghỉ từ firmware và giả định phép đo mất 33 ms. Mẫu thiếu hoặc
quá hạn được bỏ qua theo chính sách hiện hành; mô hình có 32 ca mất dữ liệu
trong lúc chạy. Không coi thời gian mô phỏng là số đo độ trễ thực trên xe.
Tệp `summary.json` chứa kết quả quét thời điểm vật cản xuất hiện và các ví dụ
quãng dừng với tốc độ, giảm tốc giả định. Phép đo trên xe cần kiểm chứng riêng.
Trường `reverse_startup` ghi mốc vào pha, driver, duty khác 0, ACK tổng hợp
và zero ở ga thấp/trung/cao, sau dừng hoặc xoay; cùng các ca ngắt giữa bước.
Trường `spin_startup` ghi 6 ca xoay trái/phải ga 1/50/100, timeline PWM/ACK,
góc mô hình lý tưởng ở lúc cắt và các ca transient/cắt. Mô hình 0,45 m/s,
track 0,13 m, tau 150 ms, không có ma sát tĩnh hay slip; không hiệu chuẩn xe.

`benchmark_web_render.py --port 8798 --baseline-port 8800 --baseline-ref 97f9fcd`:
A/B HTML thật trên hai simulator localhost riêng. Server8800 dùng `simulator.py
--html <HTML baseline>`; server8798 dùng HTML hiện tại. Tool xác minh đúng HTML,
đếm DOM mutation và thời gian callback STATUS trên host.
Không phát MOVE tự động hoặc coi số đo host là độ trễ Wi-Fi/PWM.

`awcarctl.py discover`, `info brain|motion`, `logs brain|motion --seconds 60`:
đọc quản trị trên STA, HTTPS3232; thêm `--ip` khi không tìm thấy .local.
Khi rớt kết nối, công cụ tự kết nối lại và tiếp tục đọc từ mẫu cuối đã nhận.
Thông báo mất kết nối, khởi động lại và mẫu đã bị ghi đè nằm ở stderr.
Lượt thu rỗng hoặc kết thúc khi vẫn mất kết nối trả mã lỗi.
`logs motion --seconds 20 --fresh` chỉ in mẫu phát sinh sau khi bắt đầu thu.
Dùng sau khi đã cố định mục tiêu VL53L0X để bỏ mẫu cũ trong bộ đệm của Motion.
`upload brain` nạp app vào slot không chạy, xác minh boot/ELF và health cục bộ;
Motion phải migration riêng trước. `test_ota_receiver.py` kiểm các ca từ chối,
truyền dở và reset, chỉ chạy trên bàn với `--vm-off`.

`migrate_motion_ota.py` chỉ dành lần USB chuyển từ layout legacy; đã bootstrap
thì chỉ upload app. Mỗi vùng bị ghi đều sao lưu trước, giữ factory/NVS/motioncfg.

`analyze_phone_latency.py <COM7.txt>` chỉ trích số của latency_probe và runtime,
không sao chép raw serial/ASR. Thiếu10mẫu mỗi hướng không đánh dấu pass.
Build sinh token/chứng chỉ riêng trong build/private/management-keys; giữ chúng
để dùng từ laptop, không commit. CLI pin đúng chứng chỉ, không dùng verify=false.

`probe_ap_boundary.py --ip <Motion-STA-IP>`: từ LAN router kiểm root và WS handshake
thật/giả Host/Origin AP; không gửi frame lái. Địa chỉ AP192.168.4.1 bị từ chối đầu vào.

`build_esp.py motion|brain`: build ESP-IDF, không nạp. `build_host.py`: native C++.
Các thư mục build, log thô, flash dump không đưa vào Git. Công cụ flash phải xác nhận
đúng manifest/board và trạng thái VM trước khi dùng; không tự dò rồi ghi mọi COM.

Chi tiết lệnh ở [build.md](../docs/build.md). `serial_log.py` chỉ đọc console,
không reset/gửi lệnh; phân biệt watchdog với panic. `check_wiring.py` đối chiếu
netlist XML xuất bằng KiCad với contract và CST thực. `program_fpga.py` mặc định
SRAM, Flash đòi hash/báo cáo SPI khớp. `simulator.py` dùng lõi C++ thật; `soak.py`
chỉ đo host. `generate_schematic.py` không ghi đè mặc định, giữ schematic cũ riêng.
