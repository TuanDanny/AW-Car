# Bàn giao Brain tiếng Việt V2 — ứng viên chờ review

**Thao tác nghe mới, chưa nghiệm thu phần cứng:** nút nói LAB/BOOT CAR hoặc nút Nghe của Web hiện tại bấm một lần để nghe, bấm lần nữa để kết thúc; nút Dừng trên Web luôn yêu cầu kết thúc. Chỉ trên V2, Brain diễn giải `Listen(true)` thành chuyển trạng thái thay vì yêu cầu bắt đầu idempotent; `Listen(false)` vẫn là dừng tường minh. Client khác gửi lặp `true` có thể kết thúc lượt nghe, cần kiểm tra khi tích hợp. Frontend Motion và định dạng UART không đổi. Lượt thu giới hạn 8 giây. Bằng chứng LAB dưới đây thuộc phiên bản trước thay đổi thao tác nút, không chứng minh phiên bản này đã thử trên xe.

**Cập nhật thử nghiệm:** Brain V2 đặt ga mặc định 15% (duty mục tiêu 69%),
không đồng bộ giá trị thanh ga Web. Nút nghe UART có cửa sổ chống lặp 300 ms,
lọc sequence trùng/cũ và đòi MotionState mới trong 1 giây; nút Dừng luôn được
chấp nhận. Lệnh lặp mang sequence mới sau 300 ms hoặc gói cũ sau một lần reset
không thể phân biệt tuyệt đối với thao tác mới nếu frontend và wire không mang
ID/epoch riêng. Các sửa đổi này chưa được nạp hay nghiệm thu trên xe.

**Cập nhật kiểm tra ASR:** cùng năm WAV có nhãn được gửi tới hai Preview V2 cũ và Preview hiện tại; cả ba cho cùng bản chép và quyết định ở cả năm mẫu. Hai mẫu lệnh bị chép sai và giữ `none`; một mẫu phủ định giữ `none`. Đây là phép so sánh cloud trên đầu vào giống nhau, không xác minh đầy đủ pipeline thu âm firmware cũ. Trên LAB có thêm phép thử im lặng, câu hỏi và mơ hồ không sinh lệnh chạy; một lượt nói “hủy đi” bị chép sai nên chưa chứng minh được hủy ý định bằng giọng thật. Người dùng xác nhận loa rõ, đủ lớn và ngắt được khi nhấn nút; log ghi nhận ngắt và câu phủ định theo sau không sinh lệnh chạy. Chưa đủ mẫu để kết luận độ chính xác tổng quát. Source cloud ứng viên đã bỏ hai nhánh xử lý riêng transcript mơ hồ; Preview LAB ứng viên đã được cập nhật theo source này. Không áp dụng prompt thí nghiệm.

**Trạng thái Integration Candidate:** Preview LAB mới được triển khai từ source cloud ứng viên và firmware LAB được build/nạp để trỏ tới Preview đó; bản CAR chỉ build tham chiếu. Cùng 5 WAV cho kết quả như trước. Trên LAB, “de lại” được chọn `backward`; “tiến quẹo phải” có lượt chép nhầm thành “tiếng quẹo phải” và giữ `none`; “đừng quẹo phải” giữ `none`; “dừng lại” chọn `stop`. “Hủy đi” có lượt bị chép thành “hỏi ý đi”, vì vậy không công nhận hủy bằng giọng thật đã đạt. Đây không phải nghiệm thu trên xe hay V2 Stable.

Người dùng xác nhận loa rõ, đủ lớn và ngắt được trên firmware ứng viên; log ghi playback bị hủy và lượt tiếp theo không tạo lệnh chạy. Ở lượt sau ngắt, “đừng quẹo phải” bị chép thành câu khác, do đó không coi đây là kiểm thử thành công về độ chính xác ASR. Không có Motion trên LAB nên STOP và chặn chuyển động trên xe chưa được đo vật lý.

## Trạng thái và phạm vi

Ứng viên phục vụ board Brain ESP32-S3 độc lập; không thay đổi Motion/FPGA. Chưa xác định bản Brain Xiaozhi hoặc Motion thực tế đang chạy trên xe. CAR dưới đây chỉ tham chiếu source AW-Car `8b581edcf93ed6ef2ff0c2d12a6016d6f9a4c406` và PCB V4 candidate; build không chứng minh tương thích board đã lắp. Chỉ người phụ trách xe đánh giá và triển khai sau khi có rollback đã xác minh. Nhánh, commit và URL sẽ được bổ sung sau khi qua kiểm tra và được phép push.

Luồng: PTT → thu mic → HTTPS `/api/voice-turn` → Whisper → grammar/safety → phản hồi OLED và `/api/speak`; chỉ khi Motion AI còn mới, generation đúng và yêu cầu đủ rõ, Brain mới có thể gửi UART. LLM chỉ cung cấp văn bản, không có quyền cấp lệnh lái. Lệnh chờ xác nhận có thời hạn, bị hủy khi đổi session/mode hoặc mất điều kiện. Độc lập không có Motion thì không gửi MOVE.

