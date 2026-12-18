"""Local-only 2D vehicle lab. Physical response is an uncalibrated model."""
from __future__ import annotations
import argparse
import asyncio
import contextlib
import csv
import ctypes as ct
import io
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'utils'))
sys.path.insert(0, str(ROOT / 'build/python_packages'))
from aiohttp import web
import simulator
from front_avoidance_sim import Native as ReflexNative, PHASES, ACTIONS
from collections import deque
from telemetry import NAMES, QUALITY, range_telemetry

ANGLES = (0, math.pi/4, -math.pi/4, math.pi)

class Lab(simulator.Native):
    def __init__(self):
        self.reflex = ReflexNative()
        super().__init__()
        self.fixture = self.reflex.dll.avoid_create()
        dll = self.reflex.dll
        dll.avoid_control.argtypes = [ct.c_void_p]
        dll.avoid_control.restype = ct.c_void_p
        dll.avoid_cancel.argtypes = [ct.c_void_p]
        dll.avoid_cancel.restype = None
        dll.avoid_queue_hold.argtypes = [ct.c_void_p,ct.c_uint64]
        dll.avoid_queue_hold.restype = None
        dll.avoid_clear_hold_batch.argtypes = [ct.c_void_p]
        dll.avoid_clear_hold_batch.restype = None
        dll.avoid_reset_schedule.argtypes = [ct.c_void_p]
        dll.avoid_reset_schedule.restype = None
        dll.avoid_step_quality.argtypes = dll.avoid_step.argtypes + [ct.POINTER(ct.c_uint8), ct.c_uint64]
        # One authoritative C++ Control: no separate dashboard motor state.
        self.dll.car_destroy(self.pointer)
        self.pointer = dll.avoid_control(self.fixture)
        self.distance = (ct.c_uint32 * 4)()
        self.stamps = (ct.c_uint64 * 4)()
        self.sampled = [0]*4
        self.rear_code = -1
        self.quality = (ct.c_uint8 * 4)(3,3,3,3)
        self.output = (ct.c_int * 7)()
        self.pose = [1.0, 1.5, 0.0]
        self.wheels = [0.0, 0.0]
        self.obstacles = [[2.1, 1.1, .12, .8]]
        self.faults = {'front': False, 'left': False, 'right': False, 'rear': False, 'spi': False, 'hold': False, 'gyro': False}
        self.intent = None
        self.last_input = -1
        self.received_us = 0
        self.last_drive_us = 0
        self.max_drive_gap_us = 0
        self.spi_errors = 0
        self.spi_ok_count = 0
        self.sent_seq = 0
        self.have_tx = False
        self.dropped_holds = 0
        self.command_event = ''
        self.command_serial = 0
        self.ack_us = 0
        self.avoid = False
        self.clearance_cm = 50
        self.tick_at = time.monotonic()
        self.next_sensor = 0.0
        self.pending_echo = None
        self.advance_sensor = False
        self.next_rear = 0.0
        self.pending_rear = None
        self.next_gyro = 0.0
        self.last_gyro = self.prev_quiet = 0
        self.last_quiet = 0
        self.log = deque(maxlen=12000)
        # Test-only causal trace. No raw WS payloads or credentials.
        self.lease_trace = deque(maxlen=20000)
        self.trace_dropped = 0
        self.trace_pending = []
        self.collision = False
        self.collision_seen = False
        # Test-only publication at a known point inside a powered auto turn.
        self.turn_injection = None
        self.turn_injected_us = 0

    def event(self, kind, a=0, b=0, duration=0, generation=0):
        if kind in (2, 3, 4, 8) and hasattr(self, "intent"):
            self.trace("control_event", kind=kind, value=a,
                       discarded=[p["seq"] for p in self.trace_pending])
            self.trace_pending.clear()
            self.intent = None
            self.last_input = -1
            self.reflex.dll.avoid_cancel(self.fixture)
            self.last_drive_us = 0
            self.command_event = {2:'mode',3:'stop_or_takeover',4:'disconnect',8:'maintenance'}[kind]
            self.command_serial += 1
        return super().event(kind, a, b, duration, generation)

    def reset_world(self):
        self.pose = [1.0, 1.5, 0.0]
        self.wheels = [0.0, 0.0]
        self.collision = False
        self.collision_seen = False
        self.turn_injection = None
        self.turn_injected_us = 0
        self.log.clear()
        self.lease_trace.clear()
        self.trace_dropped = 0
        self.trace_pending.clear()
        self.intent = None
        self.last_input = 0
        self.distance = (ct.c_uint32 * 4)()
        self.stamps = (ct.c_uint64 * 4)()
        self.sampled = [0]*4
        self.rear_code = -1
        self.quality = (ct.c_uint8 * 4)(3,3,3,3)
        self.pending_echo = self.pending_rear = None
        self.advance_sensor = False
        self.reflex.dll.avoid_reset_schedule(self.fixture)
        self.next_sensor = self.next_rear = self.next_gyro = 0
        self.last_gyro = self.prev_quiet = self.last_quiet = 0
        self.max_drive_gap_us = 0
        self.dropped_holds = 0
        self.event(3, 2)

    def ray(self, angle, max_range=4.0):
        x, y, heading = self.pose
        # Sensors originate at the centre in this first approximation.
        dx, dy = math.cos(heading + angle), math.sin(heading + angle)
        hits = []
        for rx, ry, rw, rh in [[0, 0, 4, .01], [0, 2.99, 4, .01], [0, 0, .01, 3], [3.99, 0, .01, 3], *self.obstacles]:
            low, high = 0.0, max_range
            for origin, direction, minimum, maximum in ((x, dx, rx, rx + rw), (y, dy, ry, ry + rh)):
                if abs(direction) < 1e-9:
                    if origin < minimum or origin > maximum:
                        low, high = 1, 0
                        break
                else:
                    a, b = (minimum-origin)/direction, (maximum-origin)/direction
                    low, high = max(low, min(a,b)), min(high, max(a,b))
            if low <= high and high >= 0:
                hits.append(max(0, low))
        return min(hits) if hits else None

    def hit(self, x, y, heading):
        # Conservative circle bounding the 26 x 13 cm chassis.
        radius = math.hypot(.13, .065)
        if x-radius < 0 or x+radius > 4 or y-radius < 0 or y+radius > 3:
            return True
        for rx, ry, rw, rh in self.obstacles:
            nx, ny = min(max(x, rx), rx+rw), min(max(y, ry), ry+rh)
            if (x-nx)**2+(y-ny)**2 <= radius**2:
                return True
        return False

    def trace(self, event, **fields):
        if len(self.lease_trace) == self.lease_trace.maxlen:
            self.trace_dropped += 1
        self.lease_trace.append(dict(event=event, host_us=time.monotonic_ns()//1000,
                                     sim_us=max(1000,self.now()*1000), **fields))

    def command(self, obj):
        kind = obj.get('t')
        # This is handler entry, not RF/TCP arrival. status/listen/wifi payloads
        # are deliberately not retained.
        self.trace("handler", kind=kind if kind in ('drive','neutral','stop','mode',
                   'status','clearance','listen','wifi','latency','probe_status') else 'other',
                   seq=obj.get('hold_seq') if type(obj.get('hold_seq')) is int else None,
                   generation=obj.get('generation') if type(obj.get('generation')) is int else None)
        if obj.get('t') == 'drive':
            self.commands += 1
            state = self.state()
            action, speed = obj.get('action'), obj.get('speed')
            valid = (action in simulator.ACTION and action != 'neutral' and
                     type(speed) is int and 0 <= speed <= 100 and
                     type(obj.get('avoid', False)) is bool and
                     state['mode'] == 'manual' and not state['maintenance'] and
                     state['fpga_connected'] and
                     obj.get('generation', state['generation']) == state['generation'])
            if not valid:
                self.rejected += 1
                self.trace("rejected", seq=obj.get('hold_seq') if type(obj.get('hold_seq')) is int else None)
                return {'t':'result','ok':False,'reason':'rejected'}
            self.command_serial += 1
            # Inject loss between WS parsing and the control mailbox, not
            # network packet loss. SPI continues independently.
            if self.faults['hold']:
                self.dropped_holds += 1
                self.command_event = 'hold_dropped'
                self.trace("drop", seq=obj.get('hold_seq') if type(obj.get('hold_seq')) is int else None)
                return {'t':'result','ok':True,'reason':'simulated_hold_drop'}
            self.command_event = 'drive'
            self.received_us = max(1000, self.now()*1000)
            if self.last_drive_us:
                self.max_drive_gap_us = max(self.max_drive_gap_us, self.received_us-self.last_drive_us)
            self.last_drive_us = self.received_us
            if self.last_input <= 0 or self.avoid != obj.get('avoid', False):
                self.reflex.dll.avoid_clear_hold_batch(self.fixture)
                if self.trace_pending:
                    self.trace("discard_pending", seqs=[p["seq"] for p in self.trace_pending])
                    self.trace_pending.clear()
            if speed > 0:
                self.reflex.dll.avoid_queue_hold(self.fixture,self.received_us)
            else:
                self.reflex.dll.avoid_clear_hold_batch(self.fixture)
                if self.trace_pending:
                    self.trace("discard_pending", seqs=[p["seq"] for p in self.trace_pending])
                    self.trace_pending.clear()
            self.intent = action
            self.avoid = obj.get('avoid', False)
            self.last_input = speed
            record = dict(seq=obj.get('hold_seq') if type(obj.get('hold_seq')) is int else None,
                          generation=state['generation'], received_us=self.received_us,
                          action=action, speed=speed, avoid=self.avoid)
            self.trace_pending.append(record)
            self.trace("enqueue", **record)
            return {'t':'result','ok':True,'reason':'received'}
        if obj.get('t') == 'clearance':
            self.commands += 1
            cm = obj.get('cm')
            state = self.state()
            if type(cm) is not int or cm not in (30,40,50,60,70) or state['mode'] != 'manual' or state['maintenance']:
                return {'t':'result','ok':False,'reason':'invalid_clearance'}
            if cm != self.clearance_cm:
                self.clearance_cm = cm
                self.intent = None
                self.last_input = -1
                self.last_drive_us = 0
                self.reflex.dll.avoid_clear_hold_batch(self.fixture)
                self.trace("discard_pending", seqs=[p["seq"] for p in self.trace_pending])
                self.trace_pending.clear()
            # C++ fixture consumes the changed setting and performs one STOP.
            return {'t':'result','ok':True,'reason':'clearance_received'}
        if obj.get('t') == 'neutral':
            self.command_event = 'neutral'
            self.command_serial += 1
            self.intent = None
            self.last_input = -1
            self.last_drive_us = 0
            self.reflex.dll.avoid_cancel(self.fixture)
            self.trace("neutral", discarded=[p["seq"] for p in self.trace_pending])
            self.trace_pending.clear()
        return super().command(obj)

    def state(self):
        s = super().state()
        phase, action, left, right, driver, ack_l, ack_r = self.output
        s.update(front_avoidance=PHASES[phase])
        s['fpga'].update(ack_left=ack_l, ack_right=ack_r)
        s['diag'].update(spi_errors=self.spi_errors, spi_ok=self.spi_ok_count)
        return s

    def observe(self, index):
        """Return range/quality/VL diagnostic code at acquisition start."""
        fault = self.faults[NAMES[index]]
        if fault == 'stale':
            return 0, 4, None  # fixture-only: do not publish this acquisition
        if fault == 'weak':
            return 0, 2, 2
        if fault == 'unavailable':
            return 0, 3, -5
        if fault:
            return 0, (3 if index == 3 else 1), -3
        distance = self.ray(ANGLES[index], 1.2 if index == 3 else 4)
        if distance is None:
            return 0, (3 if index == 3 else 1), 255
        mm = round(distance*1000)
        return (mm, 0, 0) if mm >= 20 else (0, 3, 255)

    def publish(self, sample, now_us):
        _, i, mm, quality, at, code = sample
        if quality != 4:
            self.distance[i], self.quality[i], self.stamps[i] = mm, quality, at
            self.sampled[i] = now_us
            if i == 3:
                self.rear_code = code

    async def ticker(self):
        while True:
            now = time.monotonic()
            dt = min(now - self.tick_at, .03)
            self.tick_at = now
            us = max(1000, self.now() * 1000)
            spi_ok = self.fpga and not self.faults['spi']
            if self.have_tx:
                if spi_ok:
                    self.spi_seq = self.sent_seq
                    self.spi_ok_count += 1
                    self.ack_us = us
                else:
                    self.spi_errors += 1
            self.sent_seq = (self.sent_seq + 1) & 65535
            self.have_tx = True
            self.event(5, self.flags)
            # Real C++ ultrasonic slot priority; publish at echo completion.
            if self.pending_echo and now >= self.pending_echo[0]:
                self.publish(self.pending_echo, us)
                self.pending_echo = None
            if now >= self.next_sensor:
                if self.advance_sensor:
                    self.reflex.dll.avoid_next_sensor(self.fixture)
                i = self.reflex.dll.avoid_sensor(self.fixture)
                mm, quality, code = self.observe(i)
                flight = min(self.reflex.echo_timeout_ms, math.ceil(2*mm/343)) if quality == 0 else self.reflex.echo_timeout_ms
                self.pending_echo = (now+flight/1000, i, mm, quality, us, code)
                self.next_sensor = now + self.reflex.slot_ms/1000
                self.advance_sensor = True
            if self.pending_rear and now >= self.pending_rear[0]:
                self.publish(self.pending_rear, us)
                self.pending_rear = None
            if now >= self.next_rear:
                mm, quality, code = self.observe(3)
                self.pending_rear = (now+.033, 3, mm, quality, us, code)
                self.next_rear = now + self.reflex.rear_slot_ms/1000
            if self.faults['gyro']:
                self.last_gyro = self.prev_quiet = self.last_quiet = 0
            elif now >= self.next_gyro:
                quiet = abs((self.wheels[1]-self.wheels[0])/.13) <= math.radians(5)
                self.prev_quiet = self.last_quiet if quiet and self.last_quiet and us-self.last_quiet<=150000 else 0
                self.last_quiet = us if quiet else 0
                self.last_gyro = us
                self.next_gyro = now+.1
            inp, self.last_input = self.last_input, -1
            consumed, self.trace_pending = self.trace_pending, []
            before = tuple(self.output)
            action = simulator.ACTION.get(self.intent, 1)
            injected = False
            if (self.turn_injection and PHASES[self.output[0]] in ('search_step','search_probe')
                    and self.output[2]*self.output[3] < 0):
                name, mm = self.turn_injection
                i = NAMES.index(name)
                # Inject one fresh measured obstacle at publication, not a
                # simulated claim about acoustic acquisition latency.
                self.publish((now,i,mm,0,us,0),us)
                self.turn_injected_us = us
                self.turn_injection = None
                injected = True
            self.reflex.dll.avoid_step_quality(self.fixture, us, inp, spi_ok, self.distance,
                self.stamps, self.last_gyro, self.prev_quiet, action, self.avoid, self.clearance_cm * 10,
                self.output, self.quality, self.received_us)
            after = tuple(self.output)
            # Record every consumed input and electronic state/ACK edge.
            # The native fixture applies its input and ticks in one call.
            if consumed or inp != -1 or before != after:
                self.trace("consume_decide", tick_us=us, input=inp, batch=consumed,
                           phase=PHASES[after[0]], action=ACTIONS[after[1]],
                           pwm=list(after[2:4]), driver=bool(after[4]),
                           ack=list(after[5:7]), ack_seq=self.spi_seq if spi_ok else None,
                           tx_seq=self.sent_seq, ack_valid=bool(spi_ok and self.ack_us==us))
            # Synthetic first-order motor response. Values require measurement on the real car.
            # Assumption: transmitted commands arrive even if the ACK response
            # is lost. The actual Control driver-enable still gates the motor.
            for i, pwm in enumerate((self.output[2], self.output[3])):
                if not self.output[4]: pwm = 0
                target = .45 * pwm / 1350
                self.wheels[i] += (target - self.wheels[i]) * min(1.0, dt / .15)
            v = sum(self.wheels) / 2
            omega = (self.wheels[1] - self.wheels[0]) / .13
            x, y, heading = self.pose
            nx, ny, nh = x + v*math.cos(heading)*dt, y + v*math.sin(heading)*dt, heading + omega*dt
            self.collision = self.hit(nx, ny, nh)
            self.collision_seen |= self.collision
            if self.collision:
                self.wheels = [0.0, 0.0]
            else:
                self.pose = [nx, ny, nh]
            self.sensors, statuses, shown, control_valid = range_telemetry(
                self.distance, self.quality, self.stamps, self.sampled, us, self.rear_code)
            # Preserve electronic command/ACK/driver edges even when they fall
            # between the normal 50 ms log samples. Do not log every envelope tick.
            edge = not self.log or any(
                ((self.log[-1][name] > 0) - (self.log[-1][name] < 0)) != ((value > 0) - (value < 0))
                for name,value in zip(('left','right','driver','ack_left','ack_right'),self.output[2:7]))
            if injected or edge or inp != -1 or self.log[-1]['command_serial'] != self.command_serial or self.log[-1]['phase'] != PHASES[self.output[0]] or now-self.log[-1]['time'] >= .05:
                # Use the same timestamp passed to C++, not another clock
                # read after geometry/telemetry. At a millisecond boundary
                # that second read can make a 200 ms step appear as 199 ms.
                self.log.append({'time':now, 'elapsed_ms':us//1000, 'phase':PHASES[self.output[0]],
                    'action':ACTIONS[self.output[1]], 'left':self.output[2], 'right':self.output[3],
                    'ack_left':self.output[5], 'ack_right':self.output[6],
                    **{name+'_mm': shown[i] for i, name in enumerate(NAMES)},
                    **{name+'_raw_mm': self.distance[i] for i, name in enumerate(NAMES)},
                    **{name+'_quality': QUALITY[self.quality[i]] for i, name in enumerate(NAMES)},
                    **{name+'_control_valid': control_valid[i] for i, name in enumerate(NAMES)},
                    **{name+'_sampled_us': self.sampled[i] for i, name in enumerate(NAMES)},
                    'rear_status_code': self.sensors['tof_status'],
                    'front_status':statuses[0], 'left_status':statuses[1], 'right_status':statuses[2], 'rear_status':statuses[3],
                    'front_at_us':self.stamps[0], 'left_at_us':self.stamps[1], 'right_at_us':self.stamps[2], 'rear_at_us':self.stamps[3],
                    'input':inp, 'intent':self.intent or '', 'receive_us':self.received_us,
                    'command_event':self.command_event, 'command_serial':self.command_serial,
                    'max_drive_gap_us':self.max_drive_gap_us, 'ack_age_us':us-self.ack_us if self.ack_us else -1,
                    'spi_errors':self.spi_errors, 'spi_ok':self.spi_ok_count, 'ack_seq':self.spi_seq,
                    'dropped_holds':self.dropped_holds, 'driver':self.output[4],
                    'turn_injected_us':self.turn_injected_us,
                    'x':self.pose[0], 'y':self.pose[1], 'heading':self.pose[2], 'collision':self.collision,
                    'collision_seen':self.collision_seen})
            await asyncio.sleep(.005)

