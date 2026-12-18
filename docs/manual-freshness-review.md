# Manual freshness review — test-only challenge/proof

Base: `84f6d27`. This is an independent **host prototype**, not an approved
Motion firmware change. No board, RF, motor, flash, OTA, push or ESP HTTPD
execution. The native Control/FrontAvoidance and real dashboard are reused;
only the test server and HTML served in RAM are changed.

## Contract and impossibility boundary

A server cannot distinguish a hand still holding from a hand released while
the release frame is delayed, if its received prefix is identical. Neither a
timestamp nor a nonce establishes instant physical release. In particular, a
proof already sent before the browser processes release may still be valid
and can start motion after release. That is a counterexample, not a safety
pass.

Prototype: an ask never powers motors. A one-use random 128-bit challenge
binds owner session, generation, hold ID, sequence, action, duty and avoidance.
Only an active matching browser hold responds. The server uses its own
monotonic issue/expiry time, rejects expired, duplicate, reordered or mismatched
proof, and checks pending again before native consumption. It caps permission
at issue + 250/500 ms (not arrival + lease). A timeout invalidates pending
and challenges, rotates generation using native STOP. Current-owner neutral
and STOP do not wait for a challenge, including missing/stale generation
neutral in Manual; zero invalidates challenges and rotates generation even
when idle. Manual neutral is not allowed to interrupt AI; STOP remains
unconditional. A delayed zero can stop a newer hold, deliberately prioritizing
zero. A rapid new press before fresh STATUS may be lost. Browser held inputs
are never re-stamped after epoch change. Counters do not wrap in one document:
fail closed at MAX_SAFE_INTEGER, release/reload to obtain new session.

The 250/500 ms contract and sensor fail-open remain; the effective usable
proof budget is smaller, not larger. This extra round trip and conservative
deadline are substantial availability costs. No recommendation to deploy yet.

## Reproduce

From isolated worktree root (Python 3, aiohttp, Playwright Chromium, existing
host native toolchain):
```powershell
python -B test/lease_lab/freshness_browser.py 150
python -B test/lease_lab/freshness_sweep.py
python -B test/lease_lab/freshness_wrap.py
```
Only owned loopback listeners; default pairs 8862/8863, 8864/8865, 8866/8867;
fallback chooses free adjacent pair. All evidence below `build/lease_lab/freshness/`:
`ttl-150/summary.json` plus scenario traces, `sweep/summary.json` plus 24
measurement and four paired replay traces, `wrap/summary.json`. No raw logs
are committed. Seed controls frame delays/deletion, not OS scheduling or
browser message count. Reruns can differ. The baseline is unchanged native
vehicle Lab and dashboard (read-only test status hook), same relay and
profiles, not a synthetic weaker controller.

## Paired seeded measurement (one run)

Each row: one six-second hold including left/right steering, then three
0.45 s holds. 24 rows / 96 attempts, same seed per profile and mode.
Clean: 0 ms, no deletion (seed 1612); jitter: uniform integer 10–30 ms
each direction, 5% eligible deletion (20261216); stress: 35–75 ms each
direction, 10% (20261217). Delay uses due time with FIFO preserved; loss
deletes positive drive/ask/proof upstream or challenge downstream at the
application layer. It is NOT TCP packet loss/retransmission. Zero, STOP and
STATUS are delayed but not randomly deleted by these profiles. Separate
gated FIFO cases delay neutral/STOP. Random draw sequence is reproducible
per message stream, not identical across different protocols' traffic.

"Unconsumed" = distinct browser positive intents (baseline drives/prototype
asks) not included in native consume batches. Includes lost ask/proof,
unanswered challenge, rejection, expired/superseded/coalesced pending, and
release cancellation; not a pure network drop rate. Baseline batch membership
does not prove every member independently changed PWM. "Miss" = no positive
synthetic ACK before release. Hold end = powered at end without epoch change;
not continuous physical motion. Press latency is upper measurement from
Playwright keydown call begin to first positive synthetic ACK edge; release
latency from keyup call begin to final zero edge/ACK. Zero if already stopped
and no later power; not proof of safe behavior. Host monotonic only; native
tick_us and browser performance.now have separate origins.