## Pinout và phần cứng

| Chức năng | LAB GPIO | CAR tham chiếu GPIO |
| --- | ---: | ---: |
| INMP441 WS / SCK / SD | 4 / 5 / 6 | 4 / 5 / 6 |
| MAX98357A DIN / BCLK / LRC | 7 / 12 / 9 | 7 / 15 / 16 |
| OLED SDA / SCL | 1 / 2 | 41 / 42 |
| PTT | 8 | 0 / BOOT |
| UART Brain TX / RX | 10 / 11 | 17 / 18 |
| LED tích hợp | 48 | 48 |

Mic 16 kHz; I²S loa 48 kHz; UART 460800 8N1. LAB flash 4 MiB, quad PSRAM 80 MHz, app factory tại `0x10000`. CAR source tham chiếu flash 16 MiB, octal PSRAM 80 MHz, OTA0 tại `0x20000`, OTA1 `0x410000`, assets `0x800000`. Kiểm tra dung lượng thật, USB/boot, nguồn, cực tính dây và GPIO0 trước làm việc trên CAR. PCB lưu sau schematic, nên cần đối chiếu thực tế và đo thông mạch. Dùng nguồn đáp ứng cả S3, Wi-Fi và ampli; không kết luận nguồn tốt chỉ từ một lượt chạy.

## Build và cấu hình riêng

ESP-IDF 6.1, target ESP32-S3. Lệnh dưới đây là mẫu: tạo cấu hình, thư mục build và danh tính quản trị **riêng, nằm ngoài Git**. Firmware chứa token/khóa và không được đưa lên Git. Thiết bị thật phải dùng đúng danh tính quản trị của nó, không tái sử dụng khóa LAB cho CAR.

```powershell
# Mở PowerShell đã nạp ESP-IDF. Thay các đường dẫn bằng đường dẫn local.
$privateConfig = 'C:/private/brain-lab-sdkconfig'
$privateKeys = 'C:/private/brain-lab-management-keys'
$privateStage = 'C:/private/brain-lab-stage'
idf.py -C esp/brain -B build-profiles-lab -D "SDKCONFIG=$privateConfig" `
  -D SIMPLE_BRAIN_BOARD=LAB -D "SIMPLE_MGMT_KEY_DIR=$privateKeys" `
  -D "SIMPLE_BRAIN_STAGE_CONFIG_DIR=$privateStage" build

$carConfig = 'C:/private/brain-car-sdkconfig'
$carKeys = 'C:/private/brain-car-management-keys'
idf.py -C esp/brain -B build-profiles-car -D "SDKCONFIG=$carConfig" `
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.car-reference.defaults' `
  -D SIMPLE_BRAIN_BOARD=CAR_REFERENCE -D "SIMPLE_MGMT_KEY_DIR=$carKeys" build