async def context(app):
    lab = app['native']
    task = asyncio.create_task(lab.ticker())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError): await task
    lab.reflex.dll.avoid_destroy(lab.fixture)

async def view(request):
    return web.FileResponse(Path(__file__).with_name('index.html'))

async def snapshot(request):
    lab = request.app['native']
    state = lab.state()
    sensors = lab.sensors or {}
    us = sensors.get('ultrasonic', {})
    ranges = [us.get(name,{}).get('mm') for name in NAMES[:3]] + [sensors.get('tof_mm')]
    return web.json_response({'simulator':True, 'pose':lab.pose, 'obstacles':lab.obstacles, 'faults':lab.faults,
        'sensors':ranges, 'sensor_status':sensors, 'phase':PHASES[lab.output[0]], 'action':state['action'],
        'pwm':[state['left'],state['right']], 'ack':list(lab.output[5:7]), 'collision':lab.collision,
        'collision_seen':lab.collision_seen,
        'clearance_cm':lab.clearance_cm, 'avoid':lab.avoid, 'generation':state['generation'],
        'driver':state['driver'], 'spi_errors':lab.spi_errors,
        'dropped_holds':lab.dropped_holds,
        'max_drive_gap_us':lab.max_drive_gap_us, 'ack_age_us':max(0,lab.now()*1000-lab.ack_us) if lab.ack_us else None})

