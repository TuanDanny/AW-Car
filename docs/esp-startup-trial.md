# Thử khởi động giãn tải cho AW-Car

Thời gian chờ tính từ lúc ứng dụng ESP32 bắt đầu. Tụ nạp ngay khi cấp nguồn, còn firmware chỉ dời các tác vụ chạy sau bootloader. Giữ điện áp nguồn trên xe như đã chốt và giữ brownout detector bật.

| Board | Trình tự |
| --- | --- |
| Motion | Kéo STBY xuống ngay khi vào ứng dụng. Sau 1 s khởi tạo NVS, SPI và UART. Sau thêm 250 ms bật AP/STA, khởi tạo chân dò mép và mở Web. Sau thêm 250 ms bắt đầu ToF, rồi thêm 250 ms để bắt đầu MPU. |
| Brain | Báo xanh dương ngay khi vào ứng dụng. Sau 3 s khởi tạo NVS và OLED. Chờ 250 ms trước audio, rồi giữ khoảng chờ 150 ms hiện có trước Wi-Fi. Xiaozhi được xử lý qua tác vụ kết nối hiện có sau khi có mạng. |
| Tang | Tự khởi động khi được cấp nguồn. LED chớp khi chờ, sáng khi thấy liên kết SPI theo logic hiện có. |

Manual qua AP Motion không cần Brain, router hay Xiaozhi. LED Motion chuyển theo trạng thái SPI. LED Brain xanh dương khi chưa đủ Wi-Fi và Xiaozhi, xanh lá khi cả hai sẵn sàng. Hai bộ đo cảm biến chạy trên bus riêng và không chặn việc mở Web.

## Kiểm tra

- Dùng `python -m unittest discover -s test` và `python utils/check_repo.py` tại root checkout thử nghiệm.
- `python build/startup_smoke.py` chạy các điểm vào ứng dụng với đồng hồ và ngoại vi giả. Bài thử kiểm thứ tự Motion và trạng thái RGB Brain. Phần OLED, I²S, radio và ổn định điện cần kiểm tra trên board.
- Khi thử trên xe, ghi reset reason và thời điểm từng chặng qua console hoặc log quản trị. Sau một lần khởi động nguội, kiểm tra Manual và SPI với VM ngắt. Sau đó kiểm OLED, kết nối Xiaozhi, âm báo, và thử thiếu router để kiểm trạng thái chờ.

Build ESP-IDF 6.1 đạt cho Motion `simplev1-bf269382fece` và Brain `simplev1-0e4ebd0ac73c`. SHA-256 hai app khớp manifest. Kiểm thử host đạt 56 ca và bỏ qua 1 ca Web do chạy riêng. Kiểm thử trình duyệt với Motion giả lập đạt 34 ca. Hai image này dùng danh tính quản trị thử nghiệm. Khi chuẩn bị OTA, build với danh tính quản trị đã có trên đúng board và đối chiếu lại manifest.

Lưu ý: các mã build thử nghiệm ở trên được tạo từ checkout nằm dưới thư mục
`build`, nên phép băm nguồn cũ đã bỏ sót file. Công cụ đã được sửa để băm theo
đường dẫn tương đối. Brain `simplev1-88901564e5d8` và Motion
`simplev1-ba2c76122e72` đã được OTA và xác nhận hợp lệ bằng khóa của board.
Người dùng đã thử dashboard, OLED và loa với VM ngắt. Cần kiểm chứng lại khởi
động nguội toàn hệ thống; log đã ghi lỗi SPI và UART tăng trong lúc thử, chưa
xác định nguyên nhân. Không coi kết nối hoặc an toàn motor là đã nghiệm thu.

Sau đó đã OTA Motion `simplev1-37b3bbfd12c6` và Brain
`simplev1-9bfb493501e8` để đồng bộ thang ga: 1% mới tương ứng duty mục tiêu
64%, tương đương 35% cũ; 0% vẫn dừng. Với xe treo và VM cấp, người dùng xác
nhận bánh quay và dừng sau một xung tiến ngắn. FPGA đã xác nhận lệnh và về 0;
bộ đếm tăng thêm hai khung SPI không hợp lệ trong lượt đó. Chưa kiểm chứng xe
chạy có tải trên sàn, chưa xác định nguyên nhân lỗi SPI hoặc nghiệm thu an toàn.

Tham khảo [luồng boot ESP32-S3](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-guides/startup.html) và [hướng dẫn nguồn ESP32-S3](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/schematic-checklist.html).
