# Brain tiếng Việt V2 — thay đổi dự kiến

- Ứng viên tích hợp: gỡ xử lý riêng hai transcript nhận dạng sai; giữ grammar và kiểm tra an toàn theo cả câu. ASR có thể chép sai và có thể tạo transcript trông như lệnh hợp lệ; cần người tích hợp đánh giá cùng cơ chế dừng độc lập.
- PTT WAV 16 kHz, xử lý giọng nói và phát I²S 48 kHz; hủy phát khi bắt đầu lượt mới.
- Nhận dạng tiếng Việt qua dịch vụ cloud, mẫu lệnh cả câu, chặn phủ định/mơ hồ; hỏi đáp không được tạo lệnh lái.
- Hội thoại có giới hạn và ý định chờ với thời hạn, generation và yêu cầu xác nhận; không phục hồi lệnh cũ sau STOP/mất liên kết.
- Dùng chung logic với hai cấu hình LAB/CAR tham chiếu; chuyển ga một lần sang duty theo AW-Car và gửi simplev1 qua UART.
- Quản lý SoftAP bằng cấu hình local, chặn trang trạng thái trên STA; đồng bộ giờ qua SNTP không tắt TLS.
- Bản này là ứng viên chờ review, chưa nghiệm thu trên xe; còn các hạn chế và thử nghiệm ghi trong hướng dẫn bàn giao.
