# Review độc lập: Manual replay và epoch (16/12/2026)

Baseline: `990373dbf13b8d5ddc5f9543819abe45497293a1` (source firmware
tương ứng `8bd5894`). Worktree detached riêng
`build/lease_lab/epoch-review`; không tích hợp vào nhánh đang làm.
Kết quả dưới đây là host/Chromium, **không phải nghiệm thu trên Motion thật**.

## 1. Tái hiện độc lập với FIFO thật trên localhost

`python -B test/lease_lab/replay_review.py` chạy hai lần, cả hai đạt các
assert phản chứng và đối chứng. Lần đầu có callback Windows Proactor
connection-reset khi đóng socket, exit 0; lần hai không thấy callback.
Relay (8854) đứng giữa Chromium và server sa bàn (8855), giữ nguyên raw
frame, FIFO theo thứ tự nhận, nhả từng frame. Không chỉnh payload, không
sinh drive hoặc giả nhấn phím. Browser dùng dashboard gốc, trace event
trusted/non-repeat, WebSocket.send, Playwright wire, relay arrival/dispatch,
handler/enqueue/consume và PWM/ACK của cùng một Control C++.
Hai lượt nhấn W đều đã nhả trước drain; lượt nhấn thứ ba chỉ bắt đầu sau
drain. Không STOP/mode/clearance/takeover giữa gate và lượt nhấn mới.
Trace không tràn; mỗi drive cũ đi vào một batch đơn, tất cả queue age >500 ms.
Native source hash:
`7abfdf2a91b3a5ec07eaa40ffb4efa79abfa7bbfbb6e8899c6f5d17efda7f1e8`.

| Ca lần hai | Gen | Seq cũ | Queue age (us) | PWM sau consume | TX / ACK |
|---|---:|---:|---:|---|---|
| Plain, sau timeout | 3 | 2 | 720037 | [1210,1210] | 110 / 110 |
| Plain, sau neutral | 3 | 3 | 836468 | [1210,1210] | 120 / 120 |
| Avoid, sau lease expiry | 6 | 4 | 747218 | [0,0] | không có powered ACK |
| Avoid, sau neutral | 6 | 5 | 882822 | [1210,1210] | 245 / 245 |

Plain timeout sau 509000 us từ consume cuối; Avoid lease_expired sau
264000 us từ receipt cuối. Jitter host, không phải ngưỡng mới. Plain neutral
frame 7: handler 6707643842, zero + driver off + ACK zero 6707673567,
sau đó seq3 handler 6707674678, enqueue 6707674722, consume 6707689313,
PWM 6707705200, ACK 6707721179 (host monotonic us).
Avoid neutral frame 36: handler 6709543056, idle zero/ACK 6709558188,
seq5 handler 6709574315, enqueue 6709574350, consume 6709588056,
PWM 6709603095, ACK 6709619335. Không nhấn mới trong các khoảng này.
Lượt nhấn thật sau drain seq5 (Plain), seq7 (Avoid) đều chạy và nhả về zero.
Không trừ browser performance.now với host/sim_us; join bằng frame ID,
seq/gen và kiểm thứ tự trong từng miền đồng hồ.

Direct native `car_create(321)` không qua sa bàn: drive t100,
PWM [405,405] tại t101; timeout t600 zero, gen321; drive t700 có PWM
t701; neutral t750 zero; drive t800 PWM t801; fresh t900 PWM t901,
gen321 không đổi. Đây là đối chứng chống artifact riêng của fixture;
không phải chứng minh bug đã xảy ra trên board. ACK sa bàn xác nhận
TX trước, là tổng hợp, không đo điện. Không chạy FreeRTOS/HTTPD ESP,
Wi-Fi thật hoặc SPI vật lý.

Bằng chứng: `build/lease_lab/replay_review/{plain.json,avoid.json,summary.json,server.log}`
(tương đối worktree review). PASS là tái hiện đúng phản chứng, không có
nghĩa baseline đạt no-replay. `run_native.py` đã PASS 129 asserts/290 rows
trong cùng worktree; không chạy lại suite browser 61 hoặc sa bàn 82 cảnh
chỉ để lặp bằng chứng cũ.

