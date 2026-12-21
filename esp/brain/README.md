# Brain tiếng Việt trên ESP32-S3 — bản review chưa nghiệm thu

Mặc định là LAB 4 MiB, không dùng image này trên CAR. CAR tham chiếu phải
chọn `SIMPLE_BRAIN_BOARD=CAR_REFERENCE`, dùng sdkconfig và phân vùng 16 MiB
riêng; chưa xác nhận với board trên xe. Không nạp CAR khi chưa xác minh firmware,
phân vùng, nguồn và phương án rollback. Code quản trị và Motion theo main AW-Car.

Firmware ESP-IDF cho Brain AW-Car có INMP441 16 kHz, MAX98357A I²S 48 kHz, OLED SSD1306 128×64 và nút PTT GPIO8. Brain thu khi giữ nút, gửi WAV khi thả nút, rồi hiển thị transcript và phản hồi. PCM giọng đọc 22.050 Hz được đổi mẫu lên 48 kHz trước khi phát.

Brain có thể hội thoại độc lập. Để gửi lệnh chạy qua UART1, firmware cần trạng thái Motion còn hạn, chế độ AI và phiên điều khiển hợp lệ. [Sơ đồ chân và UART](main/boards/aw-car/README.md).

Với thư mục build ESP-IDF đã cấu hình, chạy `./esp/brain/scripts/build-local.ps1 -Ninja <đường-dẫn-ninja>` từ root. Script lọc token khỏi stdout và stderr của Ninja. Kết quả build nằm ở `esp/brain/build/aw_car_brain.bin`.

[Hướng dẫn bàn giao, build và rollback](../../docs/brain-v2-handover.md) ·
[API và kiểm thử](cloud/README.md) · [Nguồn upstream](UPSTREAM.md)

Mật khẩu SoftAP chỉ đặt trong `sdkconfig` riêng không commit. Không có mật khẩu
hợp lệ thì Brain chạy STA và tắt SoftAP cùng trang theo dõi. Xem
`sdkconfig.lab.example`; không thêm mật khẩu, token hoặc firmware vào Git.
