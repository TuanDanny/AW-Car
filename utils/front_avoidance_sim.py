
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
          "search_step", "search_settle", "search_timeout", "search_blocked", "guarded", "guard_blocked",
          "search_probe", "search_reverse")
ACTIONS = dict(enumerate(("neutral", "forward", "backward", "left", "right", "forward_left",
                          "forward_right", "backward_left", "backward_right", "pivot_left", "pivot_right")))


class Native:
    def __init__(self):
        import os

        self.dll_dir = os.add_dll_directory(str(compiler().parent)) if os.name == "nt" else None
        self.dll = ct.CDLL(build(run=False)["library"])
        self.dll.avoid_create.restype = ct.c_void_p
        for method in ("avoid_destroy", "avoid_sensor", "avoid_next_sensor", "avoid_cancel", "avoid_control"):
            getattr(self.dll, method).argtypes = [ct.c_void_p]
        self.dll.avoid_sensor.restype = ct.c_uint
        self.dll.avoid_control.restype = ct.c_void_p
        self.dll.avoid_cancel.restype = None
        self.dll.car_event.argtypes = [ct.c_void_p, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_uint64]
        self.dll.car_event.restype = ct.c_int
        self.dll.avoid_step.argtypes = [
            ct.c_void_p, ct.c_uint64, ct.c_int, ct.c_bool, ct.POINTER(ct.c_uint32),
            ct.POINTER(ct.c_uint64), ct.c_uint64, ct.c_uint64, ct.c_uint, ct.c_bool, ct.c_uint,
            ct.POINTER(ct.c_int),
        ]
        timing = (ct.c_uint * 3)()
        self.dll.avoid_timing(timing)
        self.slot_ms = math.ceil(timing[0] / 1000) + 1
        self.echo_timeout_us = timing[1]
        self.echo_timeout_ms = math.ceil(timing[1] / 1000)
        self.rear_slot_ms = 33 + timing[2]  # Assumed 33 ms ranging plus firmware pause.