## 2. Đối chiếu source và race consume

* `esp/shared/src/control.cpp:5-12,23-35,47-64`: clear_target không tăng
  generation; stop tăng generation, ép Manual; manual đặt deadline từ
  now lúc gọi, tick mới xét timeout. Không gọi stop toàn cục khi AI complete.
* `esp/motion/main/runtime.cpp:72-98,175-176,190-212,252-259`: mailbox
  có command_us/HoldBatch và kiểm generation khi consume, nhưng Plain
  dùng now; neutral hủy avoidance, ưu tiên zero, không tăng generation.
  Nhận/consume trước tick có thể ghi đè deadline hết hạn. Neutral cùng
  batch có thể xóa trạng thái trước tick, làm mất cạnh expiry. Race này
  không phụ thuộc server STATUS chậm.
* `esp/motion/main/reflex/front_avoidance.hpp:75-90,104-108`,
  `front_avoidance.cpp:9-30`: lease kiểm gap/age 250 ms, latch tới cancel.
  Neutral, chuyển sang plain hoặc các barrier hiện có gọi cancel.
  Chỉ giữ latch đến neutral không đủ ngăn một lượt cũ khác đứng sau neutral.
* `esp/motion/main/web.cpp:200-202,216-245,282-319`: stop/neutral không
  cần generation; drive thiếu generation lấy snapshot hiện tại (legacy).
  Owner socket kiểm trước đọc; timestamp sau full frame. Snapshot có thể
  cũ trong lúc Runtime xử lý; nhận handler thành công không phải consume.
  `runtime.cpp:295-330` publish sau TX; nên recheck live generation khi
  consume, không lấy generation từ snapshot cho frame thiếu hoặc gán lại
  generation mới cho frame cũ.
* `esp/motion/web/index.html:1311-1410,1733-1753,1811-1875,1879-1920`:
  browser đã xóa held khi status đổi gen; hiện mỗi drive lấy gen từ STATUS
  thay vì cố định theo lượt nhấn. Cần cấm restamp, xóa toàn bộ activeInputs,
  suspend keys/giữ pointer cũ không sinh lượt mới, xử lý response từ socket
  cũ. Tín hiệu key repeat/blur/reconnect không phải thao tác mới.

`python -B test/lease_lab/epoch_race.py`: 16 ca PASS. Dùng native Control
trực tiếp qua C API, thời gian server-clock ms inject. Guard Python là
mô hình admission test-only, không thay Control/Runtime. Kiểm liên tục
batch timestamps và tuổi cuối, dùng stop(ManualTimeout) của Control khi
expire để thử epoch; ưu tiên zero. Mô hình dùng deadline ngoài Control,
không thể gán deadline bên trong C API; không mang nguyên wrapper vào ESP.

| Race | Baseline/tick-only epoch | Receipt guard + epoch |
|---|---|---|
| last receipt t100, next receipt t599, consume t601 | chạy | chạy, gap499 hợp lệ |
| next receipt t600 hoặc t601, consume t601 trước tick | chạy (expiry bị che) | zero, gen41 từ gen40 |
| neutral + drive cùng batch tại t600, old drive t601 | zero rồi chạy lại | zero ngay, gen41, old drive reject |
| frame gen40 đã qua handler, timeout trước consume | cần recheck | reject |
| thiếu gen / owner cũ ngay sau timeout | legacy không đủ | reject |
| frame mới gen41 sau barrier | — | chạy |
| neutral đến muộn khi gen41 đang chạy | — | zero ngay, gen không quay lại |
| receipt t100 consume t599 | consume-origin có thể kéo dài | cutoff t600 zero |
| receipt t100 consume t600 | — | reject |

Race model millisecond của Plain, không thay kiểm us của Avoidance.
Không suy diễn một lần scheduler stall có thể đáp ứng đúng cutoff vật lý:
host chỉ xét tại tick; không nới watchdog hay ACK. Hai phản chứng tồn tại
ngay cả với guard: first press bị giữ trước handler khi chưa có hold nào
được nhận; ordinary neutral chưa có timeout rồi một drive cũ cùng epoch.
Không biết thời gian thật của input từ frame. Guard không phân biệt được
hai trường hợp này với nhấn mới nếu server receipt/current generation
giống nhau. Artifacts `build/lease_lab/epoch_race.json`.

