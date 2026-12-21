# Brain V2 hardware profiles

LAB: mic WS/BCLK/DIN=4/5/6, loa DIN/BCLK/LRCK=7/12/9, OLED SDA/SCL=1/2,
nút nói GPIO8/GND, WS2812=48; UART1 TX10/RX11 460800. Chân Motion chỉ là
tham chiếu và chưa được nối trong thử LAB.
Mic16kHz, I²S loa48kHz, SSD1306 128×64 tại0x3C. AudioService đổi mẫu từ
cloud/OGG (ví dụ24kHz) ra48kHz, không tăng tốc phát PCM.

CAR tham chiếu: mic 4/5/6, loa 7/15/16, OLED 41/42, nút BOOT GPIO0,
UART TX17/RX18. Pinout CAR và firmware đang chạy cần kiểm tra trên board xe.

Wi-Fi chạy STA để dùng cloud. Nếu đặt mật khẩu hợp lệ trong sdkconfig local,
S3 cũng phát `Brain-Viet`. Điện thoại nối mạng này rồi mở `http://192.168.4.1/`
để xem trạng thái, câu vừa nghe và câu trả lời mới nhất. Web được phục vụ trực tiếp trên S3.
Mật khẩu trống tắt SoftAP/monitor; trang không chấp nhận truy cập qua STA.
STA dùng SsidManager/NVS cũ. Credential từ Motion
được xếp hàng rồi lưu/kết nối ở task riêng, retry1..30s; không ghi password
vào log. LED chỉ thay đổi theo snapshot trạng thái, không điều khiển xe.
Quản trị HTTPS/mDNS trên STA. OTA xác nhận local init/main loop/UART, không đợi cloud;
khi nhận cập nhật sẽ vô hiệu hóa context lái và gửi STOP trước flash.
Sau khi có IP, task STA khởi tạo quản trị trước rồi dùng deadline300ms
để báo connected cho ứng dụng; không sleep chặn callback Wi-Fi.
