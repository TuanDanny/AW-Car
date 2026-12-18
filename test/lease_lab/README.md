# Lease lab — môi trường kiểm chứng lệnh giữ

[Thiết kế xử lý lệnh cũ trên nền hiện tại](../../docs/manual-old-command-design.md)
ghi các rào chắn đề xuất, phép thử lại và giới hạn trước khi thay firmware.

Chỉ chạy localhost và native C++; không dùng board, VM, COM, JTAG, OTA hay
firmware nạp thật. Mục tiêu là kiểm chứng từng giả thuyết, không tự sửa
deadline sản phẩm. Xem [hồ sơ điều tra trước](../../docs/hold-lease-review.md).

## Cấu trúc và cách chạy

Từ gốc repository, dùng Python 3, compiler C++17 (`CXX` nếu cần),
aiohttp và Playwright Chromium đã có cho các bộ test hiện hữu.

Hai harness tự chạy độc lập từ gốc repo:

```powershell
python -B test/lease_lab/run_native.py
python -B test/lease_lab/run_browser.py
```

Native dùng compiler discovery có sẵn, biên 249999/250000/250001 us,
HoldBatch so với scalar, ACK mất độc lập, lịch nhận trước hạn nhưng enqueue
sau hạn và Manual 500 ms. Xuất `build/lease_lab/lease_lab_timeline.csv` và
`.json`. Các biến thể oracle/receive-origin chỉ là đối chứng test, không
phải bản sửa đã an toàn để đưa vào firmware.

Browser relay tự mở cặp cổng loopback 8848/8849 (hoặc cặp trống khác),
dùng dashboard và sa bàn thật, chạy suite 82 cảnh rồi tiêm delay riêng
cho response `result` và `status`. FIFO giữ thứ tự; chặn dispatch mô phỏng
server task đồng bộ, không chạy ESP-IDF HTTPD. Có thể chạy nhanh với
`--skip-existing-suite`. Relay chỉ chuyển các loại lệnh thử nghiệm, không
chuyển Wi-Fi. Trace và summary nằm trong `build/lease_lab/browser_transport/`.
Runner chỉ dừng server của chính nó.

```powershell
python utils/build_host.py
python utils/front_avoidance_sim.py --output build/lease-lab-reflex
python test/vehicle_sim/server.py --port 8852
```

Terminal khác (chỉ dùng server riêng vừa mở, không dùng server của người khác):

```powershell
python test/vehicle_sim/check_lab.py --url http://127.0.0.1:8852 --output build/lease-lab-vehicle
python test/lease_lab/analyze_vehicle.py build/lease-lab-vehicle/hidden_fifo_lease_no_replay.trace.json
python -B test/lease_lab/manual_backlog.py --url http://127.0.0.1:8852 --output build/lease_lab/manual_backlog
```

`manual_backlog.py` chủ động giữ mọi frame dưới WebSocket.send, chờ timeout,
nhả rồi xả FIFO. Manual thuần tái hiện PWM khác 0 do drive cũ; bật Né tránh
không revive hold đã latch trong cùng phép thử. Cả hai cho phép lượt nhấn
mới sau neutral. Đây là ca phản chứng có assert kết quả dự kiến, không phải
nghiệm thu no-replay của Manual thuần; chỉ chạy vào server thử nghiệm riêng.

Dashboard browser riêng:

```powershell
python utils/simulator.py --port 8853
# Terminal khác:
python test/browser/test_dashboard.py --port 8853 --lease-trace --output build/lease-lab-browser
```

Có thể dùng `--only test_13` (reload), `test_12` (takeover), `test_19`/
`test_20` (backpressure), `test_53` (timer stall), `test_61` (đa chạm
Cài đặt). Dừng đúng server của mình bằng Ctrl+C. Nếu cổng đã bận, chọn cổng
khác và sửa URL tương ứng; không chiếm 8837/8842/8843.

## Cách đọc trace

Sa bàn lưu một CSV và một `*.trace.json` cho mỗi cảnh. Trace bao gồm:

- Browser: input pointer/phím, focus/visibility, `ws_send_returned`,
  hold_seq, generation, client_ms, bufferedAmount, và trace chẩn đoán sẵn
  có của dashboard. Không lưu password hoặc nội dung ô nhập.
- Simulator: `handler` (sau JSON parse ở host), `enqueue` cùng seq và
  received_us, `drop`/`rejected`/`discard_pending`, `consume_decide`
  với danh sách batch, tick_us, pha, duty, driver, ACK/seq và TX seq.
  `control_event` ghi STOP/mode/disconnect/maintenance. Trace có giới hạn,
  fail nếu tràn; không coi thiếu event là tự động mất gói.
- Browser suite riêng: `--lease-trace` xuất input/WS/STATUS quan sát được
  qua các document và socket; lưu document_clock, socket ID và host_us.
  Suite này không mô hình đầy đủ FrontAvoidance; phần đó dùng sa bàn.