@dataclass(frozen=True)
class Scenario:
    name: str
    change_at: int = 475
    obstructed: tuple[int, int, int] = (400, 900, 350)
    recovered_ranges: tuple[int, int, int] = (1200, 850, 750)
    recovery_at: int = 10000
    disconnect_at: int = 10000
    release_at: int = 10000
    stop_at: int = 10000
    ack_gap: tuple[int, int] = (0, 0)
    freeze_front: bool = False
    rear_mm: int = 0
    no_echo_after: int = 10000
    front_transient: tuple[int, int, int] = (0, 0, 0)
    freeze_after: int = 10000
    search_coast_ms: int = 200
    gyro_fails_at: int = 10000
    gyro_recovers_at: int = 1000000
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
    # Scheduled reported ranges; the same trace can represent real obstacle
    # motion or persistent sensor error. Neither is a pose measurement.
    range_changes: tuple[tuple[int, int, int], ...] = ()

    def range_mm(self, sensor, now):
        for at, channel, mm in reversed(self.range_changes):
            if channel == sensor and now >= at:
                return mm
        if sensor == 0 and self.front_transient[0] <= now < self.front_transient[1]:
            return self.front_transient[2]
        if sensor == 0 and now >= self.no_echo_after:
            return 0
        if now < self.change_at:
            return (1200, 850, 750)[sensor]
        if now < self.recovery_at:
            return self.obstructed[sensor]
        return self.recovered_ranges[sensor]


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
                distances[3] = next((mm for at, channel, mm in reversed(case.range_changes)
                                     if channel == 3 and started >= at),
                                    case.rear_changed_mm if started >= case.rear_change_at else case.rear_mm)
                timestamps[3] = started * 1000
                events.append((now, "sample", "VL53L0X", distances[3]))
            if now % 100 == 0 and (now < case.gyro_fails_at or now >= case.gyro_recovers_at):
                gyro_at = now
                prior_quiet = last_quiet if now - last_spin > case.search_coast_ms and now-last_quiet<=150 else 0
                last_quiet = now if now - last_spin > case.search_coast_ms else 0
            if now == next_trigger:
                if pending_advance:
                    dll.avoid_next_sensor(fixture)
                echo_sensor = dll.avoid_sensor(fixture)
                echo_mm = case.range_mm(echo_sensor, now)
                fired_at = now
                flight = math.ceil(2 * echo_mm / 343)
                if not echo_mm or 2000 * echo_mm > 343 * native.echo_timeout_us:
                    echo_mm = 0
                    flight = native.echo_timeout_ms
                echo_at = now + flight
                if echo_sensor == 0 and ((case.freeze_front and now >= case.change_at) or now >= case.freeze_after):
                    echo_at = None
                events.append((now, "trigger", CHANNELS[echo_sensor], echo_mm))
                pending_advance = True
                next_trigger += native.slot_ms
            input_duty = -1
            if now == case.stop_at:
                # Explicit STOP, mirroring the fixture's browser handler:
                # cancel reflex and advance Control generation, not just neutral.
                dll.avoid_cancel(fixture)
                assert dll.car_event(dll.avoid_control(fixture), 3, 2, 0, 0, 0, now)
                input_duty = 0
            elif now == case.release_at:
                input_duty = 0
            elif (case.press_at <= now < min(case.disconnect_at, case.release_at, case.stop_at) and (now % 50 == 0 or now == case.action_switch_at) and
                  not case.clearance_change_at <= now < case.clearance_change_at + 100 and
                  not case.heartbeat_gap[0] <= now < case.heartbeat_gap[1]):
                input_duty = case.duty  # Web setting after mapping to PWM.
            if published or rear_published or now % 100 == 0 or now == case.clearance_change_at or input_duty != -1 or last_tick is None or now - last_tick >= 5:
                spi_ok = not case.ack_gap[0] <= now < case.ack_gap[1]
                requested = case.requested_after_switch if now >= case.action_switch_at else case.requested
                dll.avoid_step(fixture, now * 1000, input_duty, spi_ok, distances, timestamps,
                               gyro_at * 1000, prior_quiet * 1000, requested, case.avoid_enabled,
                               case.new_clearance_mm if now >= case.clearance_change_at else case.clearance_mm, outputs)
                phase, action, left, right, driver, ack_left, ack_right = outputs
                if ACTIONS[action] in ("left", "right", "backward") and (left or right):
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
            values = [next(row[3:5] for row in reversed(trace) if row[0] <= at) for trace in traces]
            assert values[0] == values[1], (action, at, values)
    base = Scenario("heartbeat", change_at=10000, rear_mm=1000)
    _, short = simulate(native, replace(base, heartbeat_gap=(500, 650)), 1000)
    assert not any(row[1] == "lease_expired" for row in short), short
    _, long = simulate(native, replace(base, heartbeat_gap=(500, 700)), 1000)
    expired = first_command(long, lambda row: row[1] == "lease_expired")
    assert expired and expired[0] == 700 and expired[3:6] == (0, 0, 0), long
    assert all(row[3:6] == (0, 0, 0) for row in long if row[0] >= expired[0]), long
    ack_zero=first_command(long,lambda row:row[0]>=expired[0] and row[6:8]==(0,0))
    assert ack_zero and ack_zero[0]-expired[0]<=5,long
    _, plain=simulate(native,replace(base,avoid_enabled=False,disconnect_at=500),1100)
    plain_zero=first_command(plain,lambda row:row[0]>=500 and row[3:6]==(0,0,0))
    assert plain_zero and 950 <= plain_zero[0] <= 955,plain
    # Hold through spin, reverse and survey with an actual 200 ms reception
    # gap (last 850, next 1050); all stages retain the same reflex lease.
    recovery=replace(base,change_at=475,obstructed=(400,900,900),heartbeat_gap=(900,1050))
    _, phases=simulate(native,recovery,4000)
    assert {'search_step','search_reverse','search_settle'}<=set(row[1] for row in phases),phases
    assert not any(row[1]=='lease_expired' for row in phases),phases
    return dict(reflex_last_receive_ms=450,reflex_zero_ms=expired[0],reflex_ack_zero_ms=ack_zero[0],
                plain_last_receive_ms=450,plain_zero_ms=plain_zero[0],short_recovery_gap_ms=200)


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


