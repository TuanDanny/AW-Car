
"""Simulate Motion's actual avoidance/Control code, with synthetic echo and SPI timing."""
from __future__ import annotations

import argparse
import csv
import ctypes as ct
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path

from build_host import build, compiler

CHANNELS = ("U19", "U20", "U21")
PHASES = ("idle", "forward", "waiting", "turning", "recheck")
ACTIONS = {0: "neutral", 1: "forward", 9: "pivot_left", 10: "pivot_right"}


class Native:
    def __init__(self):
        import os

        self.dll_dir = os.add_dll_directory(str(compiler().parent)) if os.name == "nt" else None
        self.dll = ct.CDLL(build(run=False)["library"])
        self.dll.avoid_create.restype = ct.c_void_p
        for method in ("avoid_destroy", "avoid_sensor", "avoid_next_sensor"):
            getattr(self.dll, method).argtypes = [ct.c_void_p]
        self.dll.avoid_sensor.restype = ct.c_uint
        self.dll.avoid_step.argtypes = [
            ct.c_void_p, ct.c_uint64, ct.c_int, ct.c_bool, ct.POINTER(ct.c_uint32),
            ct.POINTER(ct.c_uint64), ct.POINTER(ct.c_int),
        ]
        timing = (ct.c_uint * 2)()
        self.dll.avoid_timing(timing)
        self.slot_ms = math.ceil(timing[0] / 1000) + 1
        self.echo_timeout_ms = math.ceil(timing[1] / 1000)


@dataclass(frozen=True)
class Scenario:
    name: str
    change_at: int = 475
    obstructed: tuple[int, int, int] = (400, 900, 350)
    recovery_at: int = 10000
    disconnect_at: int = 10000
    release_at: int = 10000
    ack_gap: tuple[int, int] = (0, 0)
    freeze_front: bool = False

    def range_mm(self, sensor, now):
        if self.change_at <= now < self.recovery_at:
            return self.obstructed[sensor]
        return (1200, 850, 750)[sensor]


def simulate(native, case, duration=2200):
    dll = native.dll
    fixture = dll.avoid_create()
    distances = (ct.c_uint32 * 3)()
    timestamps = (ct.c_uint64 * 3)()
    outputs = (ct.c_int * 7)()
    events, commands = [], []
    echo_at = echo_sensor = echo_mm = None
    next_trigger = 1
    pending_advance = False
    last_tick = last_state = None
    try:
        for now in range(1, duration + 1):
            published = echo_at == now
            if published:
                distances[echo_sensor], timestamps[echo_sensor] = echo_mm, now * 1000
                events.append((now, "sample", CHANNELS[echo_sensor], echo_mm))
            if now == next_trigger:
                if pending_advance:
                    dll.avoid_next_sensor(fixture)
                echo_sensor = dll.avoid_sensor(fixture)
                echo_mm = case.range_mm(echo_sensor, now)
                flight = min(native.echo_timeout_ms, math.ceil(2 * echo_mm / 343))
                echo_at = now + (flight if echo_mm else native.echo_timeout_ms)
                if echo_sensor == 0 and case.freeze_front and now >= case.change_at:
                    echo_at = None
                events.append((now, "trigger", CHANNELS[echo_sensor], echo_mm))
                pending_advance = True
                next_trigger += native.slot_ms
            input_duty = -1
            if now == case.release_at:
                input_duty = 0
            elif 100 <= now < min(case.disconnect_at, case.release_at) and now % 50 == 0:
                input_duty = 64  # Default Web minimum. Firmware applies its own cap.
            if published or input_duty != -1 or last_tick is None or now - last_tick >= 5:
                spi_ok = not case.ack_gap[0] <= now < case.ack_gap[1]
                dll.avoid_step(fixture, now * 1000, input_duty, spi_ok, distances, timestamps, outputs)
                phase, action, left, right, driver, ack_left, ack_right = outputs
                state = (PHASES[phase], ACTIONS[action], left, right, driver, ack_left, ack_right)
                if state != last_state:
                    commands.append((now, *state))
                    last_state = state
                last_tick = now
    finally:
        dll.avoid_destroy(fixture)
    return events, commands


def first_command(trace, predicate):
    return next((row for row in trace if predicate(row)), None)


