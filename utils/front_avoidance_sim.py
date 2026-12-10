
"""Simulate Motion's actual avoidance/Control code, with synthetic echo and SPI timing."""
from __future__ import annotations

import argparse
import csv
import ctypes as ct
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path

from build_host import build, compiler

CHANNELS = ("U19", "U20", "U21")
PHASES = ("idle", "forward", "waiting", "turning", "recheck", "lease_expired", "ack_lost",
          "search_step", "search_settle", "search_timeout", "search_blocked", "guarded", "guard_blocked")
ACTIONS = dict(enumerate(("neutral", "forward", "backward", "left", "right", "forward_left",
                          "forward_right", "backward_left", "backward_right", "pivot_left", "pivot_right")))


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
            ct.POINTER(ct.c_uint64), ct.c_uint64, ct.c_uint64, ct.c_uint, ct.c_bool, ct.c_uint,
            ct.POINTER(ct.c_int),
        ]
        timing = (ct.c_uint * 3)()
        self.dll.avoid_timing(timing)
        self.slot_ms = math.ceil(timing[0] / 1000) + 1
        self.echo_timeout_ms = math.ceil(timing[1] / 1000)
        self.rear_slot_ms = 33 + timing[2]  # Assumed 33 ms ranging plus firmware pause.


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
    rear_mm: int = 0
    no_echo_after: int = 10000
    freeze_after: int = 10000
    search_coast_ms: int = 200
    gyro_fails_at: int = 10000
    requested: int = 1
    avoid_enabled: bool = True
    clearance_mm: int = 500
    clearance_change_at: int = 10000
    new_clearance_mm: int = 700
    rear_change_at: int = 10000
    rear_changed_mm: int = 0
    rear_freeze_at: int = 10000
    press_at: int = 100
    heartbeat_gap: tuple[int, int] = (0, 0)
    duty: int = 64
    action_switch_at: int = 10000
    requested_after_switch: int = 1

    def range_mm(self, sensor, now):
        if sensor == 0 and now >= self.no_echo_after:
            return 0
        if self.change_at <= now < self.recovery_at:
            return self.obstructed[sensor]
        return (1200, 850, 750)[sensor]


def simulate(native, case, duration=2200):
    dll = native.dll
    fixture = dll.avoid_create()
    distances = (ct.c_uint32 * 4)()
    timestamps = (ct.c_uint64 * 4)()
    outputs = (ct.c_int * 7)()
    events, commands = [], []
    echo_at = echo_sensor = echo_mm = fired_at = None
    gyro_at = prior_quiet = last_quiet = 0
    last_spin = -10000
    next_trigger = 1
    pending_advance = False
    last_tick = last_state = None
    try:
        for now in range(1, duration + 1):
            published = echo_at == now
            if published:
                distances[echo_sensor], timestamps[echo_sensor] = echo_mm, fired_at * 1000
                events.append((now, "sample", CHANNELS[echo_sensor], echo_mm))
            rear_published = now >= 34 and (now - 34) % native.rear_slot_ms == 0 and now < case.rear_freeze_at
            if rear_published:
                started = now - 33
                distances[3] = case.rear_changed_mm if started >= case.rear_change_at else case.rear_mm
                timestamps[3] = started * 1000
                if case.requested != 1:
                    events.append((now, "sample", "VL53L0X", distances[3]))
            if now % 100 == 0 and now < case.gyro_fails_at:
                gyro_at = now
                prior_quiet = last_quiet if now - last_spin > case.search_coast_ms else 0
                last_quiet = now if now - last_spin > case.search_coast_ms else 0
            if now == next_trigger:
                if pending_advance:
                    dll.avoid_next_sensor(fixture)
                echo_sensor = dll.avoid_sensor(fixture)
                echo_mm = case.range_mm(echo_sensor, now)
                fired_at = now
                flight = min(native.echo_timeout_ms, math.ceil(2 * echo_mm / 343))
                echo_at = now + (flight if echo_mm else native.echo_timeout_ms)
                if echo_sensor == 0 and ((case.freeze_front and now >= case.change_at) or now >= case.freeze_after):
                    echo_at = None
                events.append((now, "trigger", CHANNELS[echo_sensor], echo_mm))
                pending_advance = True
                next_trigger += native.slot_ms
            input_duty = -1
            if now == case.release_at:
                input_duty = 0
            elif (case.press_at <= now < min(case.disconnect_at, case.release_at) and (now % 50 == 0 or now == case.action_switch_at) and
                  not case.clearance_change_at <= now < case.clearance_change_at + 100 and
                  not case.heartbeat_gap[0] <= now < case.heartbeat_gap[1]):
                input_duty = case.duty  # Web setting after mapping to PWM.
            if published or (rear_published and case.requested != 1) or now == case.clearance_change_at or input_duty != -1 or last_tick is None or now - last_tick >= 5:
                spi_ok = not case.ack_gap[0] <= now < case.ack_gap[1]
                requested = case.requested_after_switch if now >= case.action_switch_at else case.requested
                dll.avoid_step(fixture, now * 1000, input_duty, spi_ok, distances, timestamps,
                               gyro_at * 1000, prior_quiet * 1000, requested, case.avoid_enabled,
                               case.new_clearance_mm if now >= case.clearance_change_at else case.clearance_mm, outputs)
                phase, action, left, right, driver, ack_left, ack_right = outputs
                if ACTIONS[action] == "right" and (left or right):
                    last_spin = now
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