def verified_search(native):
    step_phases = {"search_step", "search_probe", "search_reverse"}
    # Use an actual rear obstacle for the cases that isolate turn selection.
    base = Scenario("largest_left_first", obstructed=(400, 900, 700), rear_mm=600)
    _, reference = simulate(native, base, 4000)
    entered = first_command(reference, lambda row: row[1] == "search_settle")[0]
    spin = first_command(reference, lambda row: row[1] == "search_step")[0]
    powered = first_command(reference, lambda row: row[1] == "search_step" and row[5] and row[3])[0]
    stopped = first_command(reference, lambda row: row[0] > spin and row[1] == "search_settle")[0]
    turn_left, turn_right = ("search_step", "left"), ("search_step", "right")
    probe_left, probe_right = ("search_probe", "left"), ("search_probe", "right")
    reverse = ("search_reverse", "backward")
    cases = [
        (base, "search_timeout", [turn_left, turn_right]),
        (replace(base, name="largest_right_first", obstructed=(400, 700, 950)), "search_timeout", [turn_right, turn_left]),
        (replace(base, name="equal_prefers_left_once", obstructed=(400, 900, 900)), "search_timeout", [turn_left, turn_right]),
        (replace(base, name="measured_then_no_echo", obstructed=(400, 900, 0)), "search_timeout", [turn_left, probe_right]),
        (replace(base, name="left_no_echo_then_probes", obstructed=(400, 0, 900)), "search_timeout", [turn_right, probe_left]),
        (replace(base, name="no_echo_both_candidates", obstructed=(400, 0, 0)), "search_timeout", [probe_left, probe_right]),
        (replace(base, name="no_echo_left_opposite_near", obstructed=(400, 0, 499)), "search_timeout", [probe_left]),
        (replace(base, name="no_echo_right_opposite_equal", obstructed=(400, 500, 0)), "search_timeout", [probe_right]),
        (replace(base, name="measured_opposite_equal", obstructed=(400, 900, 500)), "search_timeout", [turn_left]),
        (replace(base, name="measured_left_equal", obstructed=(400, 500, 900)), "search_timeout", [turn_right]),
        (replace(base, name="spin_then_probe_then_reverse", obstructed=(400, 900, 0), rear_mm=900),
         "search_timeout", [turn_left, probe_right, reverse]),
        (replace(base, name="side_opens_while_held", obstructed=(400, 350, 350), recovery_at=1550,
                 recovered_ranges=(400, 900, 700)), "search_timeout", [turn_left, turn_right]),
        (replace(base, name="both_blocked_no_rear", obstructed=(400, 400, 400), rear_mm=0), "search_timeout", [reverse]),
        (replace(base, name="rear_at_limit", obstructed=(400, 400, 400), rear_mm=600), "search_timeout", []),
        (replace(base, name="rear_just_above_limit", obstructed=(400, 400, 400), rear_mm=601), "search_timeout", [reverse]),
        (replace(base, name="rear_stale", obstructed=(400, 400, 400), rear_mm=900, rear_freeze_at=501), "search_timeout", [reverse]),
        (replace(base, name="rear_only_reverse_once", obstructed=(400, 400, 400), rear_mm=900), "search_timeout", [reverse]),
        (replace(base, name="front_180_spin_then_open", obstructed=(180, 900, 900), rear_mm=900, recovery_at=1200),
         "forward", [turn_left]),
        (replace(base, name="too_close_opposite_corner", obstructed=(400, 900, 200), rear_mm=900), "search_timeout", [turn_left, reverse]),
        (replace(base, name="settle_then_open", recovery_at=spin + 10), "forward", [turn_left]),
        (replace(base, name="no_echo_front_after_spin", no_echo_after=spin + 10), "forward", [turn_left]),
        (replace(base, name="stale_front_after_spin", freeze_after=spin + 10), "forward", [turn_left]),
        (replace(base, name="gyro_stale_after_spin", gyro_fails_at=spin + 10), "search_timeout", [turn_left]),
        (replace(base, name="never_settles_after_spin", search_coast_ms=3100), "search_timeout", [turn_left]),
        (replace(base, name="release_during_step", release_at=powered + 12), "idle", [turn_left]),
        (replace(base, name="lease_lost_during_recovery", disconnect_at=spin + 30), "lease_expired", [turn_left]),
        (replace(base, name="spi_ack_lost_during_step", ack_gap=(powered + 8, stopped + 100)), "ack_lost", [turn_left]),
        (replace(base, name="full_duty_without_boost", duty=100), "search_timeout", [turn_left, turn_right]),
    ]
    for mm in (199,200,201):
        for direction, step, probe in ((1,turn_left,probe_left),(2,turn_right,probe_right)):
            for distance, expected in ((900,step),(0,probe)):
                ranges=[mm,400,400]; ranges[direction]=distance
                cases.append((replace(base,name=f'front_{mm}_{expected[1]}_{distance}',obstructed=tuple(ranges),rear_mm=100),
                              'search_timeout',[expected]))
    results = []
    for case, final_phase, expected_steps in cases:
        events, trace = simulate(native, case, 4000)
        phases = [row for i, row in enumerate(trace) if not i or row[1] != trace[i - 1][1]]
        assert trace[-1][1] == final_phase, (case.name, phases)
        steps = [row for row in phases if row[1] in step_phases]
        assert [row[1:3] for row in steps] == expected_steps, (case.name, phases)
        target = math.floor(1350 * case.duty / 100 + 0.5)
        for step in steps:
            at, phase, action = step[:3]
            cut = first_command(phases, lambda row: row[0] > at)
            limit = 250 if phase == 'search_reverse' else 200
            assert cut and cut[0] - at <= limit + 5 and cut[3:6] == (0, 0, 0), (case.name, step, cut)
            expected_duty = {"left": (-target, target), "right": (target, -target),
                             "backward": (-target, -target)}[action]
            pwm = [row[3:5] for row in trace if at <= row[0] < cut[0]]
            if phase == 'search_reverse':
                assert any(l < 0 and r < 0 for l,r in pwm), (case.name, phase, pwm)
                assert all((l,r) == (0,0) or l == r and -1350 <= l <= -target for l,r in pwm), (case.name, phase, pwm)
            else:
                assert any(l*r<0 for l,r in pwm), (case.name, phase, pwm)
                assert all((l,r)==(0,0) or l == -r and target<=abs(l)<=1350 and l*expected_duty[0]>0 for l,r in pwm), (case.name, phase, pwm)
        if final_phase == "search_timeout":
            started = first_command(phases, lambda row: row[1] == "search_settle")
            first_park = first_command(phases, lambda row: row[1] == 'search_timeout')
            assert 3000 <= first_park[0] - started[0] <= 3005, (case.name, phases)
        if final_phase in ("search_timeout", "search_blocked", "ack_lost", "lease_expired", "idle"):
            assert trace[-1][3:6] == (0, 0, 0), (case.name, phases)
        if final_phase == "forward":
            final_step = steps[-1][0]
            end = first_command(phases, lambda row: row[0] > final_step)
            assert phases[-1][0] - end[0] >= 250, (case.name, phases)
        if case.name == "side_opens_while_held":
            assert steps[0][0] >= case.recovery_at, (case.name, phases)
        results.append((case, events, trace, entered, steps[0][0] if steps else None))

    for release in range(powered + 1, stopped):
        _, trace = simulate(native, replace(base, release_at=release), stopped + 600)
        cut = first_command(trace, lambda row: row[0] >= release)
        assert cut[0] == release and all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= release), release
    return results, stopped - powered - 1


