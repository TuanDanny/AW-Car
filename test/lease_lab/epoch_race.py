"""Deterministic consume-boundary review using the actual native Control.

The Python policy is an explicit model, NOT Runtime, HTTPD or a patch.
All times are injected server-clock ms; no browser timestamps are used.
"""
import ctypes as ct
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "utils"))
from build_host import BUILD, build, compiler


class Car:
    def __init__(self, lib):
        self.lib = lib
        self.ptr = lib.car_create(40)
        self.rows = []

    def event(self, kind, ms, a=0, b=0):
        return bool(self.lib.car_event(self.ptr, kind, a, b, 0, 0, ms))

    def state(self, ms):
        buf = ct.create_string_buffer(2048)
        self.lib.car_state(self.ptr, buf, len(buf), ms)
        return json.loads(buf.value)

    def tick(self, ms):
        assert self.event(6, ms)
        assert self.event(0, ms)

    def record(self, label, ms, **extra):
        s = self.state(ms)
        self.rows.append(dict(label=label, ms=ms, **extra, **s))
        return s

    def drive(self, ms):
        assert self.event(6, ms)
        assert self.event(1, ms, 1, 30)
        self.tick(ms)

    def powered(self, ms):
        self.tick(ms)
        s = self.state(ms)
        return s["left"] > 0 and s["right"] > 0 and s["driver"]


class Guard:
    """External plain-Manual deadline and epoch model around native Control.

    It cannot modify Control's internal consume-origin deadline, so it must
    enforce the receipt-origin cutoff before any output tick. Production
    needs an atomic equivalent inside the control owner, not this wrapper.
    """
    def __init__(self, car):
        self.car = car
        self.last_rx = None
        self.owner = 1

    def expire(self, now):
        assert self.car.event(3, now, 4)  # real stop(ManualTimeout)
        self.last_rx = None

    def step(self, now, batch=(), zero=False, owner=1):
        c = self.car
        # Zero is independent of generation; never wait for a challenge.
        if zero:
            # A neutral consumed at/after cutoff must not erase the epoch
            # edge before it is recorded. Stop immediately either way.
            if self.last_rx is not None and now-self.last_rx >= 500:
                self.expire(now)
            assert c.event(1, now, 0, 0)
            self.last_rx = None
            c.tick(now)
            return False
        g = c.state(now)["generation"]
        valid = (owner == self.owner and bool(batch) and
                 all(frame[1] == g and frame[0] <= now for frame in batch))
        # Check receipt continuity before granting any renewal. A late
        # consume must not refresh an already expired old receive stream.
        if valid:
            times = [f[0] for f in batch]
            valid = times == sorted(times)
            gaps = [b-a for a, b in zip(times, times[1:])]
            if self.last_rx is not None:
                gaps.append(times[0]-self.last_rx)
            if not valid or any(gap < 0 or gap >= 500 for gap in gaps) or now-times[-1] >= 500:
                self.expire(now)
                valid = False
            else:
                self.last_rx = times[-1]
                c.drive(now)
        if not valid:
            if self.last_rx is not None and now-self.last_rx >= 500:
                self.expire(now)
            c.tick(now)
        return valid


