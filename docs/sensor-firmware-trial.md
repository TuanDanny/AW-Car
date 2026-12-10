# Firmware xe thử né vật cản

Đối chiếu qua quản trị HTTPS ngày 10/12/2026. Cả Motion và Brain báo OTA `valid`.

| Board | Build đang chạy | Commit nguồn | SHA-256 ELF ghi trong app |
| --- | --- | --- | --- |
| Motion | `simplev1-cec717748bda` | [`1659eaf4`](https://github.com/TuanDanny/AW-Car/tree/1659eaf4dc87ae8a2aca10f50bb70abd3c8b9f9b) | `76ee91a889cd4aca2439637d6ae7bada5a4d1d25330ff455fe760c832c35b115` |
| Brain | `simplev1-9bfb493501e8` | [`907ad845`](https://github.com/TuanDanny/AW-Car/tree/907ad8453d1daeec1c89041b7ad95b2530b4f3f2) | `4bf8cfc0e1f3006fd5853bf47d00e8fd224d93b3803824639c80875ef06e6ac0` |

Checkout commit nguồn tương ứng khi cần dựng đúng phiên bản của từng board.
Thư mục `esp/brain` ở hai mốc giống nhau. Bản Brain đã nạp dùng `esp/shared`
và `esp/management` ở mốc Brain. Phép băm mã build đọc byte nguồn thô, nên
chuẩn hóa xuống dòng của Git có thể làm mã build khi dựng lại thay đổi.

Bản Motion đã qua 51 bài kiểm thử dashboard và 113 ca mô phỏng phản xạ.
Xem [luồng và cách kiểm tra phản xạ](../esp/motion/main/reflex/README.md).
Kết quả thử với VM ngắt chỉ kiểm lệnh và phản hồi FPGA trên bàn.

Khi build hoặc OTA từ checkout khác, chọn bộ khóa đã ghép với từng board
qua `AWCAR_KEY_DIR`. Xem [hướng dẫn OTA](ota-usage.md).
