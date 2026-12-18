# Manual lease / rolling grant review (2026-12-16)

Base `ae9a9458323f22857136253850713a04823dc73d`, after
`990373d -> 84f6d27 -> e0e1ca6 -> ae9a945`. Test-only, isolated detached
worktree `build/lease_lab/epoch-review`. No product firmware/HTML, FPGA,
root worktree or user sensor README changes. No board operation, VM power,
serial, driving socket, OTA, flash, push or merge. Earlier successful full
browser/vehicle suites are reused as evidence, not rerun indiscriminately.

## Live observation and unresolved cause

Read-only attempt by the worker from original root:
`python -B utils/awcarctl.py info motion` failed name resolution
(getaddrinfo 11001). Host was on a 10.9.1.x Wi-Fi network, not the car AP;
no verified current Motion STA address. No scan, ownership-taking WebSocket,
or retry against an unverified IP. No new live build/boot, hold, WS, UART,
SPI counters or logs obtained. Do not claim the board is powered off.

The supplied earlier snapshot in [hold lease review](hold-lease-review.md)
reported build simplev1-6d905bb97d4f, 19 expiries since that boot, recent gap
250321 us, WS maximum send near 1.995 s. These are historical supplied
observations, not a new sample or necessarily the same event. Other earlier
boots have different values and cannot be combined. No matched physical
hold/release, WS frame type or send interval for that expiry.

Source-based plausible contributors:
- `esp/motion/main/web.cpp:32-49,51-138,301-319,338-339`: sync frame
  send, JSON status/result, receive timestamp after complete frame,
  HTTPD core0/prio4, send wait 1 s/receive wait 2 s. The aggregate maximum
  is not a per-event record and omits JSON generation/other waiting.
  Response sends may block reading an already queued drive.
- `runtime.cpp:72-98,175-212,228-264`: pending batch and owner snapshot,
  race full receipt before deadline vs validated enqueue after snapshot;
  plain Manual deadline currently starts at consume. Cannot assume
  receipt continuity solely from a client send or seq gap.
- `front_avoidance.hpp:74-104` / `front_avoidance.cpp:9-30`: native
  ReceiveGap/ReceiveAge/InvalidTimestamp, separate ACK latch; no need to
  change sensor threshold to explain transport-induced expiry.
- `network_manager.cpp:48-101`: management snapshot contains aggregate
  hold/ws/SPI diagnostics when buffer permits, not all causal events.

Existing native and browser FIFO labs establish counterexamples on real
Control/FrontAvoidance, not the cause of a particular ESP event. A server
cannot infer an unreceived physical release, whether a client clock or
a grant is present. Motion may not know about browser scheduling stalls.

## Candidate and comparison method

Keep server epoch/owner/seq validation; zero/STOP immediate at receipt;
no auto-resume from invalidated generation, require a new physical
press after release. Keep avoidance lease 250 ms, plain Manual 500 ms,
avoidance ACK 50 ms and FPGA watchdog 500 ms; plain link policy remains
its existing 500 ms, not a newly imposed 50 ms stop. All deadlines in
this experiment are server-clock. No grant issuance alone renews output.

Rolling test-only server grants: 200 ms admission TTL; output permission
ends at grant issue + 250/500 ms, never receive + full lease. Nonzero
drive echoes latest token, generation, monotonic seq and hold ID;
reject stale owner/generation, older grant, duplicate/reorder, expired
at receipt or consume. Grant is scoped to owner session and generation;
reusable within its fixed lifetime with increasing seq, unlike one-use
challenge; no claim against arbitrary hostile clients. Neutral rotates
epoch even while idle, STOP remains unconditional for owner; exact
duplicate zero copies dedup within session, unique late zero can stop a
new hold. Both zero lanes may fail together.

Piggyback grant on STATUS and successful drive reply (100 or 50 ms STATUS).
Stream variant: proactive small grant every 35 ms, DRIVE every 40 ms,
STATUS every 100 ms, omit positive success reply. No per-drive ask/proof
RTT. Stream uses an asyncio task with a send lock; ESP HTTPD scheduling
is not established, actual downlink can still block. No request to
implement this production architecture yet. Native core is unchanged;
fixture owner stops via native Control::stop, which is not the proposed
production expiry reason/counter contract. Do not erase lease diagnostics.