def run(lib):
    results = {}
    def new():
        c = Car(lib)
        cars.append(c)
        return c

    cars = []
    try:
        # A drive arrives after deadline but before the next tick. Runtime
        # consumes before core.tick, so even adding generation on tick alone
        # cannot help: the late drive overwrites deadline before tick sees it.
        for rx in (599, 600, 601):
            for policy in ("baseline", "epoch_only", "receipt_guard"):
                c = new()
                guard = Guard(c)
                if policy == "receipt_guard":
                    assert guard.step(100, [(100, 40)])
                else:
                    c.drive(100)
                assert c.powered(101)
                c.record("initial", 101)
                now = 601
                if policy == "receipt_guard":
                    accepted = guard.step(now, [(rx, 40)])
                    guard.step(now+1)
                else:
                    # No tick between 101 and 601; receive/enqueue/consume
                    # precede tick. Both old and proposed tick-only epochs
                    # see the same pre-expiry generation.
                    accepted = c.state(now)["generation"] == 40
                    if accepted:
                        c.drive(now)
                    if policy == "epoch_only" and c.state(now)["reason"] == "manual_timeout":
                        c.event(3, now, 4)
                s = c.record("after_consume", now+1, rx=rx, accepted=accepted)
                moved = c.powered(now+1)
                expected = policy != "receipt_guard" or rx == 599
                assert accepted == moved == expected, (policy, rx, s)
                if policy == "receipt_guard" and not expected:
                    assert s["generation"] == 41
                c.record("result", now+1, moved=moved)
                results[f"{policy}_rx{rx}"] = c.rows
        # Old pending passed handler using gen 40; timeout changes gen
        # before consume. Never substitute current generation at consume.
        c = new()
        g = Guard(c)
        assert g.step(100, [(100, 40)])
        assert c.powered(101)
        g.step(600)
        assert c.state(600)["generation"] == 41
        assert not g.step(601, [(599, 40)])
        assert not g.step(602, [(602, None)])
        assert not g.step(603, [(603, 41)], owner=0)
        assert not c.state(603)["driver"]
        c.record("stale_pending_missing_old_owner",603)
        assert g.step(604, [(604, 41)])
        assert c.powered(605)
        # Delayed neutral from current owner: even old epoch must stop,
        # but does not reset generation backwards.
        g.step(606, zero=True)
        s = c.record("delayed_neutral",606)
        assert not s["driver"] and s["left"] == s["right"] == 0 and s["generation"] == 41
        results["consume_recheck"] = c.rows
        # Neutral wins in the same consume batch, but must not erase a
        # timeout boundary. Compare a tick-only generation bump to a
        # pre-admission guard at the exact cutoff.
        for policy in ("epoch_only", "receipt_guard"):
            c = new()
            guard = Guard(c)
            if policy == "receipt_guard":
                assert guard.step(100, [(100, 40)])
            else:
                c.drive(100)
            assert c.powered(101)
            if policy == "receipt_guard":
                guard.step(600, [(600, 40)], zero=True)
            else:
                assert c.event(1,600,0,0)
                c.tick(600)
                if c.state(600)["reason"] == "manual_timeout":
                    c.event(3,600,4)
            s = c.record("neutral_at_cutoff",600)
            assert not s["driver"] and s["left"] == s["right"] == 0
            if policy == "receipt_guard":
                accepted = guard.step(601,[(601,40)])
            else:
                accepted = s["generation"] == 40
                if accepted:
                    c.drive(601)
            moved = c.powered(602)
            assert accepted == moved == (policy == "epoch_only")
            c.record("old_after_neutral",602,accepted=accepted,moved=moved)
            results[f"{policy}_neutral_at_cutoff"] = c.rows
        # Server receipt-origin deadline cannot be extended by late consume.
        # An accepted 499ms-old receipt has only 1ms remaining, no motion
        # after the cutoff (even though native manual() sets now+500).
        c = new()
        g = Guard(c)
        assert g.step(599,[(100,40)])
        g.step(600)
        s = c.record("receipt_age_500",600)
        assert not s["driver"] and s["generation"] == 41
        results["receipt_origin_no_extension"] = c.rows
        c = new()
        g = Guard(c)
        assert not g.step(600,[(100,40)])
        assert not c.state(600)["driver"]
        results["stale_first_receipt_at_500"] = [c.record("reject",600)]
        # Residual limit: unseen old input received while idle, valid
        # generation, no earlier accepted hold to expire. No server-clock
        # information separates this from a genuinely fresh press.
        c = new()
        g = Guard(c)
        assert g.step(1000, [(1000, 40)])
        assert c.powered(1001)
        results["unseen_first_press_counterexample"] = [c.record("accepted_indistinguishable",1001)]
        # Residual limit: old second press after ordinary neutral, without
        # timeout, still shares current generation. Expiry epoch alone
        # cannot disambiguate; stronger protocol is a separate design.
        g.step(1010, zero=True)
        assert g.step(1020, [(1020, 40)])
        assert c.powered(1021)
        results["ordinary_neutral_counterexample"] = [c.record("accepted_indistinguishable",1021)]
        return results
    finally:
        for c in cars:
            lib.car_destroy(c.ptr)


def main():
    manifest = json.loads((BUILD/"manifest.json").read_text()) if (BUILD/"manifest.json").exists() else build()
    dll_dir = os.add_dll_directory(str(compiler().parent)) if os.name == "nt" else None
    try:
        lib = ct.CDLL(manifest["library"])
        lib.car_create.argtypes = [ct.c_uint]
        lib.car_create.restype = ct.c_void_p
        lib.car_destroy.argtypes = [ct.c_void_p]
        lib.car_event.argtypes = [ct.c_void_p] + [ct.c_uint]*5 + [ct.c_uint64]
        lib.car_event.restype = ct.c_int
        lib.car_state.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_uint, ct.c_uint64]
        results = run(lib)
        out = ROOT/"build/lease_lab/epoch_race.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(dict(model="native Control + explicit host policy; no ESP", source_sha256=manifest["source_sha256"], cases=results), indent=2), encoding="utf-8")
        print(f"PASS {len(results)} cases (includes intentional counterexamples): {out}")
    finally:
        if dll_dir:
            dll_dir.close()


if __name__ == "__main__":
    main()