def verified_reverse_startup(native):
    """Measure software/fixture edges, never claim physical PWM or wheel speed."""
    summaries, results = [], []
    for throttle in (1, 50, 100):
        duty = 64 + math.floor((throttle-1)*36/99 + .5)
        target = math.floor(duty*1350/100 + .5)
        for name, ranges in (('stopped', (400,400,400)), ('after_spin', (400,900,900))):
            case = Scenario(f'reverse_startup_{name}_{throttle}', obstructed=ranges, rear_mm=900, duty=duty)
            events, trace = simulate(native, case, 4000)
            start = next(i for i,r in enumerate(trace) if r[1]=='search_reverse')
            end = next(i for i in range(start+1,len(trace)) if trace[i][1]!='search_reverse')
            step = trace[start:end]
            entry, zero = step[0][0], trace[end][0]
            first = next(r for r in step if r[3]<0 and r[4]<0)
            ack = next(r for r in trace[start:] if r[6]<0 and r[7]<0)
            zero_ack = next(r for r in trace[end:] if r[6:8]==(0,0))
            driver_on = next(r[0] for r in step if r[5])
            assert entry <= driver_on < first[0] < ack[0] < zero <= entry+255, (case,step)
            assert zero >= entry+120 and first[0]-entry <= 5 and ack[0]-first[0] <= 5, (case,step)
            assert trace[end][3:6]==(0,0,0) and zero_ack[0]-zero <= 5
            assert sum(r[1]=='search_reverse' and (i==0 or trace[i-1][1]!='search_reverse') for i,r in enumerate(trace))==1
            peak = min(1350, math.floor(target*1.4+.5))
            assert first[3:5]==(-peak,-peak), (case,first,peak)
            assert ack[6:8]==first[3:5], (case,first,ack)
            for row in step:
                if row[3] or row[4]:
                    expected = target*(1+(min(1.4,1350/target)-1)*math.exp(-(row[0]-first[0])/150))
                    assert row[3]==row[4]<0 and abs(-row[3]-expected)<=1, (case,row,expected)
            if name=='after_spin':
                turns=[r for r in trace[:start] if r[1] in ('search_step','search_probe') and r[3]*r[4]<0]
                assert turns and entry-turns[-1][0]>=250, (case,turns)
                assert all(target<=abs(r[3])<=1350 and r[3]==-r[4] for r in turns), (case,turns)
            summaries.append(dict(case=name,throttle=throttle,speed=duty,entry=entry,driver_on=driver_on,
                                  first_pwm=first[0],first_ack=ack[0],zero=zero,zero_ack=zero_ack[0],
                                  pwm_ms=zero-first[0],first_duty=first[3],last_duty=step[-1][3],peak=peak))
            results.append((case,events,trace,None,entry))
    base=Scenario('reverse_fault',obstructed=(400,400,400),rear_mm=0)
    _, trace=simulate(native,base,4000)
    entry=next(r[0] for r in trace if r[1]=='search_reverse')
    for name, changes, terminal in (
        ('release',dict(release_at=entry+25),'idle'),
        ('stop',dict(stop_at=entry+25),'idle'),
        ('lease',dict(disconnect_at=entry-180),'lease_expired'),
        ('ack',dict(ack_gap=(entry+10,entry+220)),'ack_lost'),
        ('rear_near',dict(rear_change_at=entry,rear_changed_mm=600),'search_blocked'),
    ):
        case=replace(base,name='reverse_cut_'+name,**changes)
        events,trace=simulate(native,case,4000)
        assert first_command(trace,lambda r:r[1]=='search_reverse' and r[3]<0 and r[4]<0), (case,trace)
        cut=first_command(trace,lambda r:r[0]>=entry and r[1]==terminal)
        assert cut and entry<cut[0]<entry+250 and cut[3:6]==(0,0,0), (case,trace)
        assert all(r[3:6]==(0,0,0) for r in trace if r[0]>=cut[0]), (case,trace)
        summaries.append(dict(case=name,entry=entry,cut=cut[0],phase=terminal))
        results.append((case,events,trace,None,entry))
    return summaries,results