| Variant | Mode | Profile | Requests/consumed | Unconsumed % | Up/down deletions | Miss/4 | Press ACK med/max ms | Release zero/ACK max ms | 6s end |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| baseline | plain | clean | 132/130 | 1.52 | 0/0 | 0 | 37.58/40.47 | 15.46/31.54 | yes |
| baseline | plain | jitter | 125/115 | 8.00 | 9/0 | 0 | 63.06/85.11 | 48.49/64.63 | yes |
| baseline | plain | stress | 129/120 | 6.98 | 8/0 | 0 | 99.11/134.25 | 94.55/110.40 | yes |
| baseline | avoid | clean | 130/130 | 0 | 0/0 | 0 | 39.48/39.69 | 16.02/31.49 | yes |
| baseline | avoid | jitter | 128/119 | 7.03 | 7/0 | 0 | 65.34/73.62 | 47.93/63.64 | yes |
| baseline | avoid | stress | 127/112 | 11.81 | 14/0 | 0 | 108.71/161.85 | 93.76/109.98 | yes |
| TTL100 | plain | clean | 133/130 | 2.26 | 0/0 | 0 | 29.09/58.64 | 16.06/31.90 | yes |
| TTL100 | plain | jitter | 127/106 | 16.54 | 7/8 | 0 | 127.12/131.96 | 38.30/47.16 | yes |
| TTL100 | plain | stress | 126/0 | 100 | 19/7 | 4 | — | 0/0 | no |
| TTL100 | avoid | clean | 131/129 | 1.53 | 0/0 | 0 | 40.66/54.58 | 15.84/31.40 | yes |
| TTL100 | avoid | jitter | 47/29 | 38.30 | 4/3 | 0 | 119.47/172.61 | 47.24/62.58 | no |
| TTL100 | avoid | stress | 126/0 | 100 | 24/7 | 4 | — | 0/0 | no |
| TTL150 | plain | clean | 128/127 | 0.78 | 0/0 | 0 | 41.59/52.67 | 16.11/32.53 | yes |
| TTL150 | plain | jitter | 126/98 | 22.22 | 13/8 | 0 | 117.82/134.33 | 46.81/62.71 | yes |
| TTL150 | plain | stress | 111/41 | 63.06 | 21/9 | 0 | 243.12/306.77 | 78.87/93.59 | no |
| TTL150 | avoid | clean | 130/127 | 2.31 | 0/0 | 0 | 53.53/55.96 | 16.76/31.70 | yes |
| TTL150 | avoid | jitter | 45/31 | 31.11 | 5/2 | 0 | 137.68/164.08 | 47.87/64.09 | no |
| TTL150 | avoid | stress | 38/10 | 73.68 | 5/2 | 0 | 257.61/276.71 | 0/0 | no |
| TTL200 | plain | clean | 127/127 | 0 | 0/0 | 0 | 41.13/57.34 | 15.46/31.60 | yes |
| TTL200 | plain | jitter | 126/106 | 15.87 | 7/7 | 0 | 134.62/149.32 | 61.96/77.18 | yes |
| TTL200 | plain | stress | 123/76 | 38.21 | 17/17 | 0 | 230.94/257.01 | 93.53/109.84 | yes |
| TTL200 | avoid | clean | 134/132 | 1.49 | 0/0 | 0 | 52.63/53.88 | 16.18/31.02 | yes |
| TTL200 | avoid | jitter | 46/32 | 30.43 | 6/1 | 0 | 124.36/134.99 | 47.30/63.00 | no |
| TTL200 | avoid | stress | 33/13 | 60.61 | 4/3 | 0 | 236.69/305.13 | 77.28/93.25 | no |

All measurements exited normally; **eight missed presses and eight failed
long-hold rows are availability observations, not safety passes** (count
from summary: TTL100 plain stress + avoid jitter/stress; TTL150 plain
stress + avoid jitter/stress; TTL200 avoid jitter/stress). Shorter TTL
cannot make a round trip complete faster. Increasing TTL to 200 does not
restore avoidance holds under jitter/stress. No parameter is accepted for
production from this single-seed experiment.

## Paired counterexamples: first unseen press

Same gate: first positive frame queued while stopped, key released before
dispatch, wait >560 ms, dispatch one positive then hold neutral behind it
for 110 ms. This deliberately exposes transient output rather than coalescing
all inputs into one tick.

| Variant | Mode | First queue age ms | Power after release | Release→final zero/ACK ms |
|---|---|---:|---|---:|
| baseline | plain | 573.591 | YES (counterexample) | 776.390 / 791.978 |
| baseline | avoid | 571.304 | YES (counterexample) | 769.337 / 784.789 |
| TTL150 | plain | 576.914 | no in this schedule | 0 / already zero |
| TTL150 | avoid | 573.481 | no in this schedule | 0 / already zero |

First power appeared at 604.333/599.459 ms after keyup call began in baseline.
Prototype ask still issues a challenge but cannot get proof from a released
hold. Prior epoch-only baseline also demonstrated pre-cutoff renewal and
first unseen delayed press; see [epoch review](manual-epoch-review.md).
This paired experiment does not eliminate the still-valid proof case.