## 3. Đề xuất phạm vi sửa để người dùng duyệt

Mục tiêu hẹp: không revive drive thuộc epoch đã hết hạn, kể cả qua neutral;
không đồng nhất với cam kết loại hết độ trễ mạng. Không nâng lease 250 ms,
Manual 500 ms, ACK 50 ms, watchdog 500 ms; không thay fail-open, ngưỡng
cảm biến, duty, AI timing hay UART/SPI format. Không dùng hold_ms làm clock
tin cậy và không trì hoãn zero để đợi token/STATUS.

1. Trong control owner (`runtime.cpp:175-259`, `control.cpp:29-53`),
   Plain cần deadline nhận hợp lệ theo server clock, preserve batch
   continuity như HoldBatch, kiểm gap và age trước admission để không
   ghi đè timeout. Không truyền timestamp quá khứ thay cho now vào
   manual/tick: now còn dùng link/startup/driver. Nếu thêm API deadline,
   tách deadline khỏi processing-now. Kiểm cả late parse/enqueue và neutral
   tại cutoff, chấp nhận conservative stop nếu không có receipt đã validate.
2. Chỉ đổi epoch một lần tại cạnh hết hạn thực (Plain hoặc Avoid), trước
   bất kỳ nonzero nào của lượt sau; không đổi mỗi tick/STATUS hay mỗi
   heartbeat. Avoid giữ latch hoặc hủy sau epoch tùy thiết kế, nhưng
   neutral không cấp lại quyền epoch cũ. Giữ reason/hold diagnostics;
   stop(ManualTimeout) trong test ép Manual và reset startup, không dùng
   nó mù quáng cho AI, ACK lost hoặc sự kiện khác. Cần xử lý event expiry
   trước neutral/mode/STOP làm che cạnh, tránh double bump không cần thiết.
   Không sửa chính sách ACK lost trong ticket này; nếu muốn cùng barrier
   phải review riêng các hành vi recovery.
3. Web (`web.cpp:216-245`) yêu cầu generation số nguyên đúng cho mọi
   nonzero Manual, kiểm owner; missing/stale reject, không fallback.
   Recheck generation ở Runtime ngay trước consume (có thể nhận trước
   publish), bỏ pending cũ theo identity/generation dưới mux, không xóa
   STOP/neutral pending hợp lệ. STOP/neutral của owner vẫn đi đường zero
   hiện có không chờ epoch; old socket không được chiếm lại quyền.
   Frame đang ở FIFO trước handler chỉ biết receipt sau khi đọc đầy đủ;
   không tin hold_ms hoặc so clock trình duyệt.
4. Dashboard (`index.html:1331-1410,1733-1753,1811-1875`) bind gen lúc
   bắt đầu thao tác, heartbeat/đổi hướng cùng hold không restamp khi gen
   đổi. Khi nhận gen mới, xóa held/activeInputs, khóa key đang giữ đến
   keyup, pointer cũ phải kết thúc; nhấn trước khi nhận gen mới không tự
   phát lại, cần nhấn thực sau khi STATUS mới. Late reject có thể gây
   false stop, an toàn hơn auto-retry. Không dùng retry/queue catch-up.
5. Compatibility: dashboard hiện đại có generation khi clearance_cm
   hợp lệ; dashboard cũ/third-party chỉ action/speed hoặc avoid_front
   không có gen sẽ không lái được. Cần cập nhật protocol example, client
   và contract đồng bộ trong PR được duyệt; không âm thầm fallback. Nếu
   vẫn phải hỗ trợ client cũ, không thể cam kết no-replay epoch cho client
   đó. Không đổi protocol nhị phân Brain/FPGA chỉ vì WS barrier.