Pre-cutoff receipt issue found in host trace: valid pending rx48580000 us,
previous cutoff48595000 us, owner tick exactly cutoff rejected it before
checking pending. Test-only coherent consume uses already validated
receipt strictly before old deadline, same epoch, still-valid grant at
consume, no native lease/ACK latch, new absolute deadline later than old;
later frame cannot overwrite boundary pending. Zero/STOP still wins.
Actual coherent stream boundary renew exercised six times. No grace,
no invented arrival, no extension from invalid input, no late receive
admission. Does NOT establish ESP mux/FreeRTOS correctness; real mailbox
must preserve continuity, not blindly discard HoldBatch.

## Actual Chromium + native C++ lab

From isolated root:
```powershell
python -B test/lease_lab/rolling_browser.py
python -B test/lease_lab/rolling_browser.py stream
python -B test/lease_lab/rolling_ui_edges.py
```
First two use real WebSocket FIFO and separate loopback zero path;
third uses direct loopback streaming server, six targeted UI groups
rather than repeat earlier full suites. Same native source digest
`7abfdf2a91b3a5ec07eaa40ffb4efa79abfa7bbfbb6e8899c6f5d17efda7f1e8`.
Profiles reuse previous sweep: clean; jitter10-30 ms each direction
5% eligible message deletion; stress35-75 ms each direction 10%.
Application-level deletion, not packet-level Wi-Fi; zero lane also
subject to seeded delay/deletion. Same seeds per profile; random draw
sequence depends on traffic count, OS schedule is not seeded.
Base seeds 1612/20261216/20261217; stream jitter/stress second seeds
20269135/20269136. Each measurement row = 6s hold with steering plus
three 0.45s holds. 12 piggyback + 10 stream rows = 88 attempts; all
had positive ACK before release, but 7 long-hold rows failed continuity.
There are 18+17 focused cases; expected hazardous outcomes are measured,
not passed as safe. UI 6/6 exit0. Median values below are per-row
press-to-first synthetic positive ACK upper observations, not physical
motion latency. Long hold reached end powered without epoch change;
does not establish uninterrupted PWM at every instant of that row.

| Variant / mode | clean end | jitter end | stress end | jitter/stress median ACK ms |
|---|---|---|---|---|
| Prior baseline plain | yes | yes | yes | 63.06 / 99.11 |
| Prior baseline avoid | yes | yes | yes | 65.34 / 108.71 |
| Prior proof150 plain | yes | yes | no | 117.82 / 243.12 |
| Prior proof150 avoid | yes | no | no | 137.68 / 257.61 |
| rolling STATUS100 plain | yes | yes | yes | 72.66 / 95.39 |
| rolling STATUS100 avoid | yes | no | no | 59.08 / 113.44 |
| rolling STATUS50 plain | yes | yes | yes | 71.33 / 93.41 |
| rolling STATUS50 avoid | yes | no | no | 70.94 / 107.03 |
| stream seed0 plain | yes | yes | yes | 61.64 / 106.66 |
| stream seed0 avoid | yes | yes | no | 69.27 / 131.34 |
| stream seed1 plain | not rerun | yes | yes | 88.31 / 111.42 |
| stream seed1 avoid | not rerun | no | no | 64.45 / 119.96 |

Old baseline/proof data retained from e0e1ca6; not a new identical OS run.
Stream avoid jitter unconsumed 8.97%/14.49%, stress 64.29%/51.35%.
Unconsumed combines all causes including coalescing, not pure packet loss.
Even reduced reply traffic and earlier pending fix do not reliably keep
avoidance holding under stress, so do not select by latency alone.

| Stream focused schedule | Plain final zero / ACK ms | Avoid final zero / ACK ms |
|---|---|---|
| first valid grant, late zero | 84.688 / 99.635 | 83.600 / 93.865 |
| first valid grant, both zeros lost | 495.398 / 510.100 | 225.648 / 241.650 |
| active common gate 620 ms | 374.173 / 391.888 | 155.887 / 171.937 |
| active blackout, both zero copies lost | 424.464 / 442.652 | 184.941 / 201.401 |

