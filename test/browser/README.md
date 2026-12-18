# Kiểm thử dashboard simplev1

Python Playwright, Chromium headless; kiểm tra trang thật qua WebSocket của
`utils/simulator.py`, dùng lõi C++ native. Không có bộ phân xử/xe giả bằng JS.
Mặc định server `http://127.0.0.1:8783`; simulator cần FPGA/Brain/cloud khỏe để
kiểm tra chuyển AI. Không chạy suite lên xe thật: test chủ động gửi lệnh.

```powershell
python -m pip install -r test/browser/requirements.txt
python -m playwright install chromium
python test/browser/test_dashboard.py --port 8783
```

`--url` chọn URL khác, `--output` chọn thư mục ảnh; `--only` lọc tên test.
`--layout-only` mở file HTML tĩnh và chụp bố cục offline, không kết luận về
hành vi điều khiển. Chạy bình thường chụp toàn trang `dashboard-desktop.png`,
`dashboard-mobile.png` và viewport tương ứng `dashboard-desktop-viewport.png`
(1440×1000), `dashboard-mobile-viewport.png` (390×844).
Ca bố cục cũng chụp overview 320px, `cockpit-desktop.png`,
`cockpit-landscape.png` (844×390); ca xoay chụp `cockpit-portrait.png`.
Ảnh/log sinh ra ở `output/`, được bỏ qua bởi Git. Không ghi mật khẩu vào log.

Suite có kiểm tra bấm tức thời, giữ 20 Hz, nhả ngoài nút nhờ pointer capture,
cancel, phối hợp ga và hướng bằng nhiều phím/ngón, nhả ga dừng, blur/hidden, focus ô nhập,
STOP/Space, mode/listen, Wi-Fi, mất STATUS một lần, AI mất STATUS, tab takeover
1001/controller_replaced, refresh và nối lại tường minh. Proxy mất STATUS chỉ
bỏ bản tin từ server thật, không tự tạo phản hồi hay phân xử lệnh.

Ca18 bật MAINTENANCE qua native core: thao tác giữ bị xóa, khóa nút lái/mode và
thoát bảo trì không phát lại lệnh. Fixture `/sim/*` chỉ có trên localhost.

Ca19/20 dùng WebSocket browser thật (không proxy Playwright) để chèn bufferedAmount
bận60ms và bận kéo dài: giữ ngắn được tiếp tục, tắc dài phải nhấn lại. Ca21 giữ
touch3giây qua nhiều STATUS; ca22 xác nhận AI bỏ duration chạy3giây. Đây là kiểm
điều kiện phần mềm, không giả làm số đo Wi-Fi điện thoại thật.

Ca23/24 kiểm observer `/#latency`: đủ bốn nút, giá trị timestamp hợp lệ và hủy
lượt đo khi generation đổi. Observer dùng native WebSocket, không proxy.

Ca25 gửi repeat và STATUS liền nhau: simulator phải chạy input→tick→snapshot
như firmware, không công bố reason Released trung gian kèm duty đang khác0.
Đã tái hiện trước sửa:405/Released; sau sửa:405/Active. Không nới timeout của
observer hoặc bỏ assertion để che lỗi đồng bộ trong mô hình host.

Ca26 theo dõi mutation qua 10 STATUS. Khi bấm và nhả Tiến ở ga mặc định,
duty cập nhật từ +864 về 0.

Ca27–30 kiểm tra sáu nút cung/pivot ở ga 0/1/100%, đóng nhóm đang giữ phải neutral và
không replay khi mở lại, AI dùng action mới/generation cũ bị từ chối, touch
giữ và touchCancel ở cockpit ngang 844×390. Bốn nút cũ vẫn kiểm nguyên các ca trước.

Các ca W/A/D kiểm tra hai phím rẽ chồng nhau khi giữ W, nhả phím mới để trở lại
hướng còn giữ và dừng khi nhấn W/S đồng thời. Không coi mô phỏng là số đo xe thật.

Ca AI dùng `/sim/event` để kiểm tra thời lượng native, STOP/generation cũ và
AI tiếp tục khi đóng Web. Mỗi test reset simulator; không chạy đồng thời một
suite khác cùng cổng. Thời gian bấm/chu kỳ giữ đo trên browser/host, không
phải độ trễ ESP32, SPI hoặc motor.

`python -m unittest discover -s test` bỏ qua browser khi không được chỉ định;
đặt `AW_CAR_BROWSER_URL=http://127.0.0.1:8783` để chạy cùng discovery.

Ca tải lại theo dõi từng WebSocket và generation: không nhầm lệnh lặp hợp lệ
của trang cũ trước điều hướng với lệnh phát lại của trang mới. Kiểm phím đơn,
hai phím, chuột và nhiều vị trí trong chu kỳ giữ 50 ms; phím cũ phải nhả trước
khi cho lệnh mới.

Ca56–58 kiểm trang tổng quan không phát drive, phím đang giữ trước khi mở
cockpit, xoay dọc cảm ứng/STOP, SSID và IP độc lập, mất UART/STA/STATUS,
chọn tên không gửi Wi-Fi, xóa mật khẩu, chỉ lưu tên mạng, giới hạn 10, xóa,
reload, dữ liệu lưu hỏng và Storage bị chặn. Telemetry Wi-Fi fixture là giả
lập, không kiểm kết nối Wi-Fi hoặc NVS của phần cứng.

Ca59–61 kiểm popup dừng giữ, khóa điều khiển và không replay, STOP cố định
khi cuộn, telemetry U19/U20/U21/VL hợp lệ/thiếu/yếu/quá hạn, không hiện số đo
của mẫu lỗi; kiểm hit-test nút ở 844×390, 667×375 và 568×320. Ảnh
`cockpit-sensors-*.png` và `cockpit-settings-small.png` dùng số liệu fixture.
Ca60 kiểm sơ đồ xe theo thiết kế người dùng: bốn ô đúng hướng, nằm trong
viewport và không chồng nhau, ẩn số đo lỗi, các nút chính cao ít nhất 44 px.
Kiểm hit-test nút chính cả khi mở nhóm sáu động tác bổ sung và từng nút
trong nhóm. Ảnh nhóm mở: `cockpit-primitives-*.png`. Ca61 dùng CDP đa chạm: ngón 1
giữ Tiến, ngón 2 mở bánh răng, STOP tùy nhánh, đóng popup trước khi nhả ngón 1;
không drive lại sau neutral, chỉ lần chạm mới được phép lái. Trước sửa ca61
không mở được popup (timeout); sau sửa pointerdown cả hai nhánh PASS.
Ca48 vẫn kiểm giữ dài và cancel không liên quan; đổi ga khi giữ không còn
được phép tiếp tục lượt cũ theo yêu cầu mới.

Tùy chọn `--lease-trace` xuất timeline browser/WS/STATUS qua reload/takeover
trong thư mục output, không lưu mật khẩu. Xem [Lease lab](../lease_lab/README.md).