async def settings(request):
    lab = request.app['native']
    obj = await request.json()
    if 'reset' in obj: lab.reset_world()
    if 'turn_injection' in obj:
        name = obj['turn_injection']
        mm = obj.get('turn_injection_mm', lab.clearance_cm*10)
        if name not in ('front','left','right') or type(mm) is not int or not 20 <= mm <= 4000:
            raise web.HTTPBadRequest(text='invalid turn injection')
        lab.turn_injection = (name, mm)
    if 'faults' in obj:
        for key in lab.faults:
            if key in obj['faults']:
                value = obj['faults'][key]
                if type(value) is bool or (key in NAMES and value in ('weak','unavailable','stale')):
                    lab.faults[key] = value
                else:
                    raise web.HTTPBadRequest(text='invalid fault')
    if 'obstacles' in obj:
        rectangles = obj['obstacles']
        if not isinstance(rectangles, list) or len(rectangles) > 30: raise web.HTTPBadRequest()
        for rect in rectangles:
            if not isinstance(rect, list) or len(rect) != 4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in rect): raise web.HTTPBadRequest()
            if not (0 <= rect[0] <= 4 and 0 <= rect[1] <= 3 and .05 <= rect[2] <= 2 and .05 <= rect[3] <= 2 and rect[0]+rect[2] <= 4 and rect[1]+rect[3] <= 3): raise web.HTTPBadRequest()
        lab.obstacles = rectangles
    return web.json_response({'ok':True})

async def download(request):
    rows = request.app['native'].log
    if not rows: return web.Response(text='')
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader(); writer.writerows(rows)
    return web.Response(text=out.getvalue(), content_type='text/csv', headers={'Content-Disposition':'attachment; filename="vehicle-log.csv"'})

async def trace_download(request):
    lab = request.app['native']
    return web.json_response({'clock':'host monotonic us; sim_us rounded to ms',
                              'native_source_sha256':lab.source_hash,
                              'dropped':lab.trace_dropped,'events':list(lab.lease_trace)})

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8788)
    args = parser.parse_args()
    app = web.Application(client_max_size=8192)
    app['native'] = Lab()
    app['html'] = ROOT / 'esp/motion/web/index.html'
    app.cleanup_ctx.append(context)
    app.add_routes([web.get('/', view), web.get('/dashboard', simulator.index), web.get('/ws', simulator.websocket),
                    web.get('/api/state', snapshot), web.post('/api/settings', settings), web.get('/api/log.csv', download),
                    web.get('/api/trace', trace_download)])
    web.run_app(app, host='127.0.0.1', port=args.port)

if __name__ == '__main__': main()