First two rows are post-release movement hazards. Early zero and expired
first grant produced no powered edge. Common gate/blackout no replay
after cutoff in those schedules. Three queued holds, real STOP, duplicate
late zero after new hold passed both modes. Raw piggyback old token/seq/
owner reject, same-owner distinct late zero stops newer hold (false stop),
AI neutral rejected/STOP works. Stream weak front fail-open preserved;
ACK-loss zero observed 63.52 ms from fault injection, not a deadline
change or guarantee. Stream direct Chromium: 6 groups PASS (touch/left/
right/individual releases; mode and reload with inherited W; forced
socket close/reconnect and two-page takeover with stale owner capability),
each both modes. All six used clean localhost, not touch matrix under all
network profiles; CDP is browser touch emulation, not physical phone.
No plain-only ACK-loss timing measurement in new runner; previous native
tests and existing plain FPGA link policy retained. Raw stream token wrap/
malicious client or simultaneous multi-core race not covered.

Evidence under `build/lease_lab/rolling_grants/`:
summary.json, stream-summary.json, seeded measurement traces. Focused
filenames overlap: latest stream trace replaces some piggyback traces,
earlier summary metrics retained (do not label latest trace as both).
UI traces under `build/lease_lab/rolling_ui/`. WinError10054 callback
during browser/socket teardown observed; exit0 and assertions passed.
No raw trace files committed, no physical RF or motor.

## Independent deterministic model (native output, no browser)

`python -B test/lease_lab/transport_policy_sweep.py`:
9 policies x 2 modes x 5 profiles x 8 seeds = 720 rows (2880 requested
presses), plus 72 focused rows (4 schedules per policy/mode) = 792.
Use 5 ms synthetic control tick, actual native C++ Control/FrontAvoidance,
clear synthetic ranges, previous-TX synthetic ACK. Protocol, user input,
network and owner scheduling are explicitly modeled Python. ACK always
healthy here; ACK loss and UI tested separately above. No client-clock
authorization; use deterministic server time. Status period100 ms.
Profiles clean/jitter/stress as above, plus common burst loss 180/220ms
at 1800/4300 ms, common delivery HOL 275/300ms at 1800/4300 ms.
Both lanes share those fault periods. Time-bin keyed SHA256 random
faults (5ms bin per seed/lane) are paired across policies, correlated
within a bin; not iid packets and not network capacity simulation.
Seeds 1612 and 20261216 through 20261222. Entire run and focused expected
counterexample asserts exit0. Each row verifies final zero and zero ACK.
No confidence intervals or hard real-time claims from 8 seeds.

Epoch-receipt has strict seq, rotate on receipt expiry/neutral, duplicate
zero path same as other guarded variants; no grant age bound. Proof150
models challenge per ask. Rolling200 uses STATUS and receipt reply.
Pulse variants use grants every 50/25ms, drive 50/25ms; 2/4 window
variants allow at most that many unacknowledged positives, cumulative
receipt-seq from newer server grant. Latest action sampled on next send;
no timer clears in-flight count, no retry of old frames. These are
policy models, not identical to real browser stream35/drive40; e.g.
batch keeps all validated receipt timestamps for native HoldBatch,
while actual prototype supersedes pending. No transport capacity,
browser timer/backpressure stall or JSON serialization modeled. The
optional single-policy argument reuses rows only when runner/native
hashes match. Raw traces for one seed per profile plus all focused rows
are gzip JSON under build/lease_lab/transport_policy/; all 792 result
rows and aggregate in summary.json. Model guard rechecked before final
run: pending must have rx strictly before previous deadline and still
be valid; late arrival cannot overwrite boundary pending. No rerun
of prior Chromium suite due to this independent model correction.

Number of uninterrupted first 6-second holds after first power, out of
8 seeds per mode/profile (does not include initial press latency):