## Focused TTL150 run (final runner, 19 cases)

The following are expected counterexamples when proof was already sent and
neutral remained gated. Delay is the configured additional pause, not the
actual nonce age. Accept age is server receipt minus challenge issue.
The first two rows in each mode demonstrate motion after release, not safety.

| Mode | Added delay ms | Proof age at accept ms | Power after release | Release→zero/ACK upper ms |
|---|---:|---:|---|---:|
| plain | 0 | 58 | YES | 448.913 / 465.031 |
| plain | 30 | 100 | YES | 451.297 / 467.289 |
| plain | 220 | expired (sample 330) | no | 0 / already zero |
| avoid | 0 | 64 | YES | 204.253 / 219.572 |
| avoid | 30 | 113 | YES | 187.465 / 203.423 |
| avoid | 220 | expired (sample 318) | no | 0 / already zero |

Focused healthy six-second holds: plain first/second press→ACK
52.584/52.761 ms; avoid 75.375/88.581 ms. Normal release→ACK zero
30.337/30.440 ms, 105/109 consumed proofs. Avoidance ACK-loss zero observed
48.977 ms after fault injection; weak front still allowed. The earlier
18-case run had 458.229/204.577 ms maximum post-release zero latency
(plain/avoid); these observations vary with scheduler timing, not hard
worst-case bounds. The additional delayed-nonce test covers avoidance too.

During development the frozen-browser test sampled an intermediate generation
that was subsequently rotated by a zero frame; waiting for that exact value
timed out. The runner now waits for the live server generation. The final
19-case run exited 0. Windows Proactor connection-reset callbacks and one
closing-transport warning were observed at context teardown; these are
reported, not interpreted as vehicle errors.

## Coverage and limits

| Case | Evidence/status |
|---|---|
| Baseline first unseen replay in both modes | reproduced, paired sweep |
| TTL150 first unseen and 3 queued press/release cycles, both modes | no powered replay in tested schedules |
| Proof sent before keyup, neutral blocked, proof valid | **counterexample** both modes, residual powered interval; see focused trace |
| Expired proof, delayed nonce response, both modes | reject/no power in tested schedules |
| Normal 6s hold, direction change | measured all variants, both modes; availability failures above |
| True Chromium CDP multi-touch, left/right switch/release | focused test (avoid); not full multi-touch matrix for each TTL/profile |
| Browser main-thread stall 620 ms | both modes, no resume until fresh input; no physical key release timing guarantee |
| Duplicate/reordered ask/proof, missing/stale generation | raw loopback guard tests |
| STOP/neutral ahead of proof | immediate native zero, invalidate proof; not zero network latency |
| Neutral delayed behind FIFO | measured residual power; zero priority at receipt only |
| Takeover/old session, AI, disconnect | raw socket replacement and context close; AI native motion >500 ms preserved |
| Consume-time expiry and stale pending | injected boundary; host ticker, not real Runtime task interleaving |
| Weak front sensor fail-open and ACK loss | focused native vehicle fixture; no sensor policy change |
| Native generation uint32 rollover | actual Control max→1→2; old-gen AI rejected |
| JS safe integer exhaustion and STATUS serial arithmetic | actual Chromium, synthetic STATUS injection, fail closed + fresh document |
| SPI 16-bit rollover | native codec + 65540 synthetic fixture ticks; not an injected stale SPI reply on actual firmware |
| Exact ESP Runtime/HTTPD races, Wi-Fi TCP retransmits, FPGA sequence spoof/stale ACK, motor stop distance | NOT tested |
| Adversarial JS/client, nonce entropy on ESP, session ID reuse across reboot, full 2^32 epoch ABA, timer fault/rollover | NOT established |
| Multi-seed statistical confidence, burst/correlated real packet loss, drop of zero/STOP | NOT established; next phase |

For an honest client, proof sent before **browser processed** release implies
challenge issue before release, so the modeled output deadline is bounded by
issue + lease (plus ticker/ACK scheduling). It says nothing about when the
browser will process the physical release or when STOP reaches the server.
Do not use client clock for authorization, replay a challenge, or increase
the original lease. A meaningful next design comparison is less expensive
short-lived server grants plus an independent zero path, while recognizing
the same information limit. Do not merge/deploy this prototype.

Validation in the isolated review checkout: repository hygiene PASS;
`python -B -m unittest discover -s test` ran 62 tests, OK with one skip
(native assertions 135771). Focused runner (19 cases), seeded sweep (24
measurements and four paired cases), wrap runner exited 0. Firmware builds,
RTL/Gowin and hardware tests were not run: no product source changed.