`analyze_vehicle.py` ghép generation/hold_seq, tính gap trong từng miền
đồng hồ và receipt-to-decision trong cùng clock mô phỏng. Không trừ
performance.now() với host/ESP timer. Không coi seq là ID của một lượt giữ:
cần đọc input và lastEnd để phân biệt lượt nhấn. Gói chỉ có ở một phía có
thể do bị drop/reject, neutral/STOP hủy pending hoặc ranh giới chụp trace.
ACK trong tick là phản hồi cho TX trước; không phải ACK của lệnh browser.
Phép thử đóng trang chụp browser ngay trước close, nên có thể thiếu send
cuối khi server vẫn thấy gói đó. Trace reload/đổi tab ở browser suite dùng
console event best-effort, không cam kết nhận mọi event trong lúc unload.

## Ranh giới mô hình

HTML/JS dashboard, Control, FrontAvoidance, HoldBatch, guard_sample và
recovery dùng code thật. Native fixture dùng host scheduler, không chạy
ESP-IDF Runtime hay HTTPD; các tick mô hình gộp receive/consume khác
firmware ở một số ranh giới. SPI ACK là tổng hợp khung trước, PWM/driver là
lệnh điện tử mô hình. Thân xe, gyro, khoảng cách và chuyển động chưa hiệu
chuẩn. Không tính quãng dừng vật lý từ zero. Fail-open không đổi, một hazard
va chạm dự kiến vẫn được giữ làm phản chứng.

Trace hiện có là công cụ khoanh vùng và hồi quy, không phải bằng chứng
nguồn gốc sự kiện thật. Không nới 250/500 ms, ACK 50 ms, FPGA watchdog hoặc
thay chính sách cảm biến để đạt test.

Kết quả và đề xuất review ngày 15/12/2026:
[Điều tra tiếp trên 8bd5894](../../docs/hold-lease-review.md#lease-lab-ngày-15122026-trên-8bd5894).

## Review độc lập epoch (16/12/2026)

Chỉ chạy trong worktree review riêng, localhost; các file sau chỉ dùng để test.
Không thay firmware hoặc dashboard sản phẩm. Xem kết quả, phản chứng,
đánh đổi và phạm vi đề xuất trong [Manual epoch review](../../docs/manual-epoch-review.md).

```powershell
python -B test/lease_lab/replay_review.py
python -B test/lease_lab/epoch_race.py
python -B test/lease_lab/epoch_browser.py
python -B test/lease_lab/epoch_browser_edges.py
```

Replay dùng FIFO thật trên loopback và Control/FrontAvoidance native, không
sửa frame. Epoch browser dùng guard server-clock và HTML biến đổi chỉ trong
RAM; các phản chứng trước cutoff/first press là kết quả mong đợi.
Mỗi runner tự quản lý server của mình, kiểm tra cổng trống và chỉ ghi vào build/.
Kết quả host không phải nghiệm thu Motion/HTTPD.

## Server-clock freshness prototype (review only)

See [manual freshness review](../../docs/manual-freshness-review.md) for the
19 focused cases, paired baseline counterexamples, 24 seeded measurements,
counter boundaries, availability failures and untested hardware limits.
Run from the isolated review worktree:

```powershell
python -B test/lease_lab/freshness_browser.py 150
python -B test/lease_lab/freshness_sweep.py
python -B test/lease_lab/freshness_wrap.py
```

These are test-only fixtures. Do not deploy their in-memory dashboard changes.

## Priority zero-only lane (review only)

Run `python -B test/lease_lab/priority_browser.py` in the isolated review
worktree. The runner compares baseline, TTL150 and a separate HTTP zero
lane using real Chromium and native Control. See the
[priority zero review](../../docs/manual-priority-zero-review.md) for the
35-case evidence, expected counterexamples and common-outage limits.
This is logical FIFO separation, not independent Wi-Fi or hardware safety.


## Rolling grants and deterministic transport comparison (review only)

See [rolling review](../../docs/manual-rolling-review.md) for live-read
blocker, full comparison, measured counterexamples, model limits and
proposed diagnostic budget. Run only in the isolated review checkout:

```powershell
python -B test/lease_lab/rolling_browser.py
python -B test/lease_lab/rolling_browser.py stream
python -B test/lease_lab/rolling_ui_edges.py
python -B test/lease_lab/transport_policy_sweep.py
```

Rolling uses real Chromium and native C++ on loopback; transport policy
sweep uses deterministic inputs/clock/network and native C++ output only.
Neither is actual ESP HTTPD/RF/FPGA or a physical braking test. Evidence
in build/lease_lab/{rolling_grants,rolling_ui,transport_policy}/.
Counterexample assertions demonstrate hazards, not a safety certification.