| Policy | Plain clean/jitter/stress/burst/HOL | Avoid clean/jitter/stress/burst/HOL |
|---|---|---|
| baseline | 8/8/8/8/8 | 8/8/8/0/0 |
| epoch receipt | 8/8/8/8/8 | 8/8/8/0/0 |
| proof150 | 8/8/8/8/8 | 8/8/0/0/0 |
| rolling200 | 8/8/6/4/5 | 8/5/0/0/0 |
| pulse50 drive50 | 8/8/8/8/8 | 8/7/0/0/0 |
| pulse25 drive50 | 8/8/8/8/8 | 8/8/3/0/0 |
| pulse25 drive25 | 8/8/8/8/8 | 8/8/8/0/0 |
| pulse25 drive25 window2 | 8/7/5/4/5 | 8/7/0/0/0 |
| pulse25 drive25 window4 | 8/8/7/5/7 | 8/8/2/0/0 |

The ideal scheduler pulse25/drive25 restores stress hold in these eight
seeds (not actual browser/RF). It doubles normal positive cadence
20->40/s and adds grant40/s vs STATUS10/s; peak upstream positive queue
under HOL increases baseline6 to 13 in avoid. Window2/4 cap queue at 2/4,
but stress avoidance continuity becomes 0/8 or 2/8 and interruptions
23 or 8 across 32 attempted presses respectively. Baseline avoid stress
had 6 missed short presses in model; epoch receipt zero misses; none of
the guarded policies had a missed short press in these selected profiles.
A false stop or interruption implies release/new press required by epoch
policy, not auto-rearm. Baseline lacks that rotation, so compare actual
power interruption counts rather than its false_stop counter (zero by
definition for baseline). Do not equate "continuous" with safe input.

Median first positive synthetic ACK in stress: baseline/epoch 65ms
plain, baseline avoid62.5ms, epoch65ms, proof150 185ms both, rolling75ms
both, pulse25/drive25 65ms both. This simplified model is optimistic
relative to real Chromium result; cannot replace measured host browser.
Stop times and PWM/ACK refer to electronic model, not mechanics.

Focused results (both zeros deleted for first/first_valid):
- 570ms delayed first positive after release: baseline and epoch-receipt
  both replay; baseline/epoch modeled cumulative powered interval after
  release545ms plain /295ms avoid (multiple delayed positives can renew).
  All grant/proof policies reject in this schedule.
- 90ms first positive delay with a still-valid previously issued grant:
  every rolling/pulse variant can start after release, despite deadline
  cap. pulse25/drive25 powered430ms plain /180ms avoid cumulatively after
  release, last powered t720/470ms vs release t260ms. Proof's first ask
  after release did not obtain proof here; prior browser proof-already-
  sent case DID move (e0e1ca6/ae9a945). Not a universal proof safety claim.
- Two released holds in FIFO, first frames delayed570ms, auxiliary zeros
  lost, FIFO neutrals ordered, fresh third hold later: baseline two
  powered rising edges while no hold; epoch-receipt one (first unseen
  hold), all grant/proof variants zero in this schedule.
- Active common blackout from900 to1550ms, release1000ms: no powered
  restart after recovery; all stopped. pulse25/drive25 post-release
  powered350ms plain/100ms avoid because last valid grant before outage;
  baseline same in this schedule. Not a mechanical stop measurement.

## Recommendation: separate diagnosis from authorization

No prototype is production-ready. Choose a staged, minimal decision
rather than immediately adding more handshakes/traffic:
1. Measure whether the actual issue is browser timer gap, transport/HOL,
   validation/consume race or genuine release. Do not make a larger
   timeout mask symptoms. If WS blocking confirmed, first evaluate
   compact/coalesced STATUS (latest only before serialization), avoid
   per-heartbeat success response (errors/explicit STOP still report),
   bounded send work, and isolate receive/control ownership from slow
   telemetry. No unbounded queue, no assumption that async API is
   nonblocking; once TCP bytes queued they cannot be coalesced away.
   Design application intent as latest current state, not a retry FIFO.
   Retest rates and heap/task behavior before changing cadence.
2. Minimum replay barrier from 84f6d27: server receipt-based deadline,
   generation change on expiry, zero priority, strict owner/session/
   generation and consume recheck before renew, clear stale pending
   and require physical release/new press. Good availability in model,
   blocks old expired epochs but not unseen first press or fresh-epoch
   delayed positives. A release barrier that rotates epoch even while
   idle reduces post-neutral replay at cost of missed rapid next press.
   Don't present minimum barrier alone as complete requested guarantee.