def verified_cases(native):
    cases = [
        (Scenario("left_open"), "pivot_left"),
        (Scenario("right_open", obstructed=(400, 450, 900)), "pivot_right"),
        (Scenario("both_choose_wider_right", obstructed=(400, 700, 950)), "pivot_right"),
        (Scenario("left_missing_choose_right", obstructed=(400, 0, 900)), "pivot_right"),
        (Scenario("both_blocked", obstructed=(500, 500, 450)), None),
        (Scenario("front_at_200", obstructed=(200, 900, 900)), None),
        (Scenario("front_no_echo", obstructed=(0, 900, 850)), None),
        (Scenario("front_stale", freeze_front=True), None),
        (Scenario("wait_for_fpga_ack", ack_gap=(500, 920)), "pivot_left"),
        (Scenario("obstacle_clears", recovery_at=1100), "pivot_left"),
        (Scenario("lease_lost_during_turn", disconnect_at=850), "pivot_left"),
        (Scenario("release_during_turn", release_at=856), "pivot_left"),
    ]
    results = []
    for case, expected_turn in cases:
        events, trace = simulate(native, case)
        assert first_command(trace, lambda row: row[2] == "forward" and row[3] > 0), case
        stop = first_command(trace, lambda row: row[0] >= case.change_at and row[1] == "waiting"
                             and row[3:6] == (0, 0, 0))
        assert stop, (case, trace)
        turn = first_command(trace, lambda row: row[2].startswith("pivot"))
        assert (turn[2] if turn else None) == expected_turn, (case, trace)
        if turn:
            assert turn[0] - stop[0] >= 250, (case, trace)
            if case.ack_gap != (0, 0):
                assert turn[0] >= case.ack_gap[1], (case, trace)
            assert all(row[3] >= 0 and row[4] >= 0 for row in trace), (case, trace)
        if case.recovery_at < 2200:
            assert first_command(trace, lambda row: row[0] >= case.recovery_at and row[2] == "forward"), case
        if case.release_at < 2200:
            assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= case.release_at), case
        cutoff = math.ceil((case.disconnect_at + 149) / 5) * 5
        if case.disconnect_at < 2200:
            assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= cutoff), case
        starts = [row[0] for i, row in enumerate(trace) if row[1] == "turning"
                  and (i == 0 or trace[i - 1][1] != "turning")]
        if case.recovery_at >= 2200:
            assert len(starts) <= 3, (case, starts)
        for start in starts:
            end = first_command(trace, lambda row: row[0] > start and row[1] != "turning")
            assert end and end[0] - start <= 185, (case, start, end)
        results.append((case, events, trace, stop[0], turn[0] if turn else None))
    return results


def run(output):
    native = Native()
    results = verified_cases(native)
    delays = {}
    for mode, obstacle in (("near_at_500mm", (500, 900, 400)), ("front_no_echo", (0, 900, 400))):
        runs = []
        for at in range(400, 400 + 2 * native.slot_ms):
            _, trace = simulate(native, Scenario(mode, change_at=at, obstructed=obstacle), duration=730)
            stopped = first_command(trace, lambda row: row[0] >= at and row[1] == "waiting"
                                    and row[3:6] == (0, 0, 0))
            assert stopped, (mode, at)
            runs.append(stopped[0] - at)
        delays[mode] = {"cases": len(runs), "min_ms": min(runs), "max_ms": max(runs)}
    worst_s = delays["near_at_500mm"]["max_ms"] / 1000
    # Constant speed until zero command, then assumed constant deceleration.
    # This deliberately does not claim that duty predicts measured vehicle speed.
    stopping_examples = []
    for speed in (0.25, 0.5, 1.0, 1.5):
        for decel in (0.5, 1.0, 2.0):
            reaction = speed * worst_s
            coast = speed ** 2 / (2 * decel)
            stopping_examples.append({
                "speed_m_s": speed, "assumed_deceleration_m_s2": decel,
                "before_zero_mm": round(reaction * 1000), "coast_mm": round(coast * 1000),
                "total_mm": round((reaction + coast) * 1000),
            })
    output.mkdir(parents=True, exist_ok=True)
    for case, events, trace, _, _ in results:
        with (output / (case.name + "_motion.csv")).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(("ms", "phase", "action", "left", "right", "driver", "ack_left", "ack_right"))
            writer.writerows(trace)
        with (output / (case.name + "_sonar.csv")).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(("ms", "event", "sensor", "mm"))
            writer.writerows(events)
    summary = {
        "model": "Native FrontAvoidance, UltrasonicSchedule and Control driven by synthetic events",
        "nominal_slot_ms": native.slot_ms, "sweeps": delays,
        "cases": [dict(asdict(case), stop_ms=stop, turn_ms=turn) for case, _, _, stop, turn in results],
        "stopping_examples": stopping_examples,
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"scenarios_passed": len(results), "sweeps": delays, "report": str(output / "summary.json")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/front-avoidance"))
    run(parser.parse_args().output)
