# Priority zero lane — test-only review

Base: `e0e1ca6`. Do not deploy or merge this prototype into Motion. The
goal is to reduce stop latency when positive drive frames are stuck in a
WebSocket FIFO, without weakening the existing 250/500 ms lease or sensor
fail-open policy. The original firmware and dashboard files are untouched.

## Design

Retain the server-clock challenge/proof and epoch guard from
[the freshness review](manual-freshness-review.md). In a test-only copy of
the real dashboard, each explicit neutral/STOP gets a logical zero ID and
is sent simultaneously over:

- the ordinary drive WebSocket, as before;
- a separate same-origin HTTP POST, zero-only, not queued behind that
  WebSocket's drive/status frames.

The HTTP lane is bound to the current controller's WS session by a random
128-bit capability issued in its STATUS. It cannot take ownership, move
the car, or extend a lease. No new handshake is required for a stop.
A stale/missing owner capability or nonzero command is rejected. Owner
disconnect/takeover revokes the capability. Within the live owner session,
the first successful copy of a logical zero invalidates the pending
proofs/challenges and rotates the native generation. Neutral works only in
Manual; STOP remains unconditional for the current owner, including AI.
Explicit WS neutral/STOP with no ID remains accepted. The existing WS
speed-zero path remains available; it is not separately duplicated by this
wrapper. No positive command is sent on the auxiliary lane.

A bounded 128-entry cache deduplicates exact (kind, zero ID) pairs across
the two paths. It is session-scoped, not epoch-scoped. This prevents the
second copy of a previously applied zero from interrupting a new hold.
Distinct late zero messages still stop the current owner conservatively.
Cache eviction can cause a redundant stop, not grant motion. STOP and
neutral with the same numeric ID are distinct. Counter exhaustion falls back
to ordinary WS zero without deduplication. No retries, no positive replay.
The HTTP response is receipt, **not** motor/FPGA ACK.

The crucial distinction: if stop reaches the control guard first, even a
still-valid proof becomes stale. If proof reaches it first, it may produce
motion after release. If both zero copies are lost, the existing
server-clock watchdog remains responsible. If the client has not processed
physical release, neither transport knows about it. The two-world
indistinguishability counterexample still applies.

This is logical head-of-line separation, **not independent network safety**.
Both paths use localhost and the same asyncio event loop in the experiment.
On a real phone they may share radio, Wi-Fi, TCP/IP resources, browser
scheduling and the same Motion HTTPD task. In particular, a synchronous
ESP HTTPD send/receive block could obstruct both. An independent receive
task plus a high-priority control mailbox would need separate implementation
and testing. No change to product authorization, RF protocol, FPGA or
hardware is proposed as part of this test.

## Reproduce

In isolated worktree, with existing Python/aiohttp/Playwright Chromium and
native host toolchain:

```powershell
python -B test/lease_lab/priority_browser.py
```

Default owned loopback ports 8868/8869, free-port fallback as in previous lab.
Artifacts: `build/lease_lab/priority_zero/summary.json` and 35 scenario
JSON files (including raw owner tests). Raw traces are not committed.
The relay holds actual WebSocket frames in FIFO; the independent HTTP
handler can proceed while that FIFO is gated. Drop means application
message deletion, not radio/TCP packet loss. Baseline uses the unmodified
dashboard with read-only status hook and native vehicle Lab; TTL variant
uses the preceding 150 ms challenge/proof prototype; dual adds the lane.
No timing of clocks with different origins is subtracted.

## Results: final run (35 cases, exit 0)

These are individual host observations, not guaranteed latency bounds.
Release times are measured from Playwright keyup-call begin to final
native zero / synthetic prior-TX zero ACK edge. Press times are poll-based
upper observations from keydown-call begin to positive PWM and ACK.
A zero without a preceding powered edge means the vehicle model was already
zero; it does not imply physical zero latency. A post-release powered
edge during an already active hold is not necessarily a fresh start.

### Clean hold / release

All six 6-second holds (with left steering and release back to forward)
reached the end powered and released to zero, with no epoch change during
the hold. No inference from small timing differences between single trials.

| Variant | Mode | Press to ACK ms | Release to zero / ACK ms |
|---|---|---:|---:|
| baseline | plain | 42.878 | 5.377 / 16.084 |
| baseline | avoid | 29.672 | 15.787 / 22.352 |
| TTL150 | plain | 47.040 | 14.987 / 29.842 |
| TTL150 | avoid | 39.145 | 16.043 / 31.197 |
| dual | plain | 60.054 | 5.244 / 15.503 |
| dual | avoid | 42.957 | 5.685 / 14.977 |

### Active hold, drive FIFO gated for 620 ms

Gate starts after actual powered motion. Release while gate is closed.
Observe zero before draining the main FIFO, then deliver each queued drive
with a native tick opportunity, so a transient replay is not hidden by
coalescing with neutral.

| Variant | Mode | Gate zero / ACK ms | Powered replay on drain | Final zero / ACK ms |
|---|---|---:|---|---:|
| baseline | plain | 438.321 / 453.890 | **YES** | 739.350 / 755.643 |
| baseline | avoid | 188.217 / 204.329 | no in this single-hold schedule | 188.217 / 204.329 |
| TTL150 | plain | 437.612 / 452.852 | no | 437.612 / 452.852 |
| TTL150 | avoid | 170.018 / 185.144 | no | 170.018 / 185.144 |
| dual | plain | 15.682 / 23.920 | no | 15.682 / 23.920 |
| dual | avoid | 6.010 / 15.994 | no | 6.010 / 15.994 |