3. If user requires bounding age of unseen first input, short-lived
   rolling server grants or first-press challenge + pipelined ongoing
   grant are candidate alternatives; the hybrid is NOT tested here.
   Keep issue+lease cutoff and fixed TTL, no restamp/extension. Need
   quantify availability and still-valid-grant counterexample.
   Extra zero path useful against one FIFO block, not common Wi-Fi/
   HTTPD outage; duplicate dedup/owner capability required; no safety
   independence claim. Don't implement faster cadence or window2/4 on
   these ideal-model numbers alone.
4. If requirement is immediate physical release detection despite
   complete information loss, neither scheme achieves it. An actual
   independent hardware stop/enable path needs separate approved
   hardware architecture and validation, not just two HTTP routes.

## Next measurement request (proposal only)

When controller/owner is available, read existing management TLS /info
and /logs?after=... with known verified STA address, record build, boot,
uptime, last seq/gen/gap/phase/expiry reason, WS/UART/SPI counters and
snapshot interval. Do not poll fast enough to perturb control; no
ownership-taking WS. If live test necessary coordinate VM physically
disconnected and ask user to perform specified holds only after approval;
no VM/test actuation in this review.

For a later *approved* diagnostic-only firmware revision, bounded
binary per-task rings with common Motion esp_timer timestamp, boot/
session ID, generation, hold seq, event type and small detail:
- browser trace input (trusted down/up/cancel), timer scheduled vs actual,
  visibility/blur, send begin/return, bufferedAmount, socket/session,
  last observed status gen. Client clock diagnostic only; correlate by
  IDs, never subtract browser and board clocks.
- Motion WS: frame read begin/full, size/type (drive/status/result/
  probe/zero), validation result and publish-under-mux time, owner/
  session/seq/gen, response construction start/end, send start/end/
  return/type/bytes/seq. Capture overlapping intervals, not maximum
  since boot. No credentials/raw payloads.
- Runtime: notification/snapshot time, accepted first/last/gap/count,
  pending discard reason, previous deadline, decision reason/phase,
  tick duration and expiry/zero time; GPIO/STBY requested and SPI TX seq,
  valid ACK applied_seq/time, IO/frame/ACK errors, UART error/counter.
  Record changes and key transitions, not every 5ms tick and sensor
  sample; event types distinguish expiry vs release/STOP/ACK loss.
- Budget proposal: two 256-record rings at 40 bytes = 20,480 bytes RAM
  plus metadata, counters and export buffer. At 100-200 events/s per
  ring gives ~1.28-2.56s prehistory, measure actual event rate; 0.1s
  post-trigger tail may reduce prehistory. Use bounded writes without
  heap/string formatting, no logging inside mux except fixed fields;
  freeze/snapshot on expiry, overflow counter and read-only export
  outside owner loop; no synchronous serial/network writes on hot
  path. Cost estimate not measured ESP memory layout/CPU; require
  sizeof/static budget, free heap/stack high-water mark, max lock
  duration and before/after latency on VM-disconnected approved run.
  If RAM constrained reduce ring depth, do not expand control FIFO.
  Boot/generation/session boundaries, frame lengths, sequence wrap,
  trace drops and timer calibration must be accounted for.

Questions for owner: Is a manual release/new press after confirmed
expiry acceptable? What jitter/loss and duration count as usable
network (e.g. 0 interruptions on agreed clean/jitter test set)?
Is limiting unseen initial intent age worth extra handshake/possible
missed first press? Can legacy clients be made generation-aware?
What stop path/physical protection is required if common radio/CPU
fails? Approve diagnostic-only instrumentation separately before any
firmware change. No recommendation to deploy based on this lab.

## Validation and scope

New runners only, earlier tests retained: rolling two commands 22
measurement rows / 88 presses + 35 focused cases exit0, stream UI six
groups exit0, deterministic 792 runs exit0. Raw artifacts excluded.
The freshness relay hook defaults to previous challenge-only eligible
downstream deletion; rolling override adds grant frames. No changes to
production. Firmware/RTL/Gowin not rebuilt for test-only changes; prior
results remain scoped to those earlier revisions, not new hardware
qualification. Standard repository hygiene/unit/diff checks recorded
by coordinator before commit.
