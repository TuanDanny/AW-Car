"""Exercise the real Motion WebSocket server, never a JavaScript arbiter.

Run directly against the native C++ simulator. Standard discovery skips this
suite unless AW_CAR_BROWSER_URL is set. Browser traces retain only command
types/timing; Wi-Fi secrets are neither logged nor included in screenshots.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
import unittest
from urllib.request import urlopen
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[2]
OPTIONS = {
    "url": os.environ.get("AW_CAR_BROWSER_URL"),
    "output": Path(__file__).resolve().parent / "output",
    "lease_trace": False,
}


def prepare_output():
    output = Path(OPTIONS["output"])
    output.mkdir(parents=True, exist_ok=True)
    (output / "README.md").write_text(
        "# Browser output\n\n"
        "Ảnh sinh bởi test/browser/test_dashboard.py. layout-offline-* chỉ kiểm bố cục; "
        "dashboard-* chụp simulator native C++. Không phải nghiệm thu phần cứng.\n",
        encoding="utf-8",
    )
    return output

# Instrument browser timing only. All commands/replies still reach the native
# server. Do not retain payloads (especially Wi-Fi credentials) in the trace.
TRACE = """(() => {
  window.__inputTrace = [];
  window.addEventListener('pointerdown', e => {
    if (e.target.closest('[data-action]'))
      window.__inputTrace.push({ t: 'pointerdown', at: performance.now() });
  }, true);
  const original = WebSocket.prototype.send;
  WebSocket.prototype.send = function(payload) {
    window.__testSocket = this;
    try {
      const value = JSON.parse(payload);
      if (['drive', 'neutral', 'stop'].includes(value.t))
        window.__inputTrace.push({ t: value.t, at: performance.now() });
    } catch {}
    return original.call(this, payload);
  };
})();"""

# Optional test-only trace survives navigation via Playwright console events.
# Do not serialize input text, credentials, raw frames or complete STATUS.
LEASE_TRACE = """(() => {
  function trace(event, extra={}) {
    console.debug('__lease_lab__'+JSON.stringify({event, browser_ms:performance.now(),
      document_clock:performance.timeOrigin,...extra}));
  }
  for (const event of ['pointerdown','pointerup','pointercancel','lostpointercapture']) {
    window.addEventListener(event,e=>trace(event,{pointer:e.pointerId,
      action:e.target.closest?.('[data-action]')?.dataset.action??null}),true);
  }
  for (const event of ['keydown','keyup'])
    window.addEventListener(event,e=>{
      if (['KeyW','KeyA','KeyS','KeyD','Space'].includes(e.code))
        trace(event,{code:e.code,repeat:e.repeat});
    },true);
  for (const event of ['blur','pagehide','pageshow'])
    window.addEventListener(event,()=>trace(event));
  document.addEventListener('visibilitychange',()=>trace('visibilitychange',{hidden:document.hidden}));
  const original=WebSocket.prototype.send;
  WebSocket.prototype.send=function(payload) {
    const result=original.call(this,payload);
    try {
      const x=JSON.parse(payload);
      if (['drive','neutral','stop','status','mode','clearance'].includes(x.t))
        trace('send_returned',{kind:x.t,seq:x.hold_seq??null,generation:x.generation??null,
          client_ms:x.hold_ms??null,action:x.action??null,buffered:this.bufferedAmount});
    } catch {}
    return result;
  };
})();"""


class Probe:
    def __init__(self, page):
        self.page = page
        self.sent = []
        self.sent_sockets = []
        self.statuses = []
        self.socket_count = 0
        self.errors = []
        self.lease_trace = []
        self.trace_dropped = 0
        page.on("websocket", self._socket)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        if OPTIONS["lease_trace"]:
            page.on("console", self._console)

    def _trace(self, event, **fields):
        if not OPTIONS["lease_trace"]:
            return
        if len(self.lease_trace) >= 20000:
            self.trace_dropped += 1
            return
        self.lease_trace.append(dict(event=event,host_us=time.monotonic_ns()//1000,**fields))

    def _console(self, message):
        if message.text.startswith('__lease_lab__'):
            data=json.loads(message.text[len('__lease_lab__'):])
            self._trace("browser", detail=data)

    def _socket(self, socket):
        self.socket_count += 1
        socket_id = self.socket_count
        self._trace("socket_open", socket=socket_id)
        socket.on("close", lambda: self._trace("socket_close", socket=socket_id))
        socket.on("framesent", lambda payload: self._sent(payload, socket_id))
        socket.on("framereceived", self._received)

    def _sent(self, payload, socket_id):
        try:
            value = json.loads(payload)
        except (ValueError, TypeError):
            return
        # Record no password, including fake test passwords.
        if value.get("t") == "wifi":
            value = {"t": "wifi", "ssid": value.get("ssid"),
                     "password_present": bool(value.get("password"))}
        self.sent.append((time.monotonic(), value))
        self.sent_sockets.append(socket_id)
        if value.get("t") in ('drive','neutral','stop','status','mode','clearance'):
            self._trace("frame_sent", socket=socket_id, kind=value["t"],
                        seq=value.get("hold_seq"), generation=value.get("generation"),
                        client_ms=value.get("hold_ms"), action=value.get("action"))

    def _received(self, payload):
        try:
            value = json.loads(payload)
        except (ValueError, TypeError):
            return
        if value.get("t") == "status":
            self.statuses.append(value)
            self._trace("status_observed", generation=value.get("generation"),
                        phase=value.get("front_avoidance"), reason=value.get("reason"),
                        pwm=[value.get("left"),value.get("right")],
                        ack_seq=value.get("fpga",{}).get("applied_seq"),
                        ack=[value.get("fpga",{}).get("ack_left"),value.get("fpga",{}).get("ack_right")],
                        hold=value.get("hold_diag"))

    @property
    def latest(self):
        return self.statuses[-1] if self.statuses else {}

    def commands(self, kind, after=0):
        return [value for _, value in self.sent[after:] if value.get("t") == kind]


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not OPTIONS["url"]:
            raise unittest.SkipTest("Browser opt-in: run test/browser/test_dashboard.py against the native simulator")
        if OPTIONS["lease_trace"]:
            parsed = urlsplit(OPTIONS["url"])
            if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost")
                    or parsed.path not in ("", "/") or parsed.username or parsed.password
                    or parsed.query or parsed.fragment):
                raise RuntimeError("Lease trace requires a loopback simulator URL")
        from playwright.sync_api import sync_playwright

        deadline = time.monotonic() + 10
        while True:
            try:
                with urlopen(OPTIONS["url"], timeout=1) as response:
                    if response.status != 200:
                        raise RuntimeError("Native simulator HTTP is not ready")
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Native simulator HTTP did not start within10s")
                time.sleep(.05)
        with urlopen(OPTIONS["url"].rstrip("/") + "/sim/state", timeout=5) as response:
            if json.load(response).get("simulator") is not True:
                raise RuntimeError("Refusing browser control tests outside the native simulator")
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 1000})
        self.context.add_init_script(TRACE)
        self.trace_probes = []
        if OPTIONS["lease_trace"]:
            self.context.add_init_script(LEASE_TRACE)
        self.mute_status = False
        self.relays = []
        # These cases need the browser's native bufferedAmount; the Playwright
        # relay emulates it and would hide real client backpressure behavior.
        if self._testMethodName not in ('test_19_brief_socket_backpressure_keeps_physical_hold',
                                       'test_20_sustained_backpressure_requires_a_fresh_press',
                                       'test_23_latency_observer_records_four_buttons',
                                       'test_24_latency_observer_cancels_old_generation',
                                       'test_32_latency_hash_uses_the_open_status_connection'):
            self.context.route_web_socket("**/ws", self.relay)
        self.sim_event({"event": "reset"})
        self.page, self.probe = self.new_page()
        self.wait(lambda: self.probe.latest.get("simulator") is True,
                  "Refusing drive tests unless STATUS marks simulator=true")
        generation = self.probe.latest.get("generation")
        self.page.locator("#stop").click()
        self.wait(lambda: self.probe.latest.get("generation") != generation,
                  "STOP must advance native Motion generation")
        self.wait_mode("manual")
        self.wait_zero()
        self.page.locator("h1").click()

    def tearDown(self):
        if OPTIONS["lease_trace"]:
            # Close before exporting to include disconnect events. This is a
            # browser-side observation, not a timestamp of Motion receipt.
            self.context.close()
            output=Path(OPTIONS["output"])
            output.mkdir(parents=True,exist_ok=True)
            (output/(self._testMethodName+".trace.json")).write_text(json.dumps(
                {"pages":[{"events":p.lease_trace,"dropped":p.trace_dropped}
                          for p in self.trace_probes]},indent=2),encoding="utf-8")
            self.assertFalse(any(p.trace_dropped for p in self.trace_probes),"Browser trace overflow")
            return
        self.context.close()

    def sim_event(self, payload, accepted=True):
        response = self.context.request.post(OPTIONS["url"].rstrip("/") + "/sim/event", data=payload)
        self.assertTrue(response.ok, "Native simulator fixture endpoint failed")
        result = response.json()
        self.assertEqual(result.get("ok"), accepted, "Native core accepted/rejected fixture unexpectedly")
        return result.get("state", {})

    def sim_state(self):
        response = self.context.request.get(OPTIONS["url"].rstrip("/") + "/sim/state")
        self.assertTrue(response.ok)
        return response.json()

    def relay(self, route):
        server = route.connect_to_server()
        self.relays.append(route)

        def receive(payload):
            if self.mute_status:
                try:
                    if json.loads(payload).get("t") == "status":
                        return
                except (ValueError, TypeError):
                    pass
            route.send(payload)

        server.on_message(receive)

    def new_page(self):
        page = self.context.new_page()
        page.set_default_timeout(5000)
        probe = Probe(page)
        self.trace_probes.append(probe)
        page.goto(OPTIONS["url"], wait_until="networkidle")
        page.wait_for_selector('#telemetry[data-fresh="true"]')
        return page, probe

    def wait(self, predicate, message="Expected browser/server condition", page=None, timeout=5):
        page = page or self.page
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            page.wait_for_timeout(15)
        self.assertTrue(predicate(), message)

    def wait_mode(self, mode, page=None, probe=None):
        page, probe = page or self.page, probe or self.probe
        self.wait(lambda: probe.latest.get("mode") == mode, "Native Motion did not enter " + mode, page)
        page.wait_for_function("mode => document.querySelector('#' + mode + '-mode').getAttribute('aria-pressed') === 'true'", arg=mode)

    def wait_zero(self, probe=None, page=None):
        probe, page = probe or self.probe, page or self.page
        self.wait(lambda: probe.latest.get("left") == 0 and probe.latest.get("right") == 0,
                  "Native Motion did not report zero command", page)

    def open_cockpit(self):
        if self.page.locator('#cockpit').is_hidden():
            self.page.locator('#open-cockpit').click()

    def open_popup(self):
        self.page.locator('#cockpit-settings').click()
        self.page.locator('#drive-settings').wait_for()

    def close_popup(self):
        self.page.locator('#settings-close').click()
        self.page.wait_for_function("!document.querySelector('#drive-settings').open")

    def cockpit_avoidance(self):
        self.open_popup()
        self.page.locator('#cockpit-avoidance').click()
        self.close_popup()

    def close_cockpit(self):
        if self.page.locator('#cockpit').is_visible():
            self.page.locator('#close-cockpit').click()

    def pointer_down(self, action="forward"):
        self.open_cockpit()
        box = self.page.locator("#" + action).bounding_box()
        self.assertIsNotNone(box)
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        self.page.mouse.down()

    def assert_no_drive(self, marker, duration=230):
        self.page.wait_for_timeout(duration)
        self.assertEqual(len(self.probe.commands("drive", marker)), 0, "Unexpected MOVE replay")

    def after_command(self, kind, marker):
        indices = [index for index in range(marker, len(self.probe.sent))
                   if self.probe.sent[index][1].get("t") == kind]
        self.assertTrue(indices, "Missing terminal input command: " + kind)
        return indices[0] + 1

    def test_34_combined_keyboard_drive_and_release(self):
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        self.page.keyboard.down('a')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_left')
        self.page.keyboard.up('a')
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        self.page.keyboard.down('d')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_right')
        self.page.keyboard.up('w')
        self.wait_zero()

    def test_39_keyboard_overlap_release_restores_previous_steering(self):
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.page.keyboard.down('a')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_left')
        self.page.keyboard.down('d')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_right')
        self.page.keyboard.up('d')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_left')
        self.page.keyboard.up('w')
        self.wait_zero()
        marker = len(self.probe.sent)
        self.page.keyboard.up('a')
        self.assert_no_drive(marker)

    def test_40_opposing_pedals_still_stop(self):
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        marker = len(self.probe.sent)
        self.page.keyboard.down('s')
        self.wait(lambda: bool(self.probe.commands('neutral', marker)))
        self.wait_zero()
        marker = self.after_command('neutral', marker)
        self.page.keyboard.up('s')
        self.assert_no_drive(marker)
        self.page.keyboard.up('w')
        marker = len(self.probe.sent)
        self.page.keyboard.up('d')
        self.assert_no_drive(marker)

    def test_38_keyboard_changes_steering_without_dropping_throttle(self):
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        self.page.keyboard.down('a')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_left')
        marker = len(self.probe.sent)
        self.page.keyboard.down('d')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_right')
        self.page.keyboard.up('a')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_right')
        self.page.keyboard.up('d')
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        self.assertFalse(self.probe.commands('neutral', marker))
        self.page.keyboard.up('w')
        self.wait_zero()

    def test_35_multitouch_drive_and_release(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        cdp = self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 5})
        def point(selector, identifier):
            box = self.page.locator(selector).bounding_box()
            return {'x': box['x'] + box['width']/2, 'y': box['y'] + box['height']/2, 'id': identifier}
        forward, left = point('#cockpit [data-action="forward"]', 1), point('#cockpit [data-action="left"]', 2)
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [forward]})
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [forward, left]})
        self.wait(lambda: self.probe.latest.get('action') == 'forward_left')
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': [left]})
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        self.wait_zero()

    def test_48_cockpit_long_hold_survives_unrelated_cancel(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        self.cockpit_avoidance()
        cdp = self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 5})
        forward = self.page.locator('#cockpit [data-action="forward"]')
        box = forward.bounding_box()
        point = {'x': box['x'] + box['width'] / 2, 'y': box['y'] + box['height'] / 2, 'id': 1}
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [point]})
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        marker = len(self.probe.sent)
        self.page.locator('#cockpit').dispatch_event('pointercancel', {'pointerId': 98, 'bubbles': True, 'pointerType': 'touch'})
        self.page.wait_for_timeout(6000)
        self.assertTrue(forward.evaluate("el => el.classList.contains('is-held')"))
        self.assertFalse(self.probe.commands('neutral', marker))
        heartbeats = self.probe.commands('drive', marker)
        self.assertGreaterEqual(len(heartbeats), 80)
        self.assertTrue(all(command.get('avoid') and command['action'] == 'forward' for command in heartbeats))
        self.assertEqual(self.probe.latest.get('action'), 'forward')
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchCancel', 'touchPoints': []})
        self.wait_zero()

    def test_49_cockpit_reports_reflex_stop_and_requires_new_touch(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        self.cockpit_avoidance()
        cdp = self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 5})
        forward = self.page.locator('#cockpit [data-action="forward"]')
        box = forward.bounding_box()
        point = {'x': box['x'] + box['width'] / 2, 'y': box['y'] + box['height'] / 2, 'id': 1}
        for phase, notice in [('lease_expired', 'Lệnh giữ quá hạn'), ('ack_lost', 'Mất ACK')]:
            with self.subTest(phase=phase):
                marker = len(self.probe.sent)
                cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [point]})
                self.wait(lambda: self.probe.latest.get('action') == 'forward')
                self.assertTrue(self.probe.commands('drive', marker)[0]['avoid'])
                self.relays[-1].send(json.dumps(dict(self.probe.latest, front_avoidance=phase)))
                self.wait(lambda: bool(self.probe.commands('neutral', marker)))
                self.wait_zero()
                self.assert_no_drive(len(self.probe.sent), duration=300)
                self.assertIn(notice, self.page.locator('#cockpit-link').inner_text())
                cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})

    def test_54_expiry_history_survives_release_before_status(self):
        # Motion's real diagnostic is sticky; its current phase is not. Model
        # a release processed before the next STATUS, not a fabricated input
        # event on the page. This tests visibility only, not ESP HTTPD timing.
        self.page.locator('#avoidance-toggle').click()
        self.pointer_down()
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        seq = self.probe.commands('drive')[-1]['hold_seq']
        self.page.mouse.up()
        self.wait_zero()
        self.close_cockpit()
        marker = len(self.probe.sent)
        self.mute_status = True
        expiry = {'seq': seq, 'generation': self.probe.latest['generation'],
                  'phase': 'search_settle', 'reason': 1, 'previous_us': 1000000,
                  'first_us': 1253439, 'last_us': 1253439, 'gap_us': 253439,
                  'at_us': 1253500, 'zero_us': 1253550}
        report = dict(self.probe.latest, front_avoidance='idle', action='neutral',
                      hold_diag={'expired': 1, 'expiry': expiry})
        self.relays[-1].send(json.dumps(report))
        self.wait(lambda: self.page.evaluate('window.awcarHoldDiagnostics().motion?.expired') == 1)
        trace = self.page.evaluate('window.awcarHoldDiagnostics()')
        observed = [e for e in trace['events'] if e['event'] == 'expiry_seen']
        self.assertEqual(len(observed), 1, trace)
        self.assertEqual(observed[0]['expirySeq'], seq)
        self.assertFalse(observed[0]['heldAtStatus'])
        self.assertIn('Hết lease từ boot: 1', self.page.locator('#avoidance-controls').inner_text())
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        self.assertIn('Hết lease từ boot: 1', self.page.locator('#cockpit-lease-history').inner_text())
        self.assert_no_drive(marker)
        self.assertFalse(self.probe.commands('neutral', marker))
        # Repeated history or a delayed prior-hold event is not a live fault
        # and must not cancel a new physical input. The current-phase path
        # tested by test_49 still cancels a real lease_expired/ack_lost.
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['action'] == 'forward')
        marker = len(self.probe.sent)
        self.relays[-1].send(json.dumps(report))
        later = dict(report, hold_diag={'expired': 2, 'expiry': expiry})
        self.relays[-1].send(json.dumps(later))
        self.wait(lambda: self.page.evaluate('window.awcarHoldDiagnostics().motion?.expired') == 2)
        self.page.wait_for_timeout(120)
        self.assertFalse(self.probe.commands('neutral', marker))
        self.assertGreaterEqual(len(self.probe.commands('drive', marker)), 1)
        self.assertEqual(self.sim_state()['action'], 'forward')
        self.assertIn('Hết lease từ boot: 2', self.page.locator('#cockpit-lease-history').inner_text())
        self.page.keyboard.up('w')
        self.mute_status = False
        self.wait_zero()

    def test_55_cockpit_client_gap_notice(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        self.cockpit_avoidance()
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['action'] == 'forward')
        self.page.evaluate('() => { const end=performance.now()+300; while(performance.now()<end) {} }')
        self.wait(lambda: self.page.evaluate('window.awcarHoldDiagnostics().lastEnd?.reason') == 'send_gap')
        self.wait_zero()
        self.assertIn('Nhịp giữ gián đoạn', self.page.locator('#cockpit-link').inner_text())
        self.assert_no_drive(len(self.probe.sent), duration=300)
        self.page.keyboard.up('w')

    def test_36_cockpit_throttle_and_exit(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        self.open_popup()
        self.page.locator('#cockpit-speed').evaluate("el => { el.value = '37'; el.dispatchEvent(new Event('input', {bubbles:true})); }")
        self.assertEqual(self.page.locator('#cockpit-speed').input_value(), '37')
        self.assertEqual(self.page.locator('#cockpit-value').inner_text(), '37%')
        self.close_popup()
        self.page.keyboard.down('w')
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        self.page.locator('#close-cockpit').click()
        self.wait_zero()
        self.page.keyboard.up('w')
        self.assertTrue(self.page.locator('#cockpit').is_hidden())

    def test_41_clearance_shared_between_layouts(self):
        self.page.locator('#open-settings').click()
        options = self.page.locator('#clearance-select option')
        self.assertEqual(options.evaluate_all('(options) => options.map(o => o.value)'), ['30', '40', '50', '60', '70'])
        self.assertEqual(self.page.locator('#clearance-select').input_value(), '50')
        self.page.locator('#clearance-select').select_option('70')
        self.page.locator('#settings-save').click()
        self.page.wait_for_function("!document.querySelector('#drive-settings').open")
        self.assertEqual(self.sim_state()['clearance_cm'], 70)
        self.page.locator('#open-cockpit').click()
        self.page.locator('#cockpit-settings').click()
        self.assertEqual(self.page.locator('#clearance-select').input_value(), '70')
        self.page.locator('#clearance-select').select_option('30')
        self.page.locator('#settings-save').click()
        self.page.wait_for_function("!document.querySelector('#drive-settings').open")
        self.assertEqual(self.sim_state()['clearance_cm'], 30)
        self.page.locator('#close-cockpit').click()
        self.page.locator('#open-settings').click()
        self.assertEqual(self.page.locator('#clearance-select').input_value(), '30')
        self.page.locator('#settings-close').click()

    def test_42_settings_cancels_held_input(self):
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.page.locator('#cockpit-settings').click()
        self.wait(lambda: self.sim_state()['left'] == 0)
        self.page.locator('#clearance-select').select_option('60')
        self.page.locator('#settings-save').click()
        self.page.wait_for_function("!document.querySelector('#drive-settings').open")
        marker = len(self.probe.sent)
        self.page.wait_for_timeout(250)
        self.assertEqual(self.probe.commands('drive', marker), [])
        self.assertEqual(self.sim_state()['clearance_cm'], 60)
        self.page.keyboard.up('w')
        self.page.locator('#cockpit-settings').click()
        marker = len(self.probe.sent)
        self.page.locator('#settings-stop').click()
        self.wait(lambda: bool(self.probe.commands('stop', marker)))
        self.page.locator('#settings-close').click()

    def test_43_clearance_rejects_invalid_value_and_old_drive(self):
        result = self.page.evaluate("""async () => {
            const ws = new WebSocket(location.origin.replace('http', 'ws') + '/ws');
            const read = () => new Promise(resolve => ws.addEventListener(
                'message', event => resolve(JSON.parse(event.data)), { once: true }));
            const request = data => { const response = read(); ws.send(JSON.stringify(data)); return response; };
            const initial = await read();
            const bad = await request({ t: 'clearance', cm: 55 });
            const applied = await request({ t: 'clearance', cm: 60 });
            const stale = await request({
                t: 'drive', action: 'backward', speed: 64, avoid: true, generation: initial.generation
            });
            const current = await request({ t: 'status' });
            ws.close();
            return { bad, applied, stale, current };
        }""")
        self.assertEqual(result['bad']['reason'], 'invalid_clearance')
        self.assertTrue(result['applied']['ok'])
        self.assertEqual(result['stale']['reason'], 'stale_generation')
        self.assertEqual(result['current']['clearance_cm'], 60)
        self.assertEqual((result['current']['left'], result['current']['right']), (0, 0))

    def test_44_toggle_avoidance_neutral_and_all_manual_directions(self):
        self.page.locator('#avoidance-toggle').click()
        self.open_cockpit()
        self.page.keyboard.down('s')
        self.wait(lambda: any(c.get('avoid') and c['action'] == 'backward'
                              for c in self.probe.commands('drive')))
        marker = len(self.probe.sent)
        self.cockpit_avoidance()
        self.wait(lambda: bool(self.probe.commands('neutral', marker)))
        # Playwright may wait for actionability while the old hold is still
        # active. Only repeats BEFORE the terminal neutral are legitimate.
        terminal = self.after_command('neutral', marker)
        self.assertTrue(all(c['action'] == 'backward' and c.get('avoid') is True
                            for _, c in self.probe.sent[marker:terminal] if c.get('t') == 'drive'))
        self.assertEqual(self.page.locator('#avoidance-toggle').get_attribute('aria-pressed'), 'false')
        self.wait_zero()
        self.assert_no_drive(terminal, duration=250)
        self.assertEqual((self.sim_state()['left'], self.sim_state()['right']), (0, 0))
        self.page.keyboard.up('s')
        for key, action in (('w', 'forward'), ('s', 'backward'), ('a', 'left'), ('d', 'right')):
            marker = len(self.probe.sent)
            self.page.keyboard.down(key)
            self.wait(lambda: any(c.get('avoid') is False and c['action'] == action
                                  for c in self.probe.commands('drive', marker)))
            self.page.keyboard.up(key)
            self.wait(lambda: self.sim_state()['left'] == self.sim_state()['right'] == 0)

    def test_37_cockpit_mode_and_status(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.page.locator('#open-cockpit').click()
        self.open_popup()
        self.assertEqual(self.page.locator('#cockpit-manual').get_attribute('aria-pressed'), 'true')
        self.page.locator('#cockpit-ai').click()
        self.wait_mode('ai')
        self.page.wait_for_function("document.querySelector('#cockpit-ai').getAttribute('aria-pressed') === 'true'")
        self.assertTrue(self.page.locator('#cockpit [data-action="forward"]').is_disabled())
        self.assertTrue(self.page.locator('#cockpit-speed').is_disabled())
        self.assertEqual(self.page.locator('#cockpit-pwm').inner_text(), '0 / 0')
        self.page.locator('#cockpit-manual').click()
        self.wait_mode('manual')
        self.close_popup()

    def test_01_immediate_hold_release_pointer_capture(self):
        self.assertEqual(self.page.locator('#speed').count(), 0)
        self.assertEqual(self.page.locator('#cockpit-speed').input_value(), '1')
        self.assertTrue(self.page.locator('#cockpit-speed').is_hidden())
        self.assertFalse(self.probe.commands("drive"))
        marker = len(self.probe.sent)
        self.pointer_down()
        self.wait(lambda: len(self.probe.commands("drive", marker)) >= 1)
        trace = self.page.evaluate("window.__inputTrace")
        down = next(item["at"] for item in trace if item["t"] == "pointerdown")
        first = next(item["at"] for item in trace if item["t"] == "drive")
        self.assertLess(first - down, 25, "First MOVE must be sent during press, not the 50 ms repeat")
        self.page.wait_for_timeout(310)
        frames = [(stamp, value) for stamp, value in self.probe.sent[marker:] if value.get("t") == "drive"]
        self.assertGreaterEqual(len(frames), 5)
        self.assertLessEqual(len(frames), 10)
        intervals = [b[0] - a[0] for a, b in zip(frames, frames[1:])]
        self.assertTrue(all(.020 < interval < .130 for interval in intervals), "Held repeat must be near 20 Hz")
        self.assertTrue(all((value["action"], value["speed"], value["avoid"]) == ("forward", 64, False)
                            for _, value in frames))
        self.page.mouse.move(2, 2)
        marker = len(self.probe.sent)
        self.page.mouse.up()
        self.wait(lambda: bool(self.probe.commands("neutral", marker)))
        marker = self.after_command("neutral", marker)
        self.wait_zero()
        self.assert_no_drive(marker)

    def test_02_releasing_steering_continues_forward(self):
        self.open_cockpit()
        self.page.keyboard.down("w")
        self.wait(lambda: bool(self.probe.commands("drive")) and self.probe.commands("drive")[-1].get("action") == "forward")
        self.page.keyboard.down("d")
        self.wait(lambda: bool(self.probe.commands("drive")) and self.probe.commands("drive")[-1].get("action") == "forward_right")
        marker = len(self.probe.sent)
        self.page.keyboard.up("d")
        self.wait(lambda: any(value.get('action') == 'forward' for value in self.probe.commands('drive', marker)))
        self.page.keyboard.up("w")
        self.wait_zero()

    def test_03_release_pedal_stops_with_steering_held(self):
        self.open_cockpit()
        self.page.keyboard.down("w")
        self.wait(lambda: bool(self.probe.commands("drive")) and self.probe.commands("drive")[-1].get("action") == "forward")
        self.page.keyboard.down("a")
        self.wait(lambda: bool(self.probe.commands("drive")) and self.probe.commands("drive")[-1].get("action") == "forward_left")
        marker = len(self.probe.sent)
        self.page.keyboard.up("w")
        self.wait(lambda: bool(self.probe.commands("neutral", marker)))
        marker = self.after_command("neutral", marker)
        self.wait_zero()
        self.assert_no_drive(marker)
        self.page.keyboard.up("a")
        self.wait_zero()

    def test_04_pointer_cancel_and_lost_capture_clear(self):
        for event in ["pointercancel", "lostpointercapture"]:
            with self.subTest(event=event):
                self.pointer_down()
                self.wait(lambda: self.probe.commands("drive"))
                marker = len(self.probe.sent)
                self.page.locator("#forward").dispatch_event(event, {"pointerId": 1, "bubbles": True})
                self.wait(lambda: bool(self.probe.commands("neutral", marker)))
                marker = self.after_command("neutral", marker)
                self.assert_no_drive(marker)
                self.page.mouse.up()

    def test_05_blur_and_hidden_clear_without_replay(self):
        self.open_cockpit()
        for event in ["blur", "hidden"]:
            with self.subTest(event=event):
                self.page.keyboard.down("w")
                self.page.wait_for_timeout(80)
                marker = len(self.probe.sent)
                if event == "blur":
                    self.page.evaluate("window.dispatchEvent(new Event('blur'))")
                else:
                    self.page.evaluate("Object.defineProperty(document, 'hidden', {configurable:true, value:true}); document.dispatchEvent(new Event('visibilitychange'))")
                self.wait(lambda: bool(self.probe.commands("neutral", marker)))
                marker = self.after_command("neutral", marker)
                self.assert_no_drive(marker)
                self.page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
                self.page.keyboard.up("w")
                self.assert_no_drive(marker)

    def test_06_input_focus_never_drives(self):
        for selector in ["#ssid", "#password"]:
            self.page.locator(selector).focus()
            marker = len(self.probe.sent)
            self.page.keyboard.press("w")
            self.page.keyboard.press("a")
            self.page.keyboard.press("s")
            self.page.keyboard.press("d")
            self.page.keyboard.press("Space")
            self.assert_no_drive(marker, duration=80)
            self.assertFalse(self.probe.commands("stop", marker), "Space must remain text input while editing")

    def test_07_stop_space_and_held_repeat(self):
        self.open_cockpit()
        self.page.keyboard.down("w")
        self.page.wait_for_timeout(80)
        marker = len(self.probe.sent)
        self.page.keyboard.press("Space")
        self.wait(lambda: bool(self.probe.commands("stop", marker)))
        marker = self.after_command("stop", marker)
        self.wait_zero()
        self.wait_mode("manual")
        self.assert_no_drive(marker)
        self.page.keyboard.down("w")
        self.assert_no_drive(marker)
        self.page.keyboard.up("w")
        self.page.keyboard.down("s")
        self.page.wait_for_timeout(75)
        marker = len(self.probe.sent)
        self.page.locator("#cockpit-stop").click()
        self.wait(lambda: bool(self.probe.commands("stop", marker)))
        marker = self.after_command("stop", marker)
        self.wait_zero()
        self.assert_no_drive(marker)
        self.page.keyboard.up("s")

    def test_08_ai_disables_manual_but_stop_mode_listen_remain(self):
        self.page.locator("#ai-mode").click()
        self.wait_mode("ai")
        for action in ["forward", "backward", "left", "right"]:
            self.assertTrue(self.page.locator("#" + action).is_disabled())
        for selector in ["#stop", "#manual-mode", "#listen-start", "#listen-stop"]:
            self.assertTrue(self.page.locator(selector).is_enabled())
        marker = len(self.probe.sent)
        self.page.keyboard.press("w")
        self.assert_no_drive(marker)
        self.page.locator("#listen-start").click()
        self.page.locator("#listen-stop").click()
        self.wait(lambda: len(self.probe.commands("listen", marker)) == 2)
        self.assertEqual(self.probe.commands("listen", marker), [{"t": "listen", "enabled": True}, {"t": "listen", "enabled": False}])
        self.page.locator("#stop").click()
        self.wait_mode("manual")
        self.wait_zero()
        self.page.locator("#ai-mode").click()
        self.wait_mode("ai")
        self.page.locator("#manual-mode").click()
        self.wait_mode("manual")
        self.assert_no_drive(marker)

    def test_09_wifi_password_cleared_not_rendered(self):
        marker = len(self.probe.sent)
        self.page.locator("#ssid").fill("Browser-test-network")
        self.page.locator("#password").fill("test-only-not-a-real-secret")
        self.page.locator("#wifi-submit").click()
        self.wait(lambda: bool(self.probe.commands("wifi", marker)))
        self.assertEqual(self.page.locator("#password").input_value(), "")
        self.assertNotIn("test-only-not-a-real-secret", self.page.locator("body").inner_text())
        self.wait(lambda: 'Browser-test-network' in self.page.locator('#wifi-history-list').inner_text())
        stored = self.page.evaluate("JSON.parse(localStorage.getItem('awcar-wifi-history-v1'))")
        self.assertEqual(set(stored), {'names'})
        self.assertNotIn('test-only-not-a-real-secret', json.dumps(stored))
        self.assert_no_drive(marker)

    def test_56_cockpit_only_and_portrait_safety(self):
        self.assertEqual(self.page.locator('main [data-action]').count(), 0)
        marker = len(self.probe.sent)
        self.page.keyboard.down('w')
        self.assert_no_drive(marker)
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.assert_no_drive(marker)  # pre-existing physical hold
        self.page.keyboard.up('w')
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.close_cockpit()
        self.wait_zero()
        marker = len(self.probe.sent)
        self.page.keyboard.up('w')
        self.assert_no_drive(marker)
        # Emulate a phone, including coarse primary pointer, not just a narrow desktop.
        cdp = self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 5})
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.page.set_viewport_size({'width': 390, 'height': 844})
        self.page.wait_for_function("matchMedia('(pointer: coarse)').matches")
        self.wait_zero()
        self.assertTrue(self.page.locator('.rotate-note').is_visible())
        self.assertTrue(self.page.locator('#forward').is_disabled())
        self.page.screenshot(path=str(prepare_output() / 'cockpit-portrait.png'))
        self.page.keyboard.up('w')
        marker = len(self.probe.sent)
        self.page.keyboard.down('w')
        self.assert_no_drive(marker)
        marker = len(self.probe.sent)
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.assert_no_drive(marker)
        self.page.keyboard.up('w')
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.page.locator('#cockpit-stop').click()
        self.wait_zero()
        self.page.keyboard.up('w')
        cdp.detach()

    def test_59_popup_stops_and_blocks_held_keys(self):
        self.page.set_viewport_size({'width': 667, 'height': 375})
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.open_popup()
        self.wait_zero()
        marker = len(self.probe.sent)
        self.page.locator('#cockpit-speed').evaluate("e=>{e.value='42';e.dispatchEvent(new Event('input',{bubbles:true}));}")
        self.page.locator('#cockpit-avoidance').click()
        self.page.locator('#drive-settings').evaluate("e=>e.scrollTop=e.scrollHeight")
        stop = self.page.locator('#settings-stop')
        self.assertTrue(stop.evaluate("e=>{const r=e.getBoundingClientRect();return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e;}"))
        stop.click()
        self.wait(lambda: bool(self.probe.commands('stop', marker)))
        self.close_popup()
        self.assert_no_drive(marker)
        self.page.keyboard.up('w')
        self.page.keyboard.down('w')
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.page.keyboard.up('w')
        self.wait_zero()

    def test_61_multitouch_settings_stops_without_replay(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.open_cockpit()
        self.cockpit_avoidance()
        cdp = self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 5})
        def point(selector, identifier):
            box = self.page.locator(selector).bounding_box()
            return {'x': box['x']+box['width']/2, 'y': box['y']+box['height']/2, 'id': identifier}
        def touch(kind, points):
            cdp.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': points})
        for stop_first in (False, True):
            with self.subTest(stop_first=stop_first):
                forward = point('#forward', 1)
                gear = point('#cockpit-settings', 2)
                touch('touchStart', [forward])
                self.wait(lambda: self.sim_state()['left'] > 0)
                marker = len(self.probe.sent)
                touch('touchStart', [forward, gear])
                touch('touchEnd', [forward])
                self.page.wait_for_function("document.querySelector('#drive-settings').open", timeout=2000)
                self.wait(lambda: bool(self.probe.commands('neutral', marker)))
                terminal = self.after_command('neutral', marker)
                self.wait_zero()
                self.assert_no_drive(terminal, duration=300)
                if stop_first:
                    stop = point('#settings-stop', 3)
                    marker = len(self.probe.sent)
                    touch('touchStart', [forward, stop])
                    touch('touchEnd', [forward])
                    self.wait(lambda: bool(self.probe.commands('stop', marker)))
                    self.wait_zero()
                close = point('#settings-close', 4)
                touch('touchStart', [forward, close])
                touch('touchEnd', [forward])
                self.page.wait_for_function("!document.querySelector('#drive-settings').open", timeout=2000)
                self.assert_no_drive(terminal, duration=300)
                touch('touchEnd', [])
                self.assert_no_drive(terminal, duration=300)
                touch('touchStart', [point('#forward', 5)])
                self.wait(lambda: self.sim_state()['left'] > 0)
                touch('touchEnd', [])
                self.wait_zero()
        cdp.detach()

    def test_60_cockpit_sensor_diagram_and_small_layout(self):
        self.sim_event({'event':'sensors','sensors':{'tof_status':0,'tof_mm':640,
            'ultrasonic':{'front':{'status':'ok','mm':420},'left':{'status':'no_echo','mm':999},
                          'right':{'status':'weak_signal','mm':888}}}})
        self.open_cockpit()
        self.wait(lambda: self.page.locator('#cockpit-front-mm').inner_text() == '420 mm')
        self.assertEqual(self.page.locator('#cockpit-rear-mm').inner_text(),'640 mm')
        self.assertEqual(self.page.locator('#cockpit-left-mm').inner_text(),'—')
        self.assertEqual(self.page.locator('#cockpit-left-state').inner_text(),'Mất ECHO')
        self.assertEqual(self.page.locator('#cockpit-right-mm').inner_text(),'—')
        self.assertEqual(self.page.locator('#cockpit-right-state').inner_text(),'Tín hiệu yếu')
        self.assertEqual(self.page.locator('.cockpit-actions button').count(),3)
        self.assertTrue(self.page.locator('#cockpit-speed').is_hidden())
        output=prepare_output()
        for w,h in [(844,390),(667,375),(568,320)]:
            self.page.set_viewport_size({'width':w,'height':h})
            front,left,right,rear = boxes = [self.page.locator('#cockpit-'+side).bounding_box() for side in ['front','left','right','rear']]
            center = lambda b: (b['x']+b['width']/2,b['y']+b['height']/2)
            self.assertLess(center(left)[0],center(front)[0])
            self.assertGreater(center(right)[0],center(front)[0])
            self.assertLess(center(front)[1],center(left)[1])
            self.assertGreater(center(rear)[1],center(right)[1])
            self.assertAlmostEqual(center(front)[0],center(rear)[0],delta=1)
            for i,box in enumerate(boxes):
                self.assertGreaterEqual(box['x'],0)
                self.assertGreaterEqual(box['y'],0)
                self.assertLessEqual(box['x']+box['width'],w+1)
                self.assertLessEqual(box['y']+box['height'],h+1)
                for other in boxes[i+1:]:
                    overlap = min(box['x']+box['width'],other['x']+other['width'])-max(box['x'],other['x'])
                    self.assertTrue(overlap<=1 or min(box['y']+box['height'],other['y']+other['height'])-max(box['y'],other['y'])<=1)
            self.assertTrue(self.page.locator('#cockpit-front-mm').is_visible())
            self.assertTrue(self.page.locator('#cockpit-left-state').is_visible())
            self.assertTrue(self.page.locator('#cockpit-left-mm').is_hidden())
            for selector in ['#cockpit-stop','#cockpit-settings','#close-cockpit','#forward','#backward','#left','#right']:
                box=self.page.locator(selector).bounding_box()
                self.assertIsNotNone(box)
                self.assertGreaterEqual(box['x'],0)
                self.assertGreaterEqual(box['y'],0)
                self.assertLessEqual(box['x']+box['width'],w+1)
                self.assertLessEqual(box['y']+box['height'],h+1)
                self.assertGreaterEqual(box['height'],44)
                self.assertTrue(self.page.locator(selector).evaluate("e=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}"))
            self.page.screenshot(path=str(output/f'cockpit-sensors-{w}x{h}.png'))
            self.page.locator('#primitives summary').click()
            for selector in ['#cockpit-stop','#cockpit-settings','#close-cockpit','#forward','#backward','#left','#right']:
                self.assertTrue(self.page.locator(selector).evaluate("e=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}"),selector)
            for button in self.page.locator('#primitives [data-action]').all():
                button.scroll_into_view_if_needed()
                self.assertTrue(button.evaluate("e=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}"))
            self.page.screenshot(path=str(output/f'cockpit-primitives-{w}x{h}.png'))
            self.page.locator('#primitives summary').click()
        self.open_popup()
        self.page.screenshot(path=str(output/'cockpit-settings-small.png'))
        self.close_popup()
        self.sim_event({'event':'sensors','sensors':{'tof_status':2,'tof_mm':777,
            'ultrasonic':{'front':{'status':'stale','mm':500},'left':{'status':'unavailable'}}}})
        self.wait(lambda: self.page.locator('#cockpit-rear-state').inner_text()=='Tín hiệu yếu')
        for side in ['front','left','right','rear']:
            self.assertEqual(self.page.locator('#cockpit-'+side+'-mm').inner_text(),'—')
        self.assertEqual(self.page.locator('#cockpit-right-state').inner_text(),'Chưa có dữ liệu')
        self.mute_status=True
        self.page.wait_for_selector('#telemetry[data-fresh="false"]')
        for side in ['front','left','right','rear']:
            self.assertEqual(self.page.locator('#cockpit-'+side+'-state').inner_text(),'Chưa có dữ liệu')
        self.mute_status=False

    def test_57_wifi_history_and_independent_status(self):
        key = 'awcar-wifi-history-v1'
        self.wait(lambda: self.page.locator('#motion-wifi-name').inner_text() == 'Demo-Motion')
        self.assertEqual(self.page.locator('#brain-wifi-name').inner_text(), 'Demo-Brain')
        self.assertEqual(self.page.locator('#motion-wifi-ip').inner_text(), 'IP: 192.0.2.11')
        self.assertEqual(self.page.locator('#brain-wifi-ip').inner_text(), 'IP: 198.51.100.21')
        self.mute_status = True
        base = self.probe.latest
        # Inject only STATUS telemetry; commands continue to reach native Control.
        def report(motion, brain):
            self.relays[-1].send(json.dumps(dict(base, motion_network=motion, brain=brain)))
        self.page.locator('#password').fill('not-a-real-secret')
        marker = len(self.probe.sent)
        self.page.get_by_role('button', name='Demo-Brain', exact=True).click()
        self.assertEqual(self.page.locator('#ssid').input_value(), 'Demo-Brain')
        self.assertEqual(self.page.locator('#password').input_value(), '')
        self.assertFalse(self.probe.commands('wifi', marker))
        report(dict(base['motion_network'], online=False, ssid='Failed-Motion', ip='192.0.2.99'),
               dict(base['brain'], connected=False, wifi=True, ssid='Stale-Brain', ip='198.51.100.99'))
        self.wait(lambda: 'UART' in self.page.locator('#brain-wifi-state').inner_text())
        self.assertEqual(self.page.locator('#motion-wifi-ip').inner_text(), 'IP: —')
        self.assertEqual(self.page.locator('#brain-wifi-ip').inner_text(), 'IP: —')
        self.assertNotIn('Failed-Motion', self.page.locator('#wifi-history-list').inner_text())
        self.assertNotIn('Stale-Brain', self.page.locator('#wifi-history-list').inner_text())
        report(base['motion_network'], dict(base['brain'], connected=True, wifi=False, ip='0.0.0.0'))
        self.wait(lambda: 'mất Wi-Fi' in self.page.locator('#brain-wifi-state').inner_text())
        self.assertEqual(self.page.locator('#brain-wifi-ip').inner_text(), 'IP: —')
        unsafe = '<img src=x onerror=alert(1)>'
        report(dict(base['motion_network'], ssid=unsafe), base['brain'])
        self.wait(lambda: self.page.locator('#motion-wifi-name').inner_text() == unsafe)
        self.assertEqual(self.page.locator('#wifi-history-list img').count(), 0)
        for i in range(12):
            report(dict(base['motion_network'], ssid=f'Demo-{i}'), base['brain'])
            self.wait(lambda: self.page.locator('#motion-wifi-name').inner_text() == f'Demo-{i}')
        stored = self.page.evaluate('(key) => JSON.parse(localStorage.getItem(key))', key)
        self.assertEqual(len(stored['names']), 10)
        self.assertEqual(len(set(stored['names'])), 10)
        self.assertEqual(stored['names'][0], 'Demo-11')
        self.page.get_by_role('button', name='Xóa mạng khỏi lịch sử: Demo-10').click()
        self.assertNotIn('Demo-10', self.page.evaluate('(key) => JSON.parse(localStorage.getItem(key)).names', key))
        # Actual socket is still healthy; stale STATUS must clear current names/IPs.
        self.page.wait_for_selector('#telemetry[data-fresh="false"]')
        self.assertEqual(self.page.locator('#motion-wifi-ip').inner_text(), 'IP: —')
        self.assertEqual(self.page.locator('#brain-wifi-ip').inner_text(), 'IP: —')
        self.mute_status = False
        self.page.reload(wait_until='networkidle')
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.assertNotIn('Demo-10', self.page.evaluate('(key) => JSON.parse(localStorage.getItem(key)).names', key))
        self.assertIn('Demo-11', self.page.locator('#wifi-history-list').inner_text())
        self.page.locator('#wifi-history-clear').click()
        self.assertEqual(self.page.evaluate('(key) => JSON.parse(localStorage.getItem(key)).names', key), [])
        self.page.wait_for_timeout(250)
        self.assertEqual(self.page.locator('#wifi-history-list button').count(), 0)
        self.assertFalse(self.probe.commands('wifi', marker))

    def test_58_history_storage_failure_and_bad_values(self):
        key = 'awcar-wifi-history-v1'
        self.page.evaluate("key => localStorage.setItem(key, JSON.stringify({names:['',null,42,'x'.repeat(33),'ok','ok'],password:'discard'}))", key)
        self.page.reload(wait_until='networkidle')
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.assertEqual(self.page.locator('#wifi-history-list .history-row').count(), 3)
        stored = self.page.evaluate('(key) => JSON.parse(localStorage.getItem(key))', key)
        self.assertEqual(set(stored), {'names'})
        self.page.evaluate("() => { Storage.prototype.setItem = () => { throw new DOMException('blocked','QuotaExceededError'); }; }")
        self.page.locator('#wifi-history-clear').click()
        self.assertIn('Không lưu được', self.page.locator('#wifi-history-state').inner_text())
        self.assertEqual(self.page.locator('#wifi-history-list button').count(), 0)
        self.assertEqual(self.probe.errors, [])

    def test_10_status_gap_one_neutral_no_stop_flood(self):
        self.open_cockpit()
        self.mute_status = True
        self.page.keyboard.down("w")
        marker = len(self.probe.sent)
        self.page.wait_for_selector('#telemetry[data-fresh="false"]')
        self.assertIn("Chưa có trạng thái mới", self.page.locator("#motion-state").inner_text())
        self.page.wait_for_timeout(1050)
        self.assertEqual(len(self.probe.commands("neutral", marker)), 1)
        self.assertEqual(len(self.probe.commands("stop", marker)), 0)
        stale_marker = len(self.probe.sent)
        self.assert_no_drive(stale_marker)
        self.mute_status = False
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.wait_zero()
        self.assert_no_drive(stale_marker)
        self.page.keyboard.up("w")

    def test_11_ai_status_gap_sends_no_neutral(self):
        self.page.locator("#ai-mode").click()
        self.wait_mode("ai")
        marker = len(self.probe.sent)
        self.mute_status = True
        self.page.wait_for_selector('#telemetry[data-fresh="false"]')
        self.page.wait_for_timeout(600)
        self.assertFalse(self.probe.commands("neutral", marker))
        self.assertFalse(self.probe.commands("stop", marker))
        self.assert_no_drive(marker)
        self.mute_status = False

    def test_12_tab_takeover_close_code_and_explicit_reconnect(self):
        self.open_cockpit()
        self.page.keyboard.down("w")
        self.page.wait_for_timeout(100)
        second, second_probe = self.new_page()
        self.page.wait_for_selector("#cockpit-connection-note:not([hidden])")
        marker = len(self.probe.sent)
        note = self.page.locator("#connection-note").inner_text()
        self.assertIn("1001", note)
        self.assertIn("controller_replaced", note)
        self.wait_mode("manual", second, second_probe)
        self.wait_zero(second_probe, second)
        self.page.wait_for_timeout(650)
        self.assertEqual(self.probe.socket_count, 1, "No automatic reconnect after takeover")
        self.assert_no_drive(marker)
        self.page.keyboard.up("w")
        self.page.bring_to_front()
        self.open_popup()
        self.page.locator("#cockpit-reconnect").click()
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.assertEqual(self.probe.socket_count, 2)
        self.wait_zero()
        self.assert_no_drive(marker)
        second.close()

    def test_13_refresh_takes_over_zero_no_move_replay(self):
        self.open_cockpit()
        self.page.keyboard.down("w")
        self.wait(lambda: self.probe.latest.get("action") == "forward")
        old_generation = self.probe.latest["generation"]
        marker = len(self.probe.sent)
        self.page.reload(wait_until="networkidle")
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.wait(lambda: self.probe.latest.get("generation") != old_generation)
        self.wait_mode("manual")
        self.wait_zero()
        self.assertFalse(self.sim_state()['driver'])
        # The old document can legally repeat the hold between marker and
        # navigation. No drive may originate from the replacement socket.
        self.open_cockpit()
        new_socket = self.probe.socket_count
        self.page.keyboard.down("w")  # browser repeat while physically held
        self.page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyW', bubbles:true}))")
        self.page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyA', bubbles:true}))")
        self.page.wait_for_timeout(250)
        self.assertFalse([value for index, (_, value) in enumerate(self.probe.sent)
                          if index >= marker and self.probe.sent_sockets[index] == new_socket and value.get('t') == 'drive'])
        self.assertFalse(self.sim_state()['driver'])
        self.page.keyboard.up("w")
        self.assertEqual(self.probe.socket_count, 2)
        self.page.keyboard.down("w")
        self.wait(lambda: self.probe.latest.get('action') == 'forward', 'Fresh press must still work')
        self.page.keyboard.up("w")
        self.wait_zero()

    def test_45_refresh_with_two_held_keys_requires_both_releases(self):
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.page.keyboard.down('d')
        self.wait(lambda: self.probe.latest.get('action') == 'forward_right')
        old_generation = self.probe.latest['generation']
        self.page.reload(wait_until='networkidle')
        self.wait(lambda: self.probe.latest.get('generation') != old_generation)
        self.wait_zero()
        self.open_cockpit()
        marker = len(self.probe.sent)
        self.page.keyboard.up('w')
        self.page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyA', bubbles:true}))")
        self.assert_no_drive(marker)
        self.assertFalse(self.sim_state()['driver'])
        self.page.keyboard.up('d')
        self.page.keyboard.down('a')
        self.wait(lambda: self.probe.latest.get('action') == 'left')
        self.page.keyboard.up('a')
        self.wait_zero()

    def test_46_refresh_with_pointer_hold_never_replays(self):
        self.pointer_down()
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        old_generation = self.probe.latest['generation']
        self.page.reload(wait_until='networkidle')
        self.wait(lambda: self.probe.latest.get('generation') != old_generation)
        self.wait_zero()
        marker = len(self.probe.sent)
        self.page.mouse.up()
        self.assert_no_drive(marker)
        self.assertFalse(self.sim_state()['driver'])
        self.pointer_down()
        self.wait(lambda: self.probe.latest.get('action') == 'forward')
        self.page.mouse.up()
        self.wait_zero()

    def test_47_refresh_varied_heartbeat_phases(self):
        for delay_ms in (0, 10, 25, 49, 50, 75, 99, 125):
            with self.subTest(delay_ms=delay_ms):
                self.open_cockpit()
                self.page.keyboard.down('w')
                self.wait(lambda: self.probe.latest.get('action') == 'forward')
                old_generation = self.probe.latest['generation']
                self.page.wait_for_timeout(delay_ms)
                self.page.reload(wait_until='networkidle')
                self.wait(lambda: self.probe.latest.get('generation') != old_generation)
                self.wait_zero()
                self.open_cockpit()
                marker = len(self.probe.sent)
                self.page.keyboard.down('w')
                self.page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyW', bubbles:true}))")
                self.assert_no_drive(marker, duration=100)
                self.assertFalse(self.sim_state()['driver'])
                self.page.keyboard.up('w')

    def test_48_refresh_with_avoidance_enabled(self):
        self.page.locator('#avoidance-toggle').click()
        self.open_cockpit()
        self.page.keyboard.down('w')
        self.wait(lambda: any(command.get('avoid') for command in self.probe.commands('drive')))
        old_generation = self.probe.latest['generation']
        self.page.reload(wait_until='networkidle')
        self.wait(lambda: self.probe.latest.get('generation') != old_generation)
        self.wait_zero()
        self.open_cockpit()
        marker = len(self.probe.sent)
        self.page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyW', bubbles:true}))")
        self.assert_no_drive(marker)
        self.assertFalse(self.sim_state()['driver'])
        self.page.keyboard.up('w')

    def test_14_speed_and_all_four_directions(self):
        self.open_cockpit()
        self.open_popup()
        self.page.locator('#cockpit-speed').evaluate("el => { el.value = '47'; el.dispatchEvent(new Event('input', { bubbles: true })); }")
        self.assertEqual(self.page.locator('#cockpit-value').inner_text(), '47%')
        self.close_popup()
        signs = {"forward": (1, 1), "backward": (-1, -1), "left": (-1, 1), "right": (1, -1)}
        for action, (left_sign, right_sign) in signs.items():
            with self.subTest(action=action):
                marker = len(self.probe.sent)
                self.pointer_down(action)
                self.wait(lambda: bool(self.probe.commands("drive", marker)))
                first = self.probe.commands("drive", marker)[0]
                self.assertEqual((first["action"], first["speed"], first["avoid"]), (action, 81, False))
                self.wait(lambda: self.probe.latest.get("left", 0) * left_sign > 0 and self.probe.latest.get("right", 0) * right_sign > 0,
                          "Native C++ core reported wrong spin/drive polarity")
                self.page.mouse.up()
                self.wait_zero()

    def test_15_layout_status_and_screenshots(self):
        output = prepare_output()
        self.assertTrue(self.page.locator("#simulator").is_visible())
        self.assertIn("lệnh pwm", self.page.locator("#telemetry").inner_text().casefold())
        self.assertEqual(self.page.locator("main [data-action]").count(), 0)
        self.assertEqual(self.page.locator("#cockpit [data-action]").count(), 10)
        self.assertEqual(self.page.locator("#primitives [data-action]").count(), 6)
        self.assertEqual(self.probe.errors, [])
        for label, width, height in [("desktop", 1440, 1000), ("mobile", 390, 844), ("narrow", 320, 700)]:
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.evaluate("window.scrollTo(0, 0)")
            self.page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
            # Capture the viewport before full_page changes Chromium's capture
            # surface, so the fixed STOP dock is faithfully present in the PNG.
            self.page.screenshot(path=str(output / ("dashboard-" + label + "-viewport.png")))
            self.page.screenshot(path=str(output / ("dashboard-" + label + ".png")), full_page=True)
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)
            for scroll in [0, 800, 3000]:
                self.page.evaluate("y => window.scrollTo(0, y)", scroll)
                box = self.page.locator("#stop").bounding_box()
                self.assertIsNotNone(box)
                self.assertGreaterEqual(box["y"], 0)
                self.assertLessEqual(box["y"] + box["height"], height)
                self.assertGreaterEqual(box["height"], 54)
        for label, width, height in [("desktop", 1440, 900), ("landscape", 844, 390)]:
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.evaluate("window.scrollTo(0, 0)")
            self.open_cockpit()
            self.assertTrue(self.page.locator('#cockpit-simulator').is_visible())
            for selector in ['#cockpit-stop', '#forward', '#backward', '#left', '#right', '#cockpit-settings', '#close-cockpit']:
                box = self.page.locator(selector).bounding_box()
                self.assertIsNotNone(box)
                self.assertGreaterEqual(box['x'], 0)
                self.assertGreaterEqual(box['y'], 0)
                self.assertLessEqual(box['x'] + box['width'], width + 1)
                self.assertLessEqual(box['y'] + box['height'], height + 1)
            self.page.screenshot(path=str(output / ('cockpit-' + label + '.png')))
            self.close_cockpit()
        self.assertEqual(self.probe.errors, [])

    def test_16_ai_native_duration_stop_and_old_generation(self):
        self.page.locator("#ai-mode").click()
        self.wait_mode("ai")
        old_generation = self.probe.latest["generation"]
        self.sim_event({"event": "ai", "action": "forward", "speed": 36,
                        "duration_ms": 350, "generation": old_generation})
        self.wait(lambda: self.probe.latest.get("left", 0) > 0)
        self.assertIn("AI", self.page.locator("#motion-state").inner_text())
        self.wait_zero()
        self.wait(lambda: self.probe.latest.get("reason") == "ai_complete")
        self.sim_event({"event": "ai", "action": "left", "speed": 30,
                        "duration_ms": 2500, "generation": old_generation})
        self.wait(lambda: self.probe.latest.get("left", 0) < 0 and self.probe.latest.get("right", 0) > 0)
        self.page.locator("#stop").click()
        self.wait_mode("manual")
        self.wait_zero()
        self.assertNotEqual(self.probe.latest["generation"], old_generation)
        self.page.locator("#ai-mode").click()
        self.wait_mode("ai")
        self.sim_event({"event": "ai", "action": "forward", "speed": 60,
                        "duration_ms": 1000, "generation": old_generation}, accepted=False)
        self.page.wait_for_timeout(150)
        self.assertEqual(self.sim_state()["left"], 0)
        self.assertEqual(self.sim_state()["right"], 0)
        self.assertFalse(self.probe.commands("drive"), "The browser must not synthesize AI MOVE commands")

    def buffered_fixture(self):
        self.page.evaluate("""() => {
          const socket=window.__testSocket;
          let owner=socket, descriptor;
          while(owner && !descriptor) {
            descriptor=Object.getOwnPropertyDescriptor(owner,'bufferedAmount');owner=Object.getPrototypeOf(owner);
          }
          Object.defineProperty(socket, 'bufferedAmount', {
            configurable:true, get() { return window.__testBuffered ? 24 : descriptor.get ? descriptor.get.call(socket) : descriptor.value; }
          });
        }""")

    def test_19_brief_socket_backpressure_keeps_physical_hold(self):
        self.buffered_fixture();self.pointer_down()
        self.wait(lambda: self.sim_state()['left'] > 0)
        marker=len(self.probe.sent)
        for _ in range(4):
            # Clear in the browser: Python/CI scheduling must not accidentally
            # extend an intended60ms injection into a >150ms real blockage.
            self.page.evaluate('window.__testBuffered=true; setTimeout(()=>window.__testBuffered=false,60)')
            self.page.wait_for_timeout(200)
            self.assertTrue(self.page.locator('#forward').evaluate("e=>e.classList.contains('is-held')"),
                            'A brief busy socket must skip a repeat, not cancel the physical hold: '
                            +self.page.locator('#notice').inner_text()+' '+str(self.page.evaluate('window.__inputTrace.slice(-6)')))
        self.assertFalse(self.probe.commands('neutral',marker))
        self.assertGreaterEqual(len(self.probe.commands('drive',marker)),6)
        self.page.mouse.up();self.wait_zero()

    def test_20_sustained_backpressure_requires_a_fresh_press(self):
        self.buffered_fixture();self.pointer_down()
        self.wait(lambda: self.sim_state()['left'] > 0)
        marker=len(self.probe.sent)
        self.page.evaluate('window.__testBuffered=true');self.page.wait_for_timeout(350)
        self.assertFalse(self.page.locator('#forward').evaluate("e=>e.classList.contains('is-held')"))
        self.page.evaluate('window.__testBuffered=false');self.page.wait_for_timeout(180)
        self.assertFalse(self.probe.commands('drive',marker),'No buffered MOVE replay after cancellation')
        self.wait_zero();self.page.mouse.up()
        self.pointer_down();self.wait(lambda:self.sim_state()['left']>0)
        self.page.mouse.up();self.wait_zero()

    def test_53_hold_timer_gap_is_not_replayed(self):
        self.open_cockpit()
        for avoid, pause in ((True, 300), (False, 550)):
            toggle=self.page.locator('#cockpit-avoidance')
            if (toggle.get_attribute('aria-pressed')=='true') != avoid:
                self.cockpit_avoidance()
            self.pointer_down()
            self.wait(lambda:self.sim_state()['left']>0)
            # A transient event-loop stall still within the actual lease.
            self.page.evaluate("() => { const until=performance.now()+100; while(performance.now()<until) {} }")
            self.page.wait_for_timeout(100)
            self.assertTrue(self.page.locator('#forward').evaluate("e=>e.classList.contains('is-held')"))
            self.page.evaluate("ms => { const until=performance.now()+ms; while(performance.now()<until) {} }",pause)
            self.wait(lambda:not self.page.locator('#forward').evaluate("e=>e.classList.contains('is-held')"))
            trace=self.page.evaluate('window.awcarHoldDiagnostics()')
            self.assertEqual(trace['lastEnd']['reason'],'send_gap',trace)
            self.assertTrue(any(e['event']=='send' and e['seq']>0 for e in trace['events']),trace)
            marker=len(self.probe.sent)
            self.page.wait_for_timeout(300)
            self.assertFalse(self.probe.commands('drive',marker),'Delayed timer must not replay')
            self.wait_zero();self.page.mouse.up()
            self.pointer_down();self.wait(lambda:self.sim_state()['left']>0)
            self.page.mouse.up();self.wait_zero()

    def test_21_touch_hold_through_status_updates(self):
        self.page.set_viewport_size({'width':844,'height':390})
        self.open_cockpit()
        self.page.locator('#forward').scroll_into_view_if_needed()
        box=self.page.locator('#forward').bounding_box();self.assertIsNotNone(box)
        cdp=self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled',{'enabled':True})
        point={'x':box['x']+box['width']/2,'y':box['y']+box['height']/2}
        cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[point]})
        self.wait(lambda:self.sim_state()['left']>0)
        marker=len(self.probe.sent);self.page.wait_for_timeout(3000)
        self.assertGreaterEqual(len(self.probe.commands('drive',marker)),45)
        self.assertFalse(self.probe.commands('neutral',marker))
        self.assertEqual(self.sim_state()['left'],864)
        cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
        self.wait_zero();cdp.detach()

    def test_22_ai_omitted_duration_defaults_to_three_seconds(self):
        self.page.locator('#ai-mode').click();self.wait_mode('ai')
        self.sim_event({'event':'ai','action':'forward','speed':30})
        self.wait(lambda:self.sim_state()['left']>0)
        self.page.wait_for_timeout(1150)
        self.assertEqual(self.sim_state()['left'],405,'Default AI action must outlast one second')
        self.wait(lambda:self.sim_state()['reason']=='ai_complete',timeout=3)
        self.wait_zero()

    def start_latency_observer(self):
        self.page.goto(OPTIONS['url'].rstrip('/')+'/#latency',wait_until='networkidle')
        self.page.wait_for_selector('#latency-readout')
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.page.wait_for_timeout(150);self.wait_zero()

    def test_23_latency_observer_records_four_buttons(self):
        self.start_latency_observer();self.open_cockpit();marker=len(self.probe.sent)
        for action in ['forward','backward','left','right']:
            self.page.locator('#'+action).evaluate("e=>e.scrollIntoView({block:'center'})")
            self.pointer_down(action)
            self.page.wait_for_timeout(350)
            self.assertTrue(any(v['action']==action for v in self.probe.commands('latency',marker)),
                            self.page.locator('#latency-readout').inner_text()+' '+str(self.probe.latest)+' '+str(self.probe.errors))
            self.page.mouse.up();self.wait_zero();self.page.wait_for_timeout(80)
        records=self.probe.commands('latency',marker)
        self.assertEqual(len(records),4)
        self.assertTrue(all(0<=v['dispatch_us']<=v['confirm_us']<2000000 for v in records))
        self.assertIn('Tiến · 1',self.page.locator('#latency-readout').inner_text())
        self.assertEqual(self.probe.errors,[])

    def test_24_latency_observer_cancels_old_generation(self):
        self.start_latency_observer();self.open_cockpit();marker=len(self.probe.sent)
        self.page.locator('#forward').evaluate("e=>e.scrollIntoView({block:'center'})")
        self.pointer_down('forward');self.sim_event({'event':'maintenance','enabled':True})
        self.page.wait_for_timeout(300);self.page.mouse.up()
        self.assertFalse(self.probe.commands('latency',marker))
        self.assertIn('Lượt chưa xác nhận/hủy: 1',self.page.locator('#latency-readout').inner_text())
        self.assertEqual(self.sim_state()['left'],0)

    def test_25_command_status_snapshot_is_after_control_tick(self):
        self.pointer_down('forward')
        self.wait(lambda:self.probe.latest.get('left')==864)
        marker=len(self.probe.statuses)
        self.page.evaluate("""() => {
          for (let i=0;i<5;i++) {
            window.__testSocket.send(JSON.stringify({t:'drive',action:'forward',speed:64}));
            window.__testSocket.send(JSON.stringify({t:'status'}));
          }
        }""")
        self.wait(lambda:len(self.probe.statuses)>=marker+5)
        replies=self.probe.statuses[marker:]
        self.assertFalse(any(s.get('action')=='forward' and s.get('left')==864 and
                             s.get('reason')=='released' for s in replies),
                         'STATUS must not expose the intermediate target-before-tick state')
        self.page.mouse.up()
        self.page.locator('#cockpit-stop').click();self.wait_zero()

    def test_26_unchanged_status_avoids_text_mutations_but_new_duty_renders(self):
        self.page.evaluate("""() => {
          window.__stableWrites=0;
          window.__stableObserver=new MutationObserver(rows=>{window.__stableWrites+=rows.length;});
          for(const id of ['build','left-duty','right-duty','mode-hint','listen-state'])
            window.__stableObserver.observe(document.getElementById(id),{childList:true,characterData:true,subtree:true});
        }""")
        marker=len(self.probe.statuses)
        self.wait(lambda:len(self.probe.statuses)>=marker+10)
        self.assertEqual(self.page.evaluate('window.__stableWrites'),0,
                         'Identical fields must not be rewritten on each STATUS')
        self.pointer_down('forward')
        self.wait(lambda:self.page.locator('#left-duty').inner_text()=='+864')
        self.assertEqual(self.page.locator('#right-duty').inner_text(),'+864')
        self.page.mouse.up();self.wait_zero()
        self.wait(lambda:self.page.locator('#left-duty').inner_text()=='0')
        self.assertGreater(self.page.evaluate('window.__stableWrites'),0,
                           'Changed duty must still render')
        self.page.evaluate('window.__stableObserver.disconnect()')

    def test_27_six_extra_primitives_zero_minimum_full_and_release(self):
        self.open_cockpit()
        self.page.locator('#primitives summary').click()
        for throttle, speed, full, half in ((0, 0, 0, 0), (1, 64, 864, 432), (100, 100, 1350, 675)):
            self.page.locator('#cockpit-speed').evaluate("(e,v)=>{e.value=String(v);e.dispatchEvent(new Event('input',{bubbles:true}));}", throttle)
            expected = {'forward_left': (half, full), 'forward_right': (full, half),
                        'backward_left': (-full, -half), 'backward_right': (-half, -full),
                        'pivot_left': (0, full), 'pivot_right': (full, 0)}
            for action, values in expected.items():
                # The fixed STOP dock overlaps the bottom of the viewport.
                # Center the target and hit-test before using raw mouse coords.
                self.page.locator('#'+action).evaluate("e=>e.scrollIntoView({block:'center'})")
                self.page.wait_for_function("id=>{const e=document.getElementById(id),r=e.getBoundingClientRect();return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('[data-action]')===e;}",arg=action)
                marker = len(self.probe.sent)
                self.pointer_down(action)
                self.wait(lambda: bool(self.probe.commands('drive', marker)))
                self.assertEqual(self.probe.commands('drive', marker)[0]['speed'], speed)
                try:
                    self.wait(lambda: (self.probe.latest.get('left'),self.probe.latest.get('right'))==values,
                              'Wrong primitive duty: '+action)
                except AssertionError:
                    self.page.screenshot(path=str(prepare_output()/('failure-'+action+'.png')))
                    print('primitive failure:',action,throttle,values,self.sim_state(),
                          self.page.evaluate('window.__inputTrace.slice(-8)'))
                    raise
                self.page.wait_for_timeout(120)
                self.page.mouse.up();self.wait_zero()
        self.page.locator('#telemetry details').evaluate('e=>e.open=true')
        self.assertIn('Tắt',self.page.locator('#startup-state').inner_text())
        self.assertEqual(self.probe.errors,[])

    def test_28_closing_primitive_group_cancels_hold_without_replay(self):
        self.open_cockpit()
        self.page.locator('#primitives summary').click()
        self.page.locator('#forward_left').evaluate("e=>e.scrollIntoView({block:'center'})")
        self.pointer_down('forward_left')
        self.wait(lambda:self.probe.latest.get('left')==432)
        marker=len(self.probe.sent)
        self.page.locator('#primitives').evaluate('e=>e.open=false')
        self.wait(lambda:bool(self.probe.commands('neutral',marker)))
        self.wait_zero();self.page.mouse.up()
        marker=len(self.probe.sent)
        self.page.locator('#primitives').evaluate('e=>e.open=true')
        self.assert_no_drive(marker)

    def test_29_extra_primitives_ai_and_old_generation_rejected(self):
        self.page.locator('#ai-mode').click();self.wait_mode('ai')
        self.open_cockpit()
        self.page.locator('#primitives summary').click()
        expected={'forward_left':(203,405),'forward_right':(405,203),
                  'backward_left':(-405,-203),'backward_right':(-203,-405),
                  'pivot_left':(0,405),'pivot_right':(405,0)}
        for action,values in expected.items():
            self.assertTrue(self.page.locator('#'+action).is_disabled())
            self.sim_event({'event':'ai','action':action,'speed':30,'duration_ms':400})
            self.wait(lambda:(self.probe.latest.get('left'),self.probe.latest.get('right'))==values)
            self.wait_zero()
        old=self.sim_state()['generation']
        self.page.locator('#cockpit-stop').click();self.wait_mode('manual');self.wait_zero()
        self.sim_event({'event':'ai','action':'backward_left','generation':old},accepted=False)
        self.wait_zero()

    def test_30_extra_mobile_touch_hold_and_cancel(self):
        self.page.set_viewport_size({'width':844,'height':390})
        self.open_cockpit()
        self.page.locator('#primitives summary').click()
        button=self.page.locator('#backward_left');button.evaluate("e=>e.scrollIntoView({block:'center'})")
        box=button.bounding_box()
        self.assertIsNotNone(box)
        cdp=self.context.new_cdp_session(self.page)
        cdp.send('Emulation.setTouchEmulationEnabled',{'enabled':True})
        point={'x':box['x']+box['width']/2,'y':box['y']+box['height']/2}
        cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[point]})
        try:
            self.wait(lambda:self.probe.latest.get('left')==-864 and self.probe.latest.get('right')==-432)
        except AssertionError:
            self.page.screenshot(path=str(prepare_output()/'failure-touch.png'))
            print('touch failure:',self.sim_state(),self.page.evaluate('window.__inputTrace.slice(-8)'))
            raise
        self.page.wait_for_timeout(1200)
        self.assertEqual(self.sim_state()['left'],-864)
        cdp.send('Input.dispatchTouchEvent',{'type':'touchCancel','touchPoints':[]})
        self.wait_zero()
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'),844)

    def test_31_sensor_status_updates_without_interfering_with_hold(self):
        self.page.set_viewport_size({'width': 844, 'height': 390})
        self.open_cockpit()
        self.page.locator('#forward').scroll_into_view_if_needed()
        self.pointer_down()
        self.wait(lambda: self.probe.latest.get('left') == 864)
        self.sim_event({'event': 'sensors', 'sensors': {
            'tof_status': 0, 'tof_mm': 400, 'edge_do': [0, 1], 'mpu_status': 'ok', 'mpu_who_am_i': 0x74,
            'accel_mg': [10, -20, 980], 'gyro_dps10': [15, 0, -25],
            'ultrasonic': {'front': {'status': 'ok', 'mm': 250},
                           'left': {'status': 'no_echo'},
                           'right': {'status': 'ok', 'mm': 480}}}})
        self.wait(lambda: self.page.locator('#sensor-range').inner_text() == '400 mm')
        self.assertEqual(self.page.locator('#sensor-edge').inner_text(), 'Trái 0 · Phải 1')
        self.assertIn('MPU6515', self.page.locator('#sensor-mpu-label').inner_text())
        self.assertIn('10 / -20 / 980 mg', self.page.locator('#sensor-accel').inner_text())
        self.assertIn('1,5 / 0 / -2,5 °/s', self.page.locator('#sensor-gyro').inner_text())
        self.assertEqual(self.page.locator('#sonar-front').inner_text(), '250 mm')
        self.assertEqual(self.page.locator('#sonar-left').inner_text(), '—')
        self.assertIn('Không có phản hồi', self.page.locator('#sonar-left-state').inner_text())
        self.assertEqual(self.page.locator('#sonar-right').inner_text(), '480 mm')
        self.sim_event({'event': 'sensors', 'sensors': {
            'tof_status': 2, 'edge_do': [1, 0], 'mpu_status': 'stale',
            'ultrasonic': {'front': {'status': 'stale'},
                           'left': {'status': 'ok', 'mm': 320},
                           'right': {'status': 'echo_busy'}}}})
        self.wait(lambda: self.page.locator('#sensor-range-state').inner_text() == 'Tín hiệu yếu')
        self.assertEqual(self.page.locator('#sensor-range').inner_text(), '—')
        self.assertEqual(self.page.locator('#sensor-edge').inner_text(), 'Trái 1 · Phải 0')
        self.assertIn('quá hạn', self.page.locator('#sensor-mpu-state').inner_text())
        self.assertNotIn('mg', self.page.locator('#sensor-accel').inner_text())
        self.assertEqual(self.page.locator('#sonar-front').inner_text(), '—')
        self.assertIn('quá hạn', self.page.locator('#sonar-front-state').inner_text())
        self.assertEqual(self.page.locator('#sonar-left').inner_text(), '320 mm')
        self.assertEqual(self.page.locator('#sonar-right').inner_text(), '—')
        self.assertEqual(self.sim_state()['left'], 864)
        self.page.mouse.up()
        self.wait_zero()
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 844)

    def test_31_sensor_display_age_boundaries(self):
        # Send the actual vehicle-lab telemetry payload through the native
        # simulator's WebSocket, using exact synthetic timestamps (no jitter).
        sys.path.insert(0, str(ROOT / 'test'))
        try:
            from vehicle_sim.telemetry import range_telemetry
        finally:
            sys.path.pop(0)
        started = [1000000]*4
        sampled = [1010000]*3 + [1033000]
        distances = [100, 200, 300, 400]
        for base, limit in ((started[0], 250000), (started[0], 750000), (sampled[3], 800000)):
            for offset in (-1, 0, 1):
                now = base + limit + offset
                with self.subTest(limit=limit, offset=offset):
                    sensors, _, _, control = range_telemetry(distances, [0]*4, started, sampled, now, 0)
                    self.assertEqual(control, [now-started[0] <= 250000]*4)
                    self.sim_event({'event': 'sensors', 'sensors': sensors})
                    sonar_fresh = now-started[0] <= 750000
                    rear_fresh = now-sampled[3] <= 800000
                    for side, mm in zip(('front', 'left', 'right'), distances):
                        expected = f'{mm} mm' if sonar_fresh else '—'
                        self.wait(lambda: self.page.locator('#sonar-'+side).inner_text() == expected)
                        self.assertEqual(self.page.locator('#sonar-'+side+'-state').inner_text(),
                                         'Đang đo' if sonar_fresh else 'Mẫu quá hạn')
                    self.wait(lambda: self.page.locator('#sensor-range').inner_text() == ('400 mm' if rear_fresh else '—'))
                    self.assertEqual(self.page.locator('#sensor-range-state').inner_text(),
                                     'Mẫu hợp lệ' if rear_fresh else 'Dữ liệu quá hạn')

    def test_32_latency_hash_uses_the_open_status_connection(self):
        requests = []
        sockets = []
        self.page.on('request', lambda request: requests.append(request.url))
        self.page.on('websocket', lambda socket: sockets.append(socket.url))
        generation = self.probe.latest['generation']
        self.page.evaluate("location.hash = '#latency'")
        self.page.wait_for_selector('#latency-readout')
        self.open_cockpit()
        self.page.locator('#forward').scroll_into_view_if_needed()
        self.pointer_down()
        self.wait(lambda: len(self.probe.commands('latency')) == 1)
        self.assertIn('Tiến · 1', self.page.locator('#latency-readout').inner_text())
        self.page.mouse.up()
        self.wait_zero()
        self.page.evaluate("location.hash = ''")
        self.page.wait_for_selector('#latency-panel', state='hidden')
        self.assertEqual(self.probe.latest['generation'], generation)
        self.assertFalse(sockets)
        self.assertFalse(requests)

    def test_33_socket_drop_reconnects_without_resuming_held_input(self):
        self.pointer_down()
        self.wait(lambda: self.sim_state()['left'] > 0)
        marker = len(self.probe.sent)
        self.relays[-1].close(code=1011, reason='simulated_drop')
        self.wait(lambda: self.probe.socket_count == 2)
        self.page.wait_for_selector('#telemetry[data-fresh="true"]')
        self.wait_zero()
        self.assert_no_drive(marker)
        self.page.mouse.up()
        self.pointer_down()
        self.wait(lambda: self.sim_state()['left'] > 0)
        self.page.mouse.up()
        self.wait_zero()

    def test_34_probe_ack_arrives_without_periodic_status(self):
        self.page.evaluate("location.hash = '#latency'")
        self.page.wait_for_selector('#latency-readout')
        self.open_cockpit()
        self.page.locator('#forward').scroll_into_view_if_needed()
        self.mute_status = True
        self.pointer_down()
        self.wait(lambda: 'ACK chủ động' in self.page.locator('#latency-segments').inner_text())
        self.assertIn('Tiến · 1', self.page.locator('#latency-readout').inner_text())
        self.assertFalse(self.probe.commands('probe_status'))
        self.page.mouse.up()
        self.mute_status = False
        self.wait_zero()

    def test_18_maintenance_clears_held_and_never_replays(self):
        self.open_cockpit()
        self.page.locator('#forward').hover()
        self.page.mouse.down()
        self.wait(lambda:self.probe.latest.get('left',0)>0)
        self.sim_event({'event':'maintenance','enabled':True})
        self.wait(lambda:self.probe.latest.get('maintenance') is True)
        self.wait_zero()
        self.assertTrue(self.page.locator('#forward').is_disabled())
        self.assertTrue(self.page.locator('#ai-mode').is_disabled())
        self.assertIn('bảo trì',self.page.locator('#mode-hint').inner_text())
        self.assertFalse(self.sim_state()['driver'])
        self.page.mouse.up()
        self.sim_event({'event':'maintenance','enabled':False})
        self.wait(lambda:self.probe.latest.get('maintenance') is False)
        self.page.wait_for_timeout(650)
        self.wait_zero()
        self.assertFalse(self.sim_state()['driver'])

    def test_17_ai_continues_when_web_disconnects(self):
        self.page.locator("#ai-mode").click()
        self.wait_mode("ai")
        self.sim_event({"event": "ai", "action": "forward", "speed": 30,
                        "duration_ms": 1600, "generation": self.probe.latest["generation"]})
        self.wait(lambda: self.probe.latest.get("left", 0) > 0)
        marker = len(self.probe.sent)
        monitor = self.context.new_page()  # No WebSocket; inspect native state only.
        self.page.close()
        monitor.wait_for_timeout(100)
        state = self.sim_state()
        self.assertEqual(state["mode"], "ai")
        self.assertGreater(state["left"], 0)
        self.assertFalse(self.probe.commands("neutral", marker))
        self.assertFalse(self.probe.commands("stop", marker))
        self.wait(lambda: self.sim_state().get("reason") == "ai_complete", page=monitor)
        self.assertEqual(self.sim_state()["left"], 0)
        self.assertEqual(self.sim_state()["right"], 0)


def capture_static_layout():
    """Offline layout only; never manufacture status or simulate the arbiter."""
    from playwright.sync_api import sync_playwright

    output = prepare_output()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto((ROOT / "esp/motion/web/index.html").as_uri(), wait_until="networkidle")
            for name, width, height in [("desktop", 1440, 1000), ("mobile", 390, 844), ("narrow", 320, 700)]:
                page.set_viewport_size({"width": width, "height": height})
                page.evaluate("window.scrollTo(0, 0)")
                if page.evaluate("document.documentElement.scrollWidth") > width:
                    raise AssertionError("Layout overflows at " + str(width))
                page.screenshot(path=str(output / ("layout-offline-" + name + ".png")), full_page=True)
                for scroll in [0, 3000]:
                    page.evaluate("y => window.scrollTo(0, y)", scroll)
                    box = page.locator("#stop").bounding_box()
                    if not box or box["y"] < 0 or box["y"] + box["height"] > height:
                        raise AssertionError("STOP is not fully in the viewport")
            print("Offline layout checked at 1440, 390, 320 px. No motion/hardware claims.")
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8783)
    parser.add_argument("--url", help="Native simulator URL (default http://127.0.0.1:<port>)")
    parser.add_argument("--output", type=Path, default=OPTIONS["output"])
    parser.add_argument("--only", help="Run tests whose names contain this text")
    parser.add_argument("--layout-only", action="store_true", help="Offline static layout only; no control behavior claims")
    parser.add_argument("--lease-trace", action="store_true", help="Export bounded input/WS/STATUS timeline, without credentials")
    args = parser.parse_args()
    OPTIONS.update(url=args.url or f"http://127.0.0.1:{args.port}", output=args.output, lease_trace=args.lease_trace)
    if args.layout_only:
        capture_static_layout()
        return 0
    loader = unittest.TestLoader()
    if args.only:
        loader.testNamePatterns = ["*" + args.only + "*"]
    result = unittest.TextTestRunner(verbosity=2).run(loader.loadTestsFromTestCase(DashboardTests))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
