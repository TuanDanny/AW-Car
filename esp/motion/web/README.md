# Web Motion simplev1

`index.html` là toàn bộ dashboard tiếng Việt: HTML/CSS/JavaScript nội tuyến,
không dependency, CDN hoặc tài nguyên ngoài. Motion phục vụ ở `/`, WebSocket `/ws`.
Contract nằm tại `docs/protocol.md`; hướng dẫn tại `docs/dashboard.md`.
Render kiểm giá trị text/attribute trước khi ghi, tái dùng Intl.NumberFormat.
Không đổi cadence20Hz/STATUS10Hz hoặc dời xử lý quyền/STOP sang lịch vẽ.

Trang tổng quan không phát lệnh hướng; mở cockpit mới lái bằng nút/phím.
Giao diện xanh–trắng và cockpit xanh đậm tích hợp thiết kế người dùng
ở `web-tu-chinh/index.html` (file thiết kế gốc giữ riêng). Cockpit dùng sơ đồ
xe nhìn từ trên, bốn ô U19/U20/U21/VL theo hướng, không phải mô hình kích
thước/vùng quét thật. Ô hiện mm khi mẫu hợp lệ hoặc trạng thái lỗi ngắn
khi mẫu không dùng được. Bốn mũi tên và ba nút bánh răng/STOP/X giữ nguyên
chức năng; nhóm sáu động tác bổ sung nằm dưới cụm nút góc phải.
Popup chứa chế độ, né, ngưỡng, ga; STOP luôn truy cập được ở tiêu đề popup.
Thanh ga chỉ hiển thị trong Cài đặt, không nằm trên trang tổng quan.
Mở/đóng popup hoặc đổi ga hủy thao tác giữ, không khôi phục lệnh cũ.
Bánh răng và đóng popup nhận pointerdown kể cả ngón phụ, với click bàn phím
làm dự phòng; không khởi động lại lệnh khi nhả ngón cũ.
Điện thoại dọc yêu cầu xoay, hủy giữ; desktop vẫn dùng cockpit. Lịch sử Wi-Fi
chỉ lưu tối đa 10 SSID đã quan sát kết nối thành công trên trình duyệt, không
lưu mật khẩu; không thay NVS hay giao thức. Xem giới hạn trong docs/dashboard.md.

Giữ Tiến/Lùi cùng Trái/Phải hoặc W/S cùng A/D để chạy theo cung, gửi ngay và lặp
50 ms. Nhả hướng khi còn giữ ga thì đi thẳng; nhả ga sẽ dừng và xóa mọi nút giữ.
Hai bàn đạp đối nhau hủy thao tác. Khi đang giữ Tiến/Lùi, nếu Trái và Phải
chồng nhau lúc đổi hướng, hướng được nhấn sau có hiệu lực; khi quay tại chỗ,
hai hướng đối nhau hủy thao tác. Space gửi STOP. Sau lỗi mạng trang thử kết nối
lại, không tự phát lại lệnh. Trạng thái/PWM là dữ liệu Motion trả về, không phải
bằng chứng xe đã dừng hoặc tốc độ đo. Simulator phải bật nhãn mô phỏng.

Kiểm thử trình duyệt: `python test/browser/test_dashboard.py --port 8783` sau
khi simulator C++ của `utils/simulator.py` đã sẵn sàng. Không dùng trang này để
thay deadline hoặc phân xử của Motion.