def verified_spin_startup(native):
    results, summary = [], []
    for direction, ranges, sign in (('left',(400,900,700),1),('right',(400,700,900),-1)):
        for throttle in (1,50,100):
            duty=64+math.floor((throttle-1)*36/99+.5)
            target=math.floor(1350*duty/100+.5)
            peak=min(1350,math.floor(1.4*target+.5))
            case=Scenario(f'spin_startup_{direction}_{throttle}',obstructed=ranges,rear_mm=600,duty=duty)
            events,trace=simulate(native,case,4000)
            start=next(i for i,r in enumerate(trace) if r[1]=='search_step')
            end=next(i for i in range(start+1,len(trace)) if trace[i][1]!='search_step')
            step=trace[start:end]; entry=step[0][0]; zero=trace[end][0]
            first=next(r for r in step if r[3]*r[4]<0)
            ack=next(r for r in trace[start:] if r[6]*r[7]<0)
            zero_ack=next(r for r in trace[end:] if r[6:8]==(0,0))
            assert entry<=step[0][0]<first[0]<ack[0]<zero and step[0][5]==1
            assert 200<=zero-entry<=205 and first[0]-entry<=5 and ack[0]-first[0]<=5
            assert first[3:5]==(-sign*peak,sign*peak) and ack[6:8]==first[3:5]
            assert trace[end][3:6]==(0,0,0) and zero_ack[0]-zero<=5
            for r in step:
                if r[3] or r[4]:
                    expected=target*(1+(min(1.4,1350/target)-1)*math.exp(-(r[0]-first[0])/150))
                    assert r[3]==-r[4] and r[4]*sign>0 and abs(abs(r[3])-expected)<=1,(case,r)
            # Same ideal wheel model as the 2D lab, from rest, 1 ms Euler;
            # no static friction, slip, collision, electrical or gyro model.
            def angle(commands, stop):
                omega=theta=0.; idx=0; effort=0
                for t in range(entry,stop):
                    while idx<len(commands) and commands[idx][0]<=t:
                        effort=commands[idx][1];idx+=1
                    desired=2*.45*effort/1350/.13
                    omega+=(desired-omega)*.001/.15
                    theta+=omega*.001
                return math.degrees(theta)
            before_angle=angle([(entry+5,sign*target)],entry+77)
            after_angle=angle([(r[0],r[4]) for r in step],zero)
            summary.append(dict(direction=direction,throttle=throttle,speed=duty,entry=entry,driver_on=entry,
                                first_pwm=first[0],first_ack=ack[0],zero=zero,zero_ack=zero_ack[0],
                                pwm_ms=zero-first[0],first_duty=first[3:5],last_duty=step[-1][3:5],
                                ideal_angle_before_deg=before_angle,ideal_angle_after_deg=after_angle))
            results.append((case,events,trace,None,entry))
    # The survey completes on a U19 publication in this fixture. The next
    # U19 triggers ~195 ms later: a valid echo may publish before zero, while
    # the full no-echo timeout publishes during settle. Both must be ignored
    # as resume evidence. The native matrix injects no-echo DURING the pulse.
    base=Scenario('spin_transient',obstructed=(400,900,700),rear_mm=600)
    _,trace=simulate(native,base,4000);entry=next(r[0] for r in trace if r[1]=='search_step')
    for name,change,terminal in (
        ('near_margin',dict(front_transient=(entry,entry+200,549)),'search_timeout'),
        ('clear_transient',dict(front_transient=(entry,entry+200,550)),'search_timeout'),
        ('no_echo_transient',dict(front_transient=(entry,entry+200,0)),'search_timeout'),
        ('stop',dict(stop_at=entry+25),'idle'),
        ('lease',dict(disconnect_at=entry-180),'lease_expired'),
    ):
        case=replace(base,name='spin_'+name,**change);events,trace=simulate(native,case,4000)
        cut=next(r for r in trace if r[0]>entry and r[1]!='search_step')
        assert cut[3:6]==(0,0,0) and trace[-1][1]==terminal,(case,trace)
        if 'front_transient' in change:
            mm=change['front_transient'][2]
            assert any(e[1]=='trigger' and e[2]=='U19' and e[3]==mm and entry<e[0]<cut[0] for e in events),(case,events)
            assert any(e[1]=='sample' and e[2]=='U19' and e[3]==mm and entry<e[0]<(cut[0] if mm else cut[0]+30) for e in events),(case,events)
            assert 200<=cut[0]-entry<=205,(case,trace)
            assert not any(r[1]=='forward' for r in trace if r[0]>entry),(case,trace)
        else: assert cut[0]-entry<200
        summary.append(dict(case=name,entry=entry,cut=cut[0],phase=terminal))
        results.append((case,events,trace,None,entry))
    return summary,results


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
    # Explicit manual spins check only the requested side. Automatic
    # Recovery spins also check only the intended side.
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
                if bad_side == requested-2:
                    assert stopped and stopped[3:6] == (0, 0, 0), (case, trace)
                    assert all(row[3:6] == (0, 0, 0) for row in trace if row[0] >= stopped[0]), case
                else:
                    assert stopped is None and trace[-1][2] == ACTIONS[requested] and trace[-1][5],case
                results.append((case, events, trace, stopped[0] if stopped else None, None))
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
                case = Scenario(f"spin_side_{side}_{name}", requested=side+2, press_at=250,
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


def verified_continuous_hold(native):
    # A single physical press is modeled by one press_at and ordinary 50 ms
    # renewals. No case injects a release/repress to leave a blocked state.
    base=Scenario('wait_front_opens',obstructed=(400,400,400),rear_mm=600,
                  recovery_at=5500,recovered_ranges=(1200,400,400))
    cases=[base,
           replace(base,name='wait_side_opens',obstructed=(199,400,400),recovered_ranges=(199,900,400)),
           replace(base,name='wait_right_opens',obstructed=(200,400,400),recovered_ranges=(200,400,900)),
           replace(base,name='retry_left_improves',obstructed=(199,900,400),recovered_ranges=(199,1200,400)),
           replace(base,name='retry_right_improves',obstructed=(200,400,900),recovered_ranges=(200,400,1200)),
           replace(base,name='retry_after_reverse',obstructed=(199,900,400),rear_mm=900,recovered_ranges=(199,1200,400)),
           replace(base,name='retry_small_noise',obstructed=(199,900,400),recovered_ranges=(199,950,400)),
           replace(base,name='retry_stable_no_echo',obstructed=(199,900,400),recovered_ranges=(199,0,400)),
           replace(base,name='wait_rear_opens',rear_change_at=5500,rear_changed_mm=900,recovery_at=10000),
           replace(base,name='wait_static_reverse_once',recovery_at=10000,rear_mm=0),
           replace(base,name='wait_gyro_recovers',obstructed=(400,900,900),recovery_at=10000,
                   gyro_fails_at=1,gyro_recovers_at=5000),
           replace(base,name='wait_reverse_cut_front_opens',rear_mm=900,rear_change_at=870,rear_changed_mm=600),
           replace(base,name='guard_wait_side_opens',requested=5,press_at=250,change_at=1,
                   obstructed=(900,400,900),recovered_ranges=(900,900,900)),
           replace(base,name='wait_lease_loss',disconnect_at=4500),
           replace(base,name='wait_ack_loss',ack_gap=(4500,4800))]
    results=[]; summary=[]
    for case in cases:
        events,trace=simulate(native,case,9500)
        phases=[r for i,r in enumerate(trace) if not i or r[1]!=trace[i-1][1]]
        moves=[r for r in phases if r[1] in ('search_step','search_probe','search_reverse')]
        if case.name=='guard_wait_side_opens':
            assert first_command(phases,lambda r:r[1]=='guard_blocked'),phases
            assert not any(r[5] for r in trace if r[0]<case.recovery_at),phases
            assert trace[-1][2]=='forward_left' and trace[-1][5],phases
        elif case.name=='wait_reverse_cut_front_opens':
            assert first_command(phases,lambda r:r[1]=='search_blocked'),phases
            assert len(moves)==1 and trace[-1][2]=='forward' and trace[-1][5],phases
        else:
            assert first_command(phases,lambda r:r[1]=='search_timeout'),phases
            if case.name=='wait_front_opens':
                assert not moves and trace[-1][2]=='forward' and trace[-1][5],phases
            elif case.name in ('wait_side_opens','wait_right_opens'):
                assert len(moves)==1 and moves[0][0]>=case.recovery_at and moves[0][2]==('left' if case.name=='wait_side_opens' else 'right') and trace[-1][3:6]==(0,0,0),phases
            elif case.name=='wait_static_reverse_once':
                assert len(moves)==1 and moves[0][1]=='search_reverse' and trace[-1][3:6]==(0,0,0),phases
            elif case.name in ('retry_left_improves','retry_right_improves', 'retry_stable_no_echo'):
                direction='right' if case.name=='retry_right_improves' else 'left'
                assert [r[2] for r in moves]==[direction,direction] and moves[1][0]>=case.recovery_at and trace[-1][3:6]==(0,0,0),phases
            elif case.name=='retry_after_reverse':
                assert [r[2] for r in moves]==['left','backward','left'] and moves[-1][0]>=case.recovery_at and trace[-1][3:6]==(0,0,0),phases
            elif case.name=='retry_small_noise':
                assert len(moves)==1 and moves[0][2]=='left' and trace[-1][3:6]==(0,0,0),phases
            elif case.name=='wait_rear_opens':
                assert len(moves)==1 and moves[0][1]=='search_reverse' and moves[0][0]>=case.rear_change_at and trace[-1][3:6]==(0,0,0),phases
            elif case.name=='wait_gyro_recovers':
                assert len(moves)==2 and moves[0][0]>=case.gyro_recovers_at+100 and trace[-1][3:6]==(0,0,0),phases
            else:
                terminal='lease_expired' if case.name=='wait_lease_loss' else 'ack_lost'
                cut=first_command(phases,lambda r:r[1]==terminal)
                assert cut and all(r[3:6]==(0,0,0) for r in trace if r[0]>=cut[0]),phases
        for step in moves:
            end=first_command(phases,lambda r:r[0]>step[0])
            assert end and end[0]-step[0]<=(250 if step[1]=='search_reverse' else 200)+5 and end[3:6]==(0,0,0),phases
        summary.append(dict(case=case.name,steps=len(moves),represses=0,final_phase=trace[-1][1],final_action=trace[-1][2]))
        results.append((case,events,trace,None,None))
    return results,summary


def verified_reopening_cycles(native):
    results, summary = [], []
    # Four complete confirmed closures/openings under one uninterrupted hold.
    # A static scene with an erroneous sensor reporting the same sequence is
    # intentionally indistinguishable to the controller (counterexample).
    for channel, direction in ((1, 'left'), (2, 'right'), (3, 'backward')):
        blocked = (400, 400, 400)
        ranges = list(blocked)
        if channel != 3:
            ranges[channel] = 900
        rear = 900 if channel == 3 else 600
        openings = (5000, 9000, 13000, 17000)
        closed = 600 if channel == 3 else 500
        opened = 750 if channel == 3 else 650
        changes = tuple(change for at in openings for change in
                        ((at-1200, channel, closed), (at-600, channel, opened-1), (at, channel, opened)))
        base = Scenario('cycle_'+direction, obstructed=tuple(ranges), rear_mm=rear,
                        recovery_at=100000, disconnect_at=100000, release_at=100000,
                        stop_at=100000, no_echo_after=100000, freeze_after=100000,
                        gyro_fails_at=100000, clearance_change_at=100000,
                        rear_change_at=100000, rear_freeze_at=100000,
                        action_switch_at=100000, range_changes=changes)
        for case in (base, replace(base,name='cycle_static_'+direction,range_changes=()),
                     replace(base,name='cycle_false_report_'+direction)):
            events, trace = simulate(native, case, 21000)
            phases = [r for i,r in enumerate(trace) if not i or trace[i-1][1]!=r[1]]
            moves = [r for r in phases if r[1] in ('search_step','search_probe','search_reverse')]
            expected = 1 if 'static' in case.name else 5
            assert [r[2] for r in moves]==[direction]*expected, (case.name,phases)
            assert trace[-1][3:6]==(0,0,0) and trace[-1][1]=='search_timeout', (case.name,phases)
            assert not any(r[1] in ('lease_expired','ack_lost') for r in trace),case.name
            for step in moves:
                end=first_command(phases,lambda r:r[0]>step[0])
                assert end and end[0]-step[0]<=(250 if channel==3 else 200)+5 and end[3:6]==(0,0,0), (case.name,step,end)
            latency = [step[0]-at for at,step in zip(openings,moves[1:])]
            assert all(0<=ms<=1000 for ms in latency), (case.name,latency)
            summary.append(dict(case=case.name,steps=len(moves),represses=0,opening_to_step_ms=latency,
                                entry_ms=[r[0] for r in moves]))
            results.append((case,events,trace,None,None))
    return results, summary


def verified_front_clear_evidence(native):
    results, summary = [], []
    for channel, direction in ((1, 'left'), (2, 'right'), (3, 'backward')):
        ranges = [400, 400, 400]
        if channel != 3:
            ranges[channel] = 900
        rear = 900 if channel == 3 else 600
        # U19 reports no echo twice while the true obstruction is held fixed.
        # Then separately report a real directional opening and real U19 clear.
        # The fixture is a range timeline, not a physical obstacle simulation.
        case = Scenario('front_evidence_'+direction, obstructed=tuple(ranges), rear_mm=rear,
                        recovery_at=100000, disconnect_at=100000, release_at=100000,
                        stop_at=100000, no_echo_after=100000, freeze_after=100000,
                        gyro_fails_at=100000, clearance_change_at=100000,
                        rear_change_at=100000, rear_freeze_at=100000, action_switch_at=100000,
                        range_changes=((5000,0,0),(7000,0,400),(11000,0,0),(13000,0,400),
                                       (17000,channel,600 if channel==3 else 500),
                                       (19000,channel,900),(24000,0,900),(26000,0,400)))
        events, trace = simulate(native, case, 31000)
        phases = [r for i,r in enumerate(trace) if not i or r[1]!=trace[i-1][1]]
        moves = [r for r in phases if r[1] in ('search_step','search_probe','search_reverse')]
        assert [r[2] for r in moves]==[direction]*3, (case.name,phases)
        assert moves[0][0]<5000 and 19000<=moves[1][0]<24000 and moves[2][0]>=26000, (case.name,moves)
        for start,end in ((5000,7000),(11000,13000),(24000,26000)):
            assert any(start<=r[0]<end and r[2]=='forward' and r[5] for r in trace), (case.name,start)
        for step in moves:
            end=first_command(phases,lambda r:r[0]>step[0])
            assert end and end[0]-step[0]<=(250 if channel==3 else 200)+5 and end[3:6]==(0,0,0), (case.name,step,end)
        assert trace[-1][3:6]==(0,0,0) and trace[-1][1]=='search_timeout', (case.name,phases)
        assert not any(r[1] in ('lease_expired','ack_lost') for r in trace),case.name
        summary.append(dict(case=case.name, steps=len(moves), unwanted=0, represses=0,
                            entry_ms=[r[0] for r in moves]))
        results.append((case,events,trace,None,None))
    return results, summary


def run(output):
    native = Native()
    missing_cases = verified_missing_during_motion(native)
    lease_timing=verified_drive_and_lease(native)
    action_switch_sweeps = verified_action_switch(native)
    clearance_results, rear_sweeps, spin_sweeps = verified_clearance(native)
    results = list(clearance_results)
    search_results, release_cases = verified_search(native)
    results.extend(search_results)
    reverse_startup, reverse_results = verified_reverse_startup(native)
    results.extend(reverse_results)
    spin_startup, spin_results = verified_spin_startup(native)
    results.extend(spin_results)
    continuous_results, continuous_summary = verified_continuous_hold(native)
    results.extend(continuous_results)
    cycle_results, cycle_summary = verified_reopening_cycles(native)
    results.extend(cycle_results)
    evidence_results, evidence_summary = verified_front_clear_evidence(native)
    results.extend(evidence_results)
    delays = {}
    sample_to_zero, sample_to_ack = [], []
    for mode, obstacle in (("near_at_500mm", (500, 900, 400)),):
        runs = []
        for at in range(400, 400 + 2 * native.slot_ms):
            events, trace = simulate(native, Scenario(mode, change_at=at, obstructed=obstacle), duration=730)
            stopped = first_command(trace, lambda row: row[0] >= at and row[1] == "search_settle"
                                    and row[3:6] == (0, 0, 0))
            assert stopped, (mode, at)
            runs.append(stopped[0] - at)
            published=next(e[0] for e in events if e[0]>=at and e[1:]==('sample','U19',500))
            ack=first_command(trace,lambda r:r[0]>=stopped[0] and r[6:8]==(0,0))
            assert 0<=stopped[0]-published<=5 and ack and 0<=ack[0]-stopped[0]<=5,(mode,at)
            sample_to_zero.append(stopped[0]-published)
            sample_to_ack.append(ack[0]-published)
        delays[mode] = {"cases": len(runs), "min_ms": min(runs), "max_ms": max(runs)}
    gap = Scenario("spi_ack_lost_while_forward", change_at=10000, ack_gap=(410, 650))
    events, trace = simulate(native, gap)
    stopped = first_command(trace, lambda row: row[1] == "ack_lost")
    # The last ACK can precede fault injection by one control tick.
    assert stopped and 45 <= stopped[0] - gap.ack_gap[0] <= 55, trace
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
        "continuous_hold": continuous_summary,
        "reopening_cycles": cycle_summary,
        "front_clear_evidence": evidence_summary,
        "front_publication_timing_ms": {"cases":len(sample_to_zero),"decision_and_zero_min":min(sample_to_zero),
            "decision_and_zero_max":max(sample_to_zero),"ack_zero_min":min(sample_to_ack),"ack_zero_max":max(sample_to_ack)},
        "lease_timing": lease_timing,
        "reverse_startup": reverse_startup,
        "spin_startup": spin_startup,
        "missing_during_motion_cases": missing_cases,
        "clearance_cases": len(clearance_results), "rear_sweeps": rear_sweeps, "spin_sweeps": spin_sweeps,
        "action_switch_sweeps": action_switch_sweeps,
        "cases": [dict(asdict(case), stop_ms=stop, turn_ms=turn) for case, _, _, stop, turn in results],
        "stopping_examples": stopping_examples,
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"scenarios_passed": len(results), "search_cases": len(search_results),
                      "continuous_hold":continuous_summary,"reopening_cycles":cycle_summary,
                      "front_clear_evidence":evidence_summary,"front_publication_timing_ms":summary['front_publication_timing_ms'],
                      "lease_timing": lease_timing,
                      "reverse_startup_cases": len(reverse_results), "reverse_startup": reverse_startup,
                      "spin_startup_cases": len(spin_results), "spin_startup": spin_startup,
                      "search_release_phases": release_cases, "sweeps": delays,
                      "clearance_cases": len(clearance_results), "rear_sweeps": rear_sweeps, "spin_sweeps": spin_sweeps,
                      "action_switch_sweeps": action_switch_sweeps,
                      "report": str(output / "summary.json")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/front-avoidance"))
    run(parser.parse_args().output)
