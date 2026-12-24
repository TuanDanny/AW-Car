# API giọng nói cho Brain

V2 chỉ bật grammar có tham số và xác nhận khi firmware gửi `X-Brain-Voice-Version: 2` cùng `X-Brain-Request: voice-<số>`. Phản hồi gắn lại cùng mã ở header. Firmware cũ vẫn nhận các trường `heard`, `reply`, `action` và `speed_mode`.

Brain gửi WAV khi người dùng kết thúc lượt nghe bằng lần bấm tiếp theo. Hai endpoint chính đều yêu cầu `Authorization: Bearer <device-token>`.

- `/api/voice-turn` kiểm tra WAV và nhận dạng tiếng Việt qua Groq Whisper Large V3. Lệnh đầy đủ và đủ tin cậy được bộ mẫu trả về trực tiếp. Câu hỏi đáp có thể gọi GPT, và kết quả GPT chỉ dùng làm văn bản phản hồi. Khi không cấu hình Groq, các nhánh OpenRouter và Gemini phục vụ hỏi đáp.
- `/api/speak` nhận văn bản và trả PCM16 mono 22.050 Hz. Endpoint thử Piper tiếng Việt rồi dùng eSpeak dự phòng. `/api/neural` là đường Piper.
- `/api/gemini-token` phục vụ đường Gemini Live cũ. Firmware PTT dùng URL cấu hình có đuôi này để suy ra các đường `/api/voice-turn` và `/api/speak`.

Bản thử nghiệm hỗ trợ câu “tăng âm lượng” và “giảm âm lượng”, cùng thời gian di chuyển 100–10000 ms. Parser chỉ nhận câu rõ ràng, không bảo đảm nhận đúng mọi cách nói. Cần cập nhật Motion hỗ trợ thời gian mới trước khi thử trên xe.

## Cấu hình và kiểm thử

Firmware mang tối đa năm cặp hỏi đáp trong header Base64, tổng tối đa 2.800 byte. API giải mã để bổ sung ngữ cảnh cho phần hỏi đáp. Không lưu lịch sử trong biến toàn cục của hàm Vercel. Quyền điều khiển và ý định đang chờ nằm riêng ở firmware.

Piper dùng URL triển khai do Vercel cung cấp hoặc `BRAIN_NEURAL_ORIGIN` của môi trường hiện tại. Biến này phải là HTTPS tin cậy do người quản trị đặt. Cache trong một worker chỉ giữ mẫu PCM của vài câu cố định, tối đa 384 KiB. Khi không truy cập được Piper, endpoint dùng eSpeak.

Đặt Root Directory của dự án Vercel V2 riêng là `esp/brain/cloud`. Giữ `BRAIN_DEVICE_TOKEN`, `GROQ_API_KEY` và khóa dự phòng `OPENROUTER_API_KEY`, `GEMINI_API_KEY` ở môi trường cloud. Firmware chỉ có token thiết bị khớp với `BRAIN_DEVICE_TOKEN`. Giữ riêng file cấu hình firmware và bản bin của thiết bị. Không đổi project production V1 khi thử.

```sh
npm install
node --test test/voice-turn.test.ts test/intent-v2.test.mjs test/speak-v2.test.mjs test/acceptance-transcripts.test.mjs test/parameters-regression.test.mjs
node test/tts-espeak.mjs
node test/wav-fixtures.mjs test/recordings
node --expose-gc test/bench-voice.mjs
```

Dùng Node 24 theo `package.json`; cài dependency trước khi chạy test tổng hợp giọng eSpeak. Bài `voice-motion-e2e.mjs` cần đường dẫn simulator được build từ `esp/brain/test/motion_sim.cpp` và shared code AW-Car; xem hướng dẫn bàn giao. Test host không thay thế thử trên xe.

`test/ptt-corpus.tsv` liệt kê câu và lệnh kỳ vọng cho bộ WAV thu thật. Chạy trình tạo fixture cho im lặng, nhiễu, DC và tone. Lưu bản thu theo tên trong bảng rồi dùng `test/asr-ab.py --model <model-cục-bộ> --manifest test/ptt-corpus.tsv <các-file-wav>` để so tín hiệu và đếm lỗi chép theo tiếng. Bài này chạy ASR offline. Benchmark API mock cũng nhận danh sách WAV làm đầu vào.