Giải pháp mạnh hơn nếu yêu cầu cả first unseen press/ordinary neutral:
server-issued token/press handshake có hạn theo server clock, phát token
sau zero/epoch, client chỉ dùng token cho thao tác mới còn đang giữ, hủy
trên nhả/owner change, ràng buộc số thứ tự và deadline. Thêm round trip,
phức tạp với steer/multitouch, vẫn không thể xác nhận vật lý ngón tay từ
client không tin cậy, và không đưa neutral vượt FIFO có sẵn nếu transport
bị nghẽn. Không nên triển khai mặc định trong ticket nhỏ. Nếu giữ latch mà
không đổi epoch/token, delayed neutral xóa latch đã được chứng minh là
phản ví dụ. Không tăng timeout để che lỗi.

Nguồn gốc lease_expired thật trên board vẫn chưa được đồng bộ trace xác nhận;
lab này không chứng minh HTTPD là nguyên nhân vật lý. Cần đo đồng bộ receipt,
validate/enqueue/consume, send type/begin/end, generation/seq, PWM/ACK với
điều kiện an toàn và quyền riêng trước mọi test board.

## 4. Nguyên mẫu epoch qua browser thật (test-only)

`python -B test/lease_lab/epoch_browser.py` chạy Chromium thật, dashboard
gốc được thay thế chuỗi có kiểm tra **trong RAM** bởi `epoch_fixture.py`;
không sửa HTML trên đĩa. Relay FIFO hai socket localhost, sa bàn dùng
native Control/FrontAvoidance, tick/ACK host. EpochLab guard trước
admission và trước consume, dùng deadline server receipt, gọi native
stop(ManualTimeout) một lần, clear pending/avoidance; không thực thi Runtime
ESP hay HTTPD. Vì stop ở fixture cũng cancel avoidance, phase Idle/reason
ManualTimeout ở nhánh Avoid trong nguyên mẫu **không phải** contract
diagnostic đề xuất cho sản phẩm. Cần giữ lease_expired, sticky count,
expiry reason/seq/gen thật ở Runtime. Guard test-only đơn luồng không
chứng minh tính atomic của mux/FreeRTOS; recheck tại consume được kiểm
bằng race inject riêng, không tuyên bố đã xử lý scheduler thật.

Lần cuối 7 nhóm PASS, gồm 2 phản ví dụ dự kiến:

| Nhóm | Gen | Kết quả |
|---|---|---|
| Plain backlog | 3 → 4 | giữ khỏe 0,8 s; 506000 us từ receipt đến guard expiry; 2 drive cũ bị reject, 2 neutral cũ nhận; không PWM trước press mới |
| Avoid backlog | 7 → 8 | giữ khỏe 0,8 s; 258000 us; 2 drive cũ reject, 2 neutral cũ nhận; không PWM trước press mới |
| Held / STATUS / STOP / reconnect | 11 → 12 → 13 → 15 | W vẫn giữ, nhấn A không rearm, release rồi press mới chạy; STATUS lùi gen inject bị bỏ; STOP và reload về zero |
| Pointer Avoid | 18 → 19 | giữ chuột qua timeout, input khác không rearm; nhả/nhấn mới chạy |
| Counterexample trước cutoff | 22 | seq3 queue 126341 us; accepted receipt trước cutoff; deadline 11625000 → 11815000 us |
| Counterexample press đầu chưa đến server | 25 | seq1 queue 573024 us, chưa có deadline; nhận sau khi tay nhả vẫn chạy đến neutral |
| Raw WS owner/mode/consume race | 28 → 29 → 30 → 31 → 32 | takeover đóng socket cũ; stale/missing gen reject; AI native >500 ms không bị Manual timeout; STOP về Manual; pending seq803 bị reject khi gen đổi sau enqueue |

Hai ca backlog kiểm old/missing generation drive không gia hạn, không
làm gián đoạn hold mới hợp lệ. Neutral cùng owner nhận ngay dù thiếu/cũ
generation, speed=0 cũng đưa về zero trong Manual; AI vẫn tuân mode policy
cũ (neutral Manual không cắt AI, STOP cắt mọi mode). Native zero tại handler,
ACK mô hình cần tick sau. Nếu neutral cũ tới lúc một lượt *mới* thực sự đang
giữ, zero thắng; heartbeat hợp lệ mới sau đó có thể chạy lại. Không được
hiểu là neutral bị trì hoãn hoặc epoch cũ revive. Đây là tradeoff khả dụng;
nếu yêu cầu mỗi neutral cũng hủy mọi quyền tiếp theo, cần epoch/token mới
sau từng release và thêm round trip, xem mục 3.

