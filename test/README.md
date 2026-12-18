# Kiểm thử simplev1

`python -m unittest discover -s test` chạy kiểm tra cấu trúc/vector và native core.
`host_tests.cpp` dùng đúng source shared của firmware. Browser và RTL kiểm riêng.
Giả lập không chứng minh Wi-Fi/audio/timing FreeRTOS hoặc motor thật.

`host_tests.cpp` kiểm 10.240 tổ hợp bốn trạng thái của bốn cảm biến, tám động
tác và năm ngưỡng, cùng 5.120 chuyển tiếp sang vật gần. Các ca bao gồm chính
sách bỏ qua mẫu thiếu/lỗi/quá hạn theo yêu cầu; không khẳng định phía trước hoặc
sau an toàn khi không có mẫu. `utils/front_avoidance_sim.py` dùng cùng chính sách
và có 32 ca mất dữ liệu khi đang điều khiển.
Ma trận 1.400 ca chất lượng/tuổi mẫu riêng kiểm cả pivot, biên
249999/250000/250001 us, và các test recovery kiểm chuyển trạng thái khi tìm
đường. `test_vehicle_telemetry.py` kiểm biên hiển thị 750/800 ms độc lập với
điều khiển và giữ mã lỗi VL. Browser gửi payload từ cùng helper telemetry
với timestamp xác định để kiểm nội dung dashboard ngay trước/đúng/sau ba mốc.
Ma trận recovery riêng kiểm cả hai bên tại năm ngưỡng, mẫu mất/không ECHO/yếu/
lỗi/quá hạn, biên dưới/bằng/trên ngưỡng trước và trong xoay, cả hai mất mẫu,
biên U19 199/200/201 mm không chặn xoay cả hai hướng (kể cả probe), U19
đổi giữa bước, và tự lùi với VL lỗi rồi có mẫu gần.
`host_tests.cpp` kiểm thêm 12 ca tự lùi/abort và 3 ca đảo chiều trực tiếp;
`front_avoidance_sim.py` đo 6 cửa sổ PWM/ACK tổng hợp ở ga 1/50/100 và 5 ca
cắt tự lùi. `tb_spi` kiểm 5 setpoint âm bằng nhau, số tick IN2 và ACK về 0.
Ma trận xoay mới kiểm 98 ca: 2 hướng × 3 mức duty × 4 transient U19 × 4 kết
quả survey, cùng 2 ca mất gyro. Mô phỏng thêm 11 ca xoay và cắt bước; quét
197 mốc nhả nút. `tb_spi` kiểm thêm 6 cặp duty đối dấu và zero giữa bước.
Host kiểm nhiều chu kỳ đóng/mở trái/phải/sau khi vẫn giữ Tiến, hysteresis
150 mm và acquisition độc lập trải >=100 ms mỗi nửa chu kỳ. Mẫu lặp, mất ECHO,
nhiễu ngắn, số đo giữa vùng hysteresis không tự cấp quyền. Kiểm cả sáu đợt
trước thoáng clear/mất mẫu, không xóa lịch sử tự xoay/lùi. U19 thông thoáng
hợp lệ liên tục 1 s vẫn làm mới toàn bộ lịch sử. Native có phản ví dụ nhiễu
dài báo chu kỳ giống vật thật: không thể phân biệt chỉ từ dữ liệu hiện có.

Ca `front_clear_evidence` đi qua chính `guard_sample` như Runtime: ba
hướng trái/phải/lùi × bảy loại U19 không dùng được, hai lần gián đoạn
1,5 s mỗi ca. Giữ Tiến vẫn fail-open nhưng không xóa lịch sử né; vật gần
trở lại không cấp thêm bước nếu hướng không thay đổi. Đối chứng đóng/mở
hướng thật và U19 thoáng thật vẫn cho bước mới. Mô phỏng xác định có ba
cảnh 31 s với U19 no echo hai lần; xem
[RED/GREEN và provenance](../docs/continuous-manual-review.md#phân-biệt-quyền-fail-open-và-bằng-chứng-u19-thông-thoáng-14122026).

`test_motion_primitives_sim.py`: 20 kiểm thử offline; lưới 6.561 tổ hợp ga/rẽ,
quỹ đạo đối chiếu giải tích, giảm bước tích phân, STOP không có đuôi mũ,
refresh 20 Hz không kích đề-pa lại, và phản ví dụ ma sát/độ lệch hai bên.
Chạy bằng Python chuẩn; không cần matplotlib cho unit test.

`test_primitives_native.py`: chạy C++ firmware qua ctypes, đối chiếu 1.111
action/mức ga với số hữu tỷ Python và envelope với hàm mũ Python (dưới1tick).
Kiểm cả timeout/STOP/đổi chiều/wake/bảo trì khi envelope bật bằng thông số test.

`test_ota_image.py` kiểm role/chip/project/hash trước upload. Ca lỗi receiver/reset
và rollback phải thử board thật bằng utils/test_ota_receiver.py và bản test health;
không đánh dấu đạt từ cấu hình bootloader hoặc mô phỏng.

[Phòng thử xe ảo 2D](vehicle_sim/README.md) cho phép điều khiển dashboard,
đặt vật cản, giả lập lỗi và tải log trên localhost.

[Lease lab](lease_lab/README.md) bổ sung trace đối chiếu input, WebSocket,
mailbox giả lập, quyết định native, PWM và ACK; dùng riêng để điều tra
lease/timeout, không nạp firmware hoặc điều khiển board.
