# Brain host tests

`python -m unittest discover -s test/brain -v` biên dịch và chạy chính
`esp/brain/main/car/ai_context.hpp` trên host. Kiểm tra metadata thiếu/sai,
callback chờ qua STOP/mode/reset/UART timeout, fresh session và context
được chụp trước khi kết nối. Không mở cổng hoặc chứng nhận phần cứng.

`test_listen.py` chạy chính policy nút và bộ lọc sequence của Brain V2 cùng
codec UART thật trên host: bấm, khung trùng/cũ, wrap, mất đồng bộ, kết nối lại,
CRC lỗi và lệnh dừng. Fixture không mô phỏng scheduler ESP-IDF hoặc nút thật.