Browser gắn gen lúc press, khóa phím/pointer cũ tới release khi gen đổi;
late stale-generation response không restamp/retry và không xóa một lượt
mới chỉ vì response thuộc frame cũ, STATUS mới là nguồn gen. Nếu STATUS
chậm thì frame cũ vẫn bị reject tại server; có thể mất một lần nhấn thật,
phải nhấn lại. STATUS lùi được inject cố ý để thử guard, không giả định TCP
đảo thứ tự bình thường. Modular generation compare chỉ trong cùng socket,
giả định bước tăng <2^31; không dùng để xác thực owner hoặc nhận boot mới.

`python -B test/lease_lab/epoch_browser_edges.py`: 3 nhóm UI thật độc lập
(port 8860/8861), PASS:
- giữ chuột Plain qua expiry 3→4, phím khác không rearm, mouseup rồi
  mousedown mới chạy và release zero (bổ sung cho pointer Avoid);
- giữ W, mở settings, click AI rồi Manual 7→8→9; key repeat/A không
  rearm; keyup rồi press mới chạy;
- hai trang dashboard thật trực tiếp server (không relay che close code),
  takeover 12→13, trang cũ nhận controller_replaced, không gửi drive được
  ngay cả khi chưa keyup; trang mới nhấn thật chạy, nhả zero. Blur/focus có
  thể cũng kích hoạt stop; raw WS case ở trên tách riêng owner transition.

Artifacts `build/lease_lab/epoch_browser/` và
`build/lease_lab/epoch_browser_edges/`, summary + trace từng ca.
Windows Proactor báo callback connection-reset lúc đóng context một số
lần, không ảnh hưởng assertion hoặc exit 0; chưa coi là lỗi ESP.
Không thử thiết bị điện thoại thật/touch OS, RF, motor hay độ trễ điện.
Chưa test prototype full sensor/ACK matrix; production giữ nguyên,
không được coi epoch wrapper là bản vá hoàn chỉnh. Fixture speed=0 được
chuyển sang neutral trực tiếp; production cần giữ validate action/mode/
owner đúng protocol trước nhánh zero, không mở đường cho socket cũ.

## 5. Cổng review và phạm vi commit

- `python -B test/lease_lab/replay_review.py` 2 lần PASS (counterexample).
- `python -B test/lease_lab/run_native.py` PASS 129 asserts / 290 rows.
- `python -B test/lease_lab/epoch_race.py` PASS 16 ca, gồm phản ví dụ.
- `python -B test/lease_lab/epoch_browser.py` lần cuối PASS 7 nhóm,
  gồm 2 phản ví dụ; `epoch_browser_edges.py` PASS 3 nhóm.
- `python -B utils/check_repo.py` PASS; unit discover chuẩn trước commit:
  62 tests, 61 pass, 1 browser opt-in skip; 135771 native assertions,
  127 Brain context checks và throttle/envelope PASS. Chạy unit theo
  AGENTS/pre-commit, không lặp suite 61 browser hay 82 vehicle đã đạt.
- Không build lại firmware/RTL/Gowin ở vòng review này: không đổi source
  production, các build/RTL đã PASS ở vòng lab trước; không tuyên bố
  artifact binary mới hoặc đã flash. Chỉ review code test/docs.

Kết luận: **xác nhận lỗi replay trong baseline mô hình end-to-end và
native Control độc lập; epoch + server receipt + consume recheck +
fresh press gate xử lý nhóm post-expiry đã tái hiện trong nguyên mẫu,
không xử lý mọi FIFO delay**. Đề xuất hẹp ở mục 3 để điều phối/người dùng
duyệt; không tự sửa sản phẩm. Nguồn gốc sự kiện lease_expired ngoài thực
địa chưa được xác nhận.