def verified_drive_and_lease(native):
    # Both modes must produce the same user-selected effort and startup envelope
    # on a clear path, in both directions.  Auto-search retains its own cap.
    for action in (1, 2):
        traces = []
        for enabled in (False, True):
            case = Scenario("clear", requested=action, avoid_enabled=enabled,
                            change_at=10000, rear_mm=1000)
            _, trace = simulate(native, case, 700)
            moving = [row for row in trace if row[2] == ACTIONS[action] and row[5]]
            assert moving and max(abs(row[3]) for row in moving) > 864, (case, trace)
            traces.append(moving)
        # Different sensor schedules can wake the control loop on different
        # milliseconds. Compare at the common 50 ms command ticks.
        for at in (150, 200, 300, 400, 500, 600):
            values = [next(row[3:5] for row in trace if row[0] == at) for trace in traces]
            assert values[0] == values[1], (action, at, values)
    base = Scenario("heartbeat", change_at=10000, rear_mm=1000)
    _, short = simulate(native, replace(base, heartbeat_gap=(500, 650)), 1000)
    assert not any(row[1] == "lease_expired" for row in short), short
    _, long = simulate(native, replace(base, heartbeat_gap=(500, 700)), 1000)
    expired = first_command(long, lambda row: row[1] == "lease_expired")
    assert expired and expired[0] == 700 and expired[3:6] == (0, 0, 0), long
    assert all(row[3:6] == (0, 0, 0) for row in long if row[0] >= expired[0]), long


def verified_action_switch(native):
    result = {}
    # Sweep a complete four-slot front-priority cycle for each transition.
    for initial, actions in ((1, (3, 4, 5, 6)), (2, (3, 4, 7, 8))):
        for action in actions:
            delays = []
            for at in range(500, 500 + 4 * native.slot_ms):
                case = Scenario('action_switch', requested=initial, change_at=10000, rear_mm=900,
                                action_switch_at=at, requested_after_switch=action)
                _, trace = simulate(native, case, at + 350)
                blocked = first_command(trace, lambda row: row[0] >= at and row[1] == 'guard_blocked')
                moving = first_command(trace, lambda row: row[0] >= at and row[2] == ACTIONS[action]
                                       and row[5] and (row[3] or row[4]))
                assert not blocked and moving, (case, blocked, moving)
                delays.append(moving[0] - at)
            result[ACTIONS[initial] + '_to_' + ACTIONS[action]] = dict(cases=len(delays), min_ms=min(delays), max_ms=max(delays))
    # Releasing during acquisition must not replay when fresh samples arrive.
    case = Scenario('switch_release', change_at=10000, rear_mm=900,
                    action_switch_at=529, requested_after_switch=4, release_at=550)
    _, trace = simulate(native, case, 1000)
    assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= case.release_at), trace
    return result