In this schedule, the auxiliary lane stops before the main FIFO opens,
and the epoch barrier rejects the old queued positive commands. Baseline
avoidance's single hold latch does not imply safety for all multiple-hold
schedules; the earlier replay review reproduced post-neutral revival.

### Initially stopped: first positive command/proof arrives after release

The browser sends an ask, obtains its challenge and queues proof before
keyup. Baseline queues a positive drive instead. Gate neutral behind the
positive. For fast auxiliary delivery, wait for the auxiliary zero before
forwarding the positive. For late delivery, forward the valid proof, observe
positive PWM/ACK, then release the auxiliary gate. For lane loss, delete
HTTP zero, deliver FIFO neutral shortly after the proof. For both lost,
delete both zero copies but deliver a valid proof; observe watchdog. For
blackout, also withhold the proof until expired before transport resumes.

| Variant / schedule | Plain: power after release | Plain zero / ACK ms | Avoid: power after release | Avoid zero / ACK ms |
|---|---|---:|---|---:|
| baseline FIFO | **YES** | 523.438 / 539.746 | **YES** | 264.804 / 280.676 |
| TTL150 FIFO | **YES** | 482.468 / 498.309 | **YES** | 231.012 / 251.674 |
| dual, auxiliary first | no | already zero | no | already zero |
| dual, auxiliary late | **YES** | 110.881 / 126.906 | **YES** | 92.363 / 107.433 |
| dual, auxiliary lost | **YES** | 139.419 / 155.341 | **YES** | 108.676 / 124.153 |
| dual, FIFO zero lost | no | already zero | no | already zero |
| dual, both zeros lost; valid proof delivered | **YES** | 467.523 / 483.092 | **YES** | 235.107 / 250.786 |
| dual, blackout; expired proof arrives on restore | no | already zero | no | already zero |

All bold YES entries are **counterexamples**, not safety passes. In the
auxiliary-first cases the rejected proof was still within TTL at server
receipt (37/36 ms old for plain/avoid). With FIFO zero deleted, rejected
proof age was 39/33 ms. Trace asserts generation mismatch and that auxiliary
zero precedes the rejection. Auxiliary receipt was observed 4.423/3.948 ms
after release-call begin, or 6.061/3.855 ms with FIFO zero deleted. These are
loopback host observations, not expected Wi-Fi latencies.

### Common outage while already moving

No drive frames delivered until the original server-clock deadline.
Both stop copies deleted. Watchdog stopped and rotated generation; old
queued asks/proofs did not revive motion after restore.

| Mode | Release to zero / ACK ms | Watchdog tick after absolute deadline |
|---|---:|---:|
| plain | 419.134 / 435.177 | 11 ms |
| avoid | 173.006 / 188.309 | 10 ms |

This is a transport delivery outage, not CPU/power failure. The host ticker
keeps executing. No physical braking or ACK latency guarantee. The previous
independent ACK-loss observation around 63.65 ms also demonstrates why a
50 ms native policy is not a measured real-time bound.

## Other coverage

| Test | Result / boundary |
|---|---|
| Three released holds queued, both modes | no power, fresh later press works |
| Real Space STOP while main FIFO blocked, both modes | auxiliary native zero at receipt; 4.659/3.928 ms from call begin |
| Actual browser late duplicate HTTP zero, after new hold | no second stop, no generation rotation, both modes |
| Raw current-owner unique late neutral | **false stop of new hold reproduced** (synthetic late-message injection) |
| Old owner HTTP neutral/STOP after takeover, disconnected capability | rejected, current owner unaffected |
| Same numeric ID for neutral and STOP | STOP not suppressed |
| Nonzero on auxiliary route, incorrect capability | rejected |
| AI native motion | Manual neutral rejected; auxiliary STOP returns Manual and zero |
| Complete transport blackout and expired first proof | no start after restore in tested schedules |
| Both stop copies deleted, still-valid proof | **post-release motion reproduced**, watchdog only |
| Previous TTL sweep under seeded jitter/loss | not rerun for dual; auxiliary lane does not improve positive proof continuity |
| Multi-touch on auxiliary release path, actual mobile browser, RF/common HTTPD blocking | not tested in this runner |
| Actual simultaneous cross-core mailbox races, stale FPGA ACKs, boot/session entropy, CPU stall, HTTP pool exhaustion, independent hardware E-stop | not established |

Windows Proactor WinError 10054 and one closing-transport warning were
observed during teardown; final runner exit 0. All metrics are synthetic
PWM/ACK, not distance, motor current or physical stop. No firmware/RTL
build or board test is implied.

## Recommendation and next alternatives

A parallel zero-only lane is a useful mitigation against the specific
drive-FIFO blockage, particularly when the robot is already moving. It
must be coupled to the existing epoch/freshness guard and watchdog, not
used alone. A zero delivered first without an epoch barrier could be
undone by old drives. It does not solve the extra positive challenge/proof
round trip or the previous avoidance availability failures under jitter.

Possible follow-on: reduce positive backlog before transport by coalescing
latest intent and strictly bounding in-flight positive permission, with
short-lived server grants and sequence/session binding. Once bytes are
already queued in TCP/WebSocket, a latest-value application queue cannot
remove them; an independent zero route still has the same common outage
limit. An unreliable latest-value transport would need explicit freshness,
duplicate/reorder handling and watchdog, and browser/ESP support verified.
Do not claim an independent safety channel unless independent network,
scheduler and failure domains are actually established. Production
architecture must preserve STOP priority and the 250/500 ms deadlines.