```

Mặc định LAB; `CAR_REFERENCE` bắt buộc sdkconfig flash 16 MiB, PSRAM octal và `partitions.car-reference.csv`. Không dùng lại sdkconfig LAB cho CAR. Không dùng khóa quản trị LAB cho CAR. Công cụ USB giả lập ngắt Wi-Fi chỉ bật bằng `SIMPLE_BRAIN_BENCH_WIFI_FAULT=ON` trong LAB; CMake từ chối bật ở CAR. Tắt tùy chọn này trong build bàn giao thực tế.

Với LAB cần SoftAP, đặt `CONFIG_BRAIN_SOFTAP_PASSWORD` trong sdkconfig local theo `esp/brain/sdkconfig.lab.example`; không commit giá trị. Nếu trống hoặc sai độ dài 8–63 byte, SoftAP và monitor local bị tắt, STA vẫn dùng được. Monitor chỉ tiếp nhận request đến IP của AP Brain, không phục vụ request đến IP STA. Có thể dùng mạng STA đã cấu hình qua cơ chế Wi-Fi hiện có; không đưa mật khẩu vào log hoặc issue.

Cloud là `esp/brain/cloud` trên môi trường Vercel riêng. Xem `.env.example`: thiết lập các biến bí mật phía nhà cung cấp, dùng token thiết bị riêng và không ghi Groq key vào firmware. Tạo header staging qua `prepare_stage_header.py`, cung cấp URL HTTPS và `--expected-host` trùng chính xác host được tin cậy, token bằng file local. Không đưa file header, sdkconfig, log hoặc output build lên Git. Không thay production V1 khi kiểm thử.

## UART và ga

`AiMove` = generation:u32, action:u8, speed:u8, duration_ms:u16. `speed` là duty mục tiêu 0–100, không phải tốc độ đo. Brain đổi ga 0 → 0; ga 1–100 → `64 + ((ga-1)*36+49)/99` bằng chia nguyên. Ví dụ ga 20 → 71% duty. Motion đổi duty thành tick `(duty*1350+50)/100` cho bánh chạy thẳng, có thể thêm đề-pa; FPGA phát PWM từ tick. Không áp dụng lại công thức ga ở Motion. Source cũ dùng dải 45–100; cần xác nhận phiên bản Motion và hiệu chuẩn của xe trước dùng.

Bản thử nghiệm: PTT và MCP mặc định 3 giây; thời lượng chỉ định hợp lệ 100–10000 ms. Motion phải chạy bản hỗ trợ giới hạn mới trước khi Brain gửi trên 3 giây. STOP ưu tiên, đổi generation và về Manual. Tài liệu giao thức AW-Car và code thực tế là nguồn kiểm tra trước tích hợp; dữ liệu cũ hoặc không đủ điều kiện phải giữ xe đứng yên.

Đối với ý định chờ xác nhận, Brain xóa pending khi hủy, STOP, mất phiên/mạng hoặc thay generation/mode. Khi xét sử dụng, dữ liệu Motion quá 500 ms hoặc ý định quá 15 giây không hợp lệ; lệnh đã dùng không thể dùng lại. Khi nhận STOP, Brain xóa pending và hàng đợi MOVE rồi ưu tiên gửi STOP. Đây là hành vi source và host test, chưa chứng minh STOP vật lý trên xe. Không dựa vào tiếng nói làm đường dừng duy nhất; người tích hợp phải xác minh cơ chế dừng độc lập và fail-safe của Motion/FPGA trên phần cứng thật. Whisper có thể chép nhầm thành một lệnh hợp lệ, vì vậy parser không thể bảo đảm loại bỏ mọi lệnh sai.

## Bằng chứng và giới hạn

Host: grammar 56 câu viết tay, 33 holdout, 4.800 dương/33.600 phản chứng; mô phỏng 22 API → UART với mã Motion main; 150 ca pending/memory; stress DSP 20/50/100 và 1.000 lượt API mock. Không coi mock là độ chính xác giọng thật.

LAB: người dùng xác nhận loa rõ, đủ lớn và ngắt được; log ghi hủy playback rồi nhận câu phủ định và không phát lệnh chạy. Đã mô phỏng mất Wi-Fi ở nghe, upload và sau xếp phát; có reconnect ở các lượt đã ghi. Đã thử SoftAP sau tách mật khẩu: người dùng mở được trang và thấy cập nhật; yêu cầu `/api/status` qua STA nhận 403. Theo dõi 30 phút có 11 lượt thu, không thấy panic/brownout/reset; đây không phải 30 phút tải liên tục. Năm WAV đã gửi qua ba Preview V2 cũ/mới và Preview ứng viên: cùng transcript/action, hai trong bốn mẫu lệnh dương bị chép sai và không chạy; mẫu phủ định không chạy. Có lần im lặng bị Whisper bịa câu và “hủy đi” bị nghe sai. Parser không sửa transcript sai bằng alias riêng; còn thiếu corpus giọng thật đa dạng và bài hủy có pending trên hệ xe. Panic `IllegalInstruction` cũ thiếu backtrace, chưa tìm được nguyên nhân. Cần review độc lập ASR, nguồn, recovery lặp lại và tham số UART trên phần cứng CAR.

Quét bảo mật lịch sử AW-Car bằng Gitleaks có hai cảnh báo cùng giá trị trong hai bản dịch của một ví dụ tài liệu cũ tại commit `e781c6bc70cb995c2f4cc00a80d2b529b3066612`. Chưa xác minh đó có từng là credential thật. Người phụ trách repo cần kiểm tra và quyết định biện pháp phù hợp; không tự sửa lịch sử hay thay khóa đang chạy. Các khóa và binary LAB giữ local, không nằm trong source bàn giao.

## Tích hợp và rollback — do người phụ trách AW-Car quyết định

1. Đọc build ID, hash app/ELF, flash/PSRAM, partition, boot/OTA và cấu hình của Brain CAR cùng Motion đang chạy; xác minh source/contract thực sự, không giả định main khớp xe.
2. Kiểm tra chế độ mã hóa flash/secure boot, lưu bản sao kín có hash của firmware, bootloader, partition, assets, NVS và cấu hình theo khả năng thiết bị; NVS có thể chứa secret. Kiểm tra phương án và công cụ phục hồi trước khi ghi. OTA rollback không chứng minh khôi phục được toàn bộ hệ thống. Nếu chưa thể sao lưu/khôi phục, giữ nguyên Xiaozhi.
3. Đối chiếu pin, nguồn, GA/duty, 10 action, generation, CRC, STOP, timeout, telemetry và sensor safety; test mock/host, sau đó kết nối phần cứng theo kế hoạch người phụ trách. Không kết luận xe an toàn chỉ vì ACK. Không thử motor khi chưa có phê duyệt riêng.
4. Review độc lập source, quyền truy cập, ảnh hưởng thiết bị, các cảnh báo bảo mật và test còn thiếu. Chỉ người phụ trách nghiệm thu thực tế mới công nhận Stable.