def verified_cases(native):
    cases = [
        (Scenario("left_open"), "pivot_left"),
        (Scenario("right_open", obstructed=(400, 450, 900)), "pivot_right"),
        (Scenario("both_choose_wider_right", obstructed=(400, 700, 950)), "pivot_right"),
        (Scenario("left_missing_choose_right", obstructed=(400, 0, 900)), "pivot_right"),
        (Scenario("both_blocked", obstructed=(500, 500, 450)), None),
        (Scenario("front_at_200", obstructed=(200, 900, 900)), None),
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
        cutoff = math.ceil((case.disconnect_at + 249) / 5) * 5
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


def verified_search(native):
    # Three side-pivot attempts precede a scan; both sides must remain above
    # the selected threshold for an in-place search spin.
    base = Scenario("search_timeout", obstructed=(400, 700, 600), rear_mm=0)
    _, baseline = simulate(native, base, 6500)
    search_at = first_command(baseline, lambda row: row[1] == "search_settle")[0]
    spin_at = first_command(baseline, lambda row: row[1] == "search_step")[0]
    duty_at = first_command(baseline, lambda row: row[2] == "right" and row[5] and row[3])[0]
    stopped_at = first_command(baseline, lambda row: row[0] > spin_at and row[1] == "search_settle")[0]
    cases = [
        (base, "search_timeout", 3),
        (replace(base, name="search_full_user_duty", duty=100), "search_timeout", 3),
        (replace(base, name="search_rest_then_open", recovery_at=spin_at + 10), "forward", 1),
        (replace(base, name="search_no_echo_before_step", no_echo_after=spin_at - 100), "forward", 0),
        (replace(base, name="search_no_echo_after_step", no_echo_after=stopped_at + 10), "forward", 1),
        (replace(base, name="search_frozen_old_range", freeze_after=spin_at + 5), "forward", 1),
        (replace(base, name="search_missing_gyro", gyro_fails_at=spin_at + 25), "search_timeout", 1),
        (replace(base, name="search_no_rest", search_coast_ms=2200, recovery_at=spin_at + 10), "search_timeout", 1),
        (replace(base, name="search_release_mid_step", release_at=duty_at + 12), "idle", 1),
        (replace(base, name="search_release_mid_scan", release_at=stopped_at + 25), "idle", 1),
        (replace(base, name="search_spi_loss", ack_gap=(duty_at + 8, stopped_at + 100)), "ack_lost", 1),
        (replace(base, name="search_rear_too_close", rear_mm=20), "search_timeout", 3),
        (replace(base, name="search_sides_blocked", obstructed=(400, 410, 420)), "waiting", 0),
        (replace(base, name="search_one_side_at_threshold", obstructed=(400, 500, 600)), "recheck", 0),
        (replace(base, name="search_30cm", clearance_mm=300, obstructed=(240, 450, 400)), "search_timeout", 3),
        (replace(base, name="search_open_after_timeout", recovery_at=search_at + 2100), "search_timeout", 3),
    ]
    results = []
    for case, final_phase, expected_steps in cases:
        events, trace = simulate(native, case, search_at + 2300)
        assert trace[-1][1] == final_phase, (case, trace)
        begins = [row[0] for i, row in enumerate(trace) if row[1] == "search_step" and trace[i - 1][1] != "search_step"]
        assert len(begins) == expected_steps, (case, begins)
        target = math.floor(1350 * case.duty / 100 + 0.5)
        for begin in begins:
            end = first_command(trace, lambda row: row[0] > begin and row[1] != "search_step")
            assert end and end[0] - begin <= 80 and end[3:6] == (0, 0, 0), (case, begin, end)
            assert any(row[3:5] == (target, -target) for row in trace if begin <= row[0] < end[0]), case
            assert all(row[3:5] in ((0, 0), (target, -target)) for row in trace if begin <= row[0] < end[0]), case
        if final_phase == "search_timeout":
            cutoff = first_command(trace, lambda row: row[1] == final_phase)
            started = first_command(trace, lambda row: row[1] == "search_settle")
            assert 2000 <= cutoff[0] - started[0] <= 2005, (case, started, cutoff)
            assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= cutoff[0]), case
        if final_phase == "ack_lost":
            cutoff = first_command(trace, lambda row: row[1] == final_phase)
            assert 45 <= cutoff[0] - case.ack_gap[0] <= 55, (case, cutoff)
        if case.release_at < search_at + 2300:
            cut = first_command(trace, lambda row: row[0] >= case.release_at)
            assert cut[0] == case.release_at and cut[3:6] == (0, 0, 0), (case, cut)
        if final_phase == "forward" and begins:
            resumed = first_command(trace, lambda row: row[0] > stopped_at and row[1] == "forward")
            assert resumed and resumed[0] >= stopped_at + 300, (case, resumed)
        results.append((case, events, trace, stopped_at if begins else None, begins[0] if begins else None))

    for release in range(duty_at + 1, stopped_at):
        _, trace = simulate(native, replace(base, release_at=release), stopped_at + 100)
        cut = first_command(trace, lambda row: row[0] >= release)
        assert cut[0] == release and all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= release), release
    return results, stopped_at - duty_at - 1


