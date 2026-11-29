# Tiến độ PCB ủi V4 — 29/11/2026

## Đã xác nhận

- Người dùng xác nhận [project PCB ủi V4](../schematic/pcb-in/ban-di-day-dang-do/README.md) là bản đã dùng để tự làm mạch hai mặt; đã cung cấp ảnh hai mặt.
- Người dùng cho biết đã xem và xử lý thủ công các điểm cần khoét liên quan DRC, đã hàn khoảng một phần ba linh kiện và thấy ổn ở giai đoạn hiện tại.
- Project KiCad, PCB, schematic và thư viện đã được lưu trên `main` qua PR #27. Khi đưa vào repo, file PCB được đối chiếu SHA-256 với bản trên máy.

## Còn cần xác nhận

- Chưa có kết quả đo thông mạch, cách điện, nối điện các via hai mặt hoặc kiểm tra đầy đủ sau lắp ráp. Chưa coi PCB hay toàn bộ xe đã nghiệm thu điện.
- Chưa xác nhận firmware trong Flash cả ba board trùng source V4 hiện tại; kiểm tra khi ba board được kết nối theo kế hoạch.
- Hai PDF lớp đồng xuất ngày 25/11/2026, trước lần lưu PCB ngày 27/11; schematic lưu ngày 24/11. Chưa đối chiếu đồng bộ các bản này với PCB cuối. Báo cáo DRC ngày 24/11 là kết quả cũ, không đại diện cho file PCB hiện tại hay các sửa chữa thủ công trên bo.