def verified_clearance(native):
    results = []
    for limit in (300, 400, 500, 600, 700):
        for requested in (1, 2, 9, 10):
            for offset in (-1, 0, 1):
                value = limit + offset
                ranges = {1: (value, 900, 900), 9: (900, value, 900), 10: (900, 900, value)}.get(requested, (900, 900, 900))
                case = Scenario(f"limit_{limit}_{ACTIONS[requested]}_{offset:+}", requested=requested,
                                clearance_mm=limit, change_at=1, obstructed=ranges,
                                rear_mm=value if requested == 2 else 900, press_at=250)
                events, trace = simulate(native, case, 700)
                moved = first_command(trace, lambda row: row[2] == ACTIONS[requested] and (row[3] or row[4]))
                assert bool(moved) == (offset > 0), (case, trace)
                results.append((case, events, trace, None, None))
    reverse = Scenario("reverse", requested=2, rear_mm=900)
    for name, change, phase in (
        ("reverse_too_close", dict(rear_change_at=501, rear_changed_mm=500), "guard_blocked"),
        ("reverse_link_timeout", dict(disconnect_at=501), "lease_expired"),
        ("reverse_ack_lost", dict(ack_gap=(501, 701)), "ack_lost"),
        ("reverse_release", dict(release_at=501), "idle"),
        ("reverse_raised_threshold", dict(rear_mm=650, clearance_change_at=510), "guard_blocked"),
    ):
        case = replace(reverse, name=name, **change)
        events, trace = simulate(native, case, 1200)
        assert first_command(trace, lambda row: row[2] == "backward" and row[3] < -608 and row[4] < -608 and row[5] == 1), (case, trace)
        stopped = first_command(trace, lambda row: row[0] >= 501 and row[3:6] == (0, 0, 0))
        assert stopped and trace[-1][1] == phase, (case, trace)
        assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= stopped[0]), (case, trace)
        if case.clearance_change_at < 1200:
            assert stopped[0] == case.clearance_change_at, (case, trace)
        results.append((case, events, trace, stopped[0], None))

    for requested, ranges, rear, allowed in (
        (3, (900, 900, 900), 500, True),
        (4, (900, 900, 400), 900, False),
        (5, (500, 900, 900), 900, False),
        (6, (900, 900, 600), 900, True),
        (7, (900, 900, 0), 900, True),
        (7, (0, 0, 900), 900, True),
        (8, (0, 900, 0), 900, True),
        (3, (0, 900, 900), 0, True),
        (4, (0, 900, 900), 0, True),
        (8, (900, 900, 900), 500, False),
        (8, (900, 900, 900), 700, True),
    ):
        case = Scenario(f"direction_{requested}_{len(results)}", requested=requested, press_at=250,
                        change_at=1, obstructed=ranges, rear_mm=rear)
        events, trace = simulate(native, case, 900)
        moved = first_command(trace, lambda row: row[2] == ACTIONS[requested] and row[5])
        assert bool(moved) == allowed, (case, trace)
        results.append((case, events, trace, None, None))
    # While held, each side is safety-relevant for both spin directions.
    for requested in (3, 4):
        for bad_side in (1, 2):
            for value in (500,):
                ranges = [900, 900, 900]
                ranges[bad_side] = value
                case = Scenario(f"spin_{requested}_side_{bad_side}_value_{value}", requested=requested,
                                press_at=250, change_at=501, obstructed=tuple(ranges), rear_mm=0)
                events, trace = simulate(native, case, 1150)
                assert first_command(trace, lambda row: row[2] == ACTIONS[requested] and row[5]), (case, trace)
                stopped = first_command(trace, lambda row: row[0] >= 501 and row[1] == 'guard_blocked')
                assert stopped and stopped[3:6] == (0, 0, 0), (case, trace)
                assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= stopped[0]), case
                results.append((case, events, trace, stopped[0], None))
    for requested in (1, 2, 3, 4):
        for enabled in (False, True):
            case = Scenario(f"manual_{ACTIONS[requested]}_avoid_{enabled}", requested=requested,
                            change_at=1, obstructed=(0, 0, 0), rear_mm=0, avoid_enabled=enabled,
                            release_at=525)
            events, trace = simulate(native, case, 750)
            moving = [row for row in trace if row[2] == ACTIONS[requested] and (row[3] or row[4])]
            assert moving, (case, trace)
            assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= case.release_at), (case, trace)
            if moving:
                assert max(max(abs(row[3]), abs(row[4])) for row in moving) > 608, (case, trace)
            results.append((case, events, trace, case.release_at, None))
    rear_sweeps = {}
    for name, value in (("obstacle_at_limit", 500),):
        delays = []
        for at in range(500, 500 + native.rear_slot_ms):
            case = replace(reverse, rear_change_at=at, rear_changed_mm=value)
            _, trace = simulate(native, case, 1050)
            halt = first_command(trace, lambda row: row[1] == "guard_blocked")
            assert halt and halt[3:6] == (0, 0, 0), (case, trace)
            delays.append(halt[0] - at)
        rear_sweeps[name] = dict(cases=len(delays), min_ms=min(delays), max_ms=max(delays))
    spin_sweeps = {}
    for side in (1, 2):
        for name, value in (("at_limit", 500),):
            delays = []
            for at in range(500, 500 + 3 * native.slot_ms):
                ranges = [900, 900, 900]
                ranges[side] = value
                case = Scenario(f"spin_side_{side}_{name}", requested=4, press_at=250,
                                change_at=at, obstructed=tuple(ranges), rear_mm=0)
                _, trace = simulate(native, case, 1100)
                halt = first_command(trace, lambda row: row[0] >= at and row[1] == "guard_blocked")
                assert halt and halt[3:6] == (0, 0, 0), (case, trace)
                delays.append(halt[0] - at)
            spin_sweeps[f"side_{side}_{name}"] = dict(cases=len(delays), min_ms=min(delays), max_ms=max(delays))
    return results, rear_sweeps, spin_sweeps


def verified_missing_during_motion(native):
    cases = 0
    for action in range(1, 9):
        for sensor in range(4):
            ranges = [900, 900, 900]
            changes = {}
            if sensor < 3:
                ranges[sensor] = 0
            else:
                changes = dict(rear_change_at=501, rear_changed_mm=0)
            case = Scenario(f"missing_{action}_{sensor}", requested=action, press_at=250,
                            change_at=501, obstructed=tuple(ranges), rear_mm=900, **changes)
            _, trace = simulate(native, case, 1100)
            assert first_command(trace, lambda row: row[0] < 501 and row[2] == ACTIONS[action] and row[5]), case
            assert first_command(trace, lambda row: row[0] >= 800 and row[2] == ACTIONS[action] and row[5]), case
            assert not first_command(trace, lambda row: row[0] >= 501 and row[1] == 'guard_blocked'), case
            cases += 1
    return cases


def run(output):
    native = Native()
    missing_cases = verified_missing_during_motion(native)
    verified_drive_and_lease(native)
    action_switch_sweeps = verified_action_switch(native)
    results = verified_cases(native)
    clearance_results, rear_sweeps, spin_sweeps = verified_clearance(native)
    results.extend(clearance_results)
    search_results, release_cases = verified_search(native)
    results.extend(search_results)
    delays = {}
    for mode, obstacle in (("near_at_500mm", (500, 900, 400)),):
        runs = []
        for at in range(400, 400 + 2 * native.slot_ms):
            _, trace = simulate(native, Scenario(mode, change_at=at, obstructed=obstacle), duration=730)
            stopped = first_command(trace, lambda row: row[0] >= at and row[1] == "waiting"
                                    and row[3:6] == (0, 0, 0))
            assert stopped, (mode, at)
            runs.append(stopped[0] - at)
        delays[mode] = {"cases": len(runs), "min_ms": min(runs), "max_ms": max(runs)}
    gap = Scenario("spi_ack_lost_while_forward", change_at=10000, ack_gap=(410, 650))
    events, trace = simulate(native, gap)
    stopped = first_command(trace, lambda row: row[1] == "ack_lost")
    assert stopped and 50 <= stopped[0] - gap.ack_gap[0] <= 55, trace
    assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= stopped[0]), trace
    results.append((gap, events, trace, stopped[0], None))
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
        "search_cases": len(search_results), "search_release_phases": release_cases,
        "missing_during_motion_cases": missing_cases,
        "clearance_cases": len(clearance_results), "rear_sweeps": rear_sweeps, "spin_sweeps": spin_sweeps,
        "action_switch_sweeps": action_switch_sweeps,
        "cases": [dict(asdict(case), stop_ms=stop, turn_ms=turn) for case, _, _, stop, turn in results],
        "stopping_examples": stopping_examples,
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"scenarios_passed": len(results), "search_cases": len(search_results),
                      "search_release_phases": release_cases, "sweeps": delays,
                      "clearance_cases": len(clearance_results), "rear_sweeps": rear_sweeps, "spin_sweeps": spin_sweeps,
                      "action_switch_sweeps": action_switch_sweeps,
                      "report": str(output / "summary.json")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/front-avoidance"))
    run(parser.parse_args().output)
