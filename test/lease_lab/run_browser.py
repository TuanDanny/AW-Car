"""Loopback-only browser/transport lease lab using the real AW-Car dashboard.

The relay models one synchronous HTTPD server task: it accepts browser frames
into a FIFO, dispatches one frame to the existing vehicle simulator, waits for
its reply, then blocks before sending that reply to the browser. While blocked,
new frames can arrive into the FIFO but are not dispatched. This is a transport
model, not an ESP-IDF HTTPD implementation or a hardware test.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import deque
import contextlib
from datetime import datetime
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "build/python_packages"))

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from playwright.async_api import async_playwright

EVENT_LIMIT = 60000
ALLOWED_TYPES = {"status", "drive", "neutral", "stop", "mode", "clearance", "listen"}
ALLOWED_ACTIONS = {
    "forward", "backward", "left", "right", "forward_left", "forward_right",
    "backward_left", "backward_right", "pivot_left", "pivot_right",
}

BROWSER_TRACE = r"""(() => {
  const events = [];
  let dropped = 0;
  function record(event, fields={}) {
    if (events.length >= 20000) { ++dropped; return; }
    events.push({event, browser_ms:performance.now(), time_origin_ms:performance.timeOrigin, ...fields});
  }
  window.__leaseLabTrace = () => ({clock:'performance.now() ms; time_origin_ms is epoch ms',
    events:events.slice(), dropped, hold:window.awcarHoldDiagnostics?.() ?? null});
  for (const name of ['pointerdown','pointerup','pointercancel','lostpointercapture'])
    window.addEventListener(name,e=>record(name,{pointer:e.pointerId,
      action:e.target.closest?.('[data-action]')?.dataset.action ?? null}),true);
  for (const name of ['keydown','keyup']) window.addEventListener(name,e=>{
    if (['KeyW','KeyA','KeyS','KeyD','Space'].includes(e.code))
      record(name,{code:e.code,repeat:e.repeat});
  },true);
  for (const name of ['blur','pagehide','pageshow']) window.addEventListener(name,()=>record(name));
  document.addEventListener('visibilitychange',()=>record('visibilitychange',{hidden:document.hidden}));
  const originalSend=WebSocket.prototype.send;
  WebSocket.prototype.send=function(payload) {
    const result=originalSend.call(this,payload);
    try {
      const x=JSON.parse(payload);
      if (['drive','neutral','stop','status','mode','clearance'].includes(x.t))
        record('ws_send_returned',{kind:x.t,seq:x.hold_seq??null,generation:x.generation??null,
          client_ms:x.hold_ms??null,action:x.action??null,buffered:this.bufferedAmount});
    } catch {}
    return result;
  };
  const originalAdd=WebSocket.prototype.addEventListener;
  WebSocket.prototype.addEventListener=function(type,listener,options) {
    if (type==='message' && !this.__leaseLabObserved) {
      this.__leaseLabObserved=true;
      originalAdd.call(this,'message',event=>{
        try { const x=JSON.parse(event.data); record('ws_message',{kind:x.t??'unknown',
          generation:x.generation??null,phase:x.front_avoidance??null,action:x.action??null,
          pwm:[x.left??null,x.right??null],reason:x.reason??null}); } catch {}
      });
    }
    return originalAdd.call(this,type,listener,options);
  };
})();"""


def monotonic_us() -> int:
    return time.monotonic_ns() // 1000


class Recorder:
    def __init__(self, limit: int = EVENT_LIMIT):
        self.events: deque[dict[str, Any]] = deque(maxlen=limit)
        self.dropped = 0

    def add(self, event: str, **fields: Any) -> dict[str, Any]:
        if len(self.events) == self.events.maxlen:
            self.dropped += 1
        item = {"event": event, "host_us": monotonic_us(), **fields}
        self.events.append(item)
        return item

    def snapshot(self) -> dict[str, Any]:
        return {"clock": "host monotonic microseconds", "dropped": self.dropped,
                "events": list(self.events)}


class DelayPolicy:
    """One-shot delays are armed by the test after a healthy hold is running."""
    def __init__(self):
        self.delay_ms = {"status": 0, "drive": 0}
        self.remaining: dict[str, int | None] = {"status": 0, "drive": 0}

    def set_once(self, kind: str, delay_ms: int) -> None:
        if kind not in self.delay_ms or delay_ms < 0:
            raise ValueError("unsupported delay policy")
        self.delay_ms[kind] = delay_ms
        self.remaining[kind] = 1

    def take(self, kind: str) -> int:
        remaining = self.remaining.get(kind, 0)
        if not remaining:
            return 0
        if remaining is not None:
            self.remaining[kind] = remaining - 1
        return self.delay_ms[kind]


class BlockingRelay:
    """Loopback WebSocket relay with a receive FIFO and one serial dispatcher."""
    def __init__(self, upstream_port: int, relay_port: int):
        self.upstream_port = upstream_port
        self.relay_port = relay_port
        self.upstream_url = f"http://127.0.0.1:{upstream_port}"
        self.recorder = Recorder()
        self.policy = DelayPolicy()
        self.session: ClientSession | None = None
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None
        self.next_connection = 0

    async def start(self) -> None:
        self.session = ClientSession(timeout=ClientTimeout(total=None, sock_connect=3, sock_read=10))
        app = web.Application(client_max_size=1024)
        app.router.add_get("/ws", self.websocket)
        app.router.add_get("/dashboard", self.dashboard)
        app.router.add_get("/", self.dashboard)
        app.router.add_get("/favicon.ico", self.favicon)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, "127.0.0.1", self.relay_port)
        await self.site.start()

    async def close(self) -> None:
        if self.runner:
            await self.runner.cleanup()
        if self.session:
            await self.session.close()

    @staticmethod
    def _loopback(request: web.Request) -> bool:
        try:
            return ipaddress.ip_address(request.remote or "").is_loopback
        except ValueError:
            return False

    async def dashboard(self, request: web.Request) -> web.StreamResponse:
        if not self._loopback(request) or not self.session:
            raise web.HTTPForbidden()
        self.recorder.add("http_dashboard_request", path=request.path)
        target = self.upstream_url + request.path_qs
        async with self.session.get(target, headers={"Accept": request.headers.get("Accept", "*/*")}) as response:
            body = await response.read()
            return web.Response(body=body, status=response.status,
                                headers={"Content-Type": response.headers.get("Content-Type", "text/html"),
                                         "Cache-Control": "no-store"})

    async def favicon(self, request: web.Request) -> web.Response:
        if not self._loopback(request):
            raise web.HTTPForbidden()
        return web.Response(status=204)

    async def websocket(self, request: web.Request) -> web.StreamResponse:
        expected_origin = f"http://127.0.0.1:{self.relay_port}"
        if not self._loopback(request) or request.headers.get("Origin") != expected_origin or not self.session:
            self.recorder.add("websocket_rejected", remote=request.remote,
                              origin=request.headers.get("Origin"))
            raise web.HTTPForbidden(text="loopback_origin_required")

        self.next_connection += 1
        connection = self.next_connection
        client = web.WebSocketResponse(max_msg_size=512, heartbeat=20, autoping=True)
        await client.prepare(request)
        self.recorder.add("websocket_accepted", connection=connection, remote=request.remote)
        upstream = None
        try:
            upstream = await self.session.ws_connect(
                # Simulator STATUS is larger than command frames; the 512-byte
                # cap applies to browser commands at the relay boundary only.
                self.upstream_url + "/ws", max_msg_size=16 * 1024, heartbeat=20,
                origin=self.upstream_url,
            )
            initial = await upstream.receive(timeout=5)
            if initial.type != WSMsgType.TEXT:
                raise RuntimeError(f"vehicle simulator initial WS frame type={initial.type} "
                                    f"data={str(initial.data)[:160]} error={upstream.exception()}")
            await client.send_str(initial.data)
            self.recorder.add("upstream_initial_status", connection=connection)

            inbound: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=4096)
            outbound: asyncio.Queue[WSMsgType | None] = asyncio.Queue(maxsize=256)

            async def receive_client() -> None:
                frame_serial = 0
                try:
                    async for message in client:
                        if message.type != WSMsgType.TEXT:
                            continue
                        try:
                            payload = json.loads(message.data)
                        except ValueError:
                            payload = None
                        kind = payload.get("t") if isinstance(payload, dict) else "invalid"
                        if kind not in ALLOWED_TYPES:
                            self.recorder.add("command_rejected_by_relay", connection=connection,
                                              request_type=kind)
                            await client.close(code=1008, message=b"unsupported_lab_command")
                            break
                        if kind == "drive":
                            action, speed = payload.get("action"), payload.get("speed")
                            if action not in ALLOWED_ACTIONS or type(speed) is not int or not 0 <= speed <= 100:
                                await client.close(code=1008, message=b"invalid_lab_drive")
                                break
                        frame_serial += 1
                        item = {"data": message.data, "kind": kind, "seq": payload.get("hold_seq"),
                                "generation": payload.get("generation"), "action": payload.get("action"),
                                "frame_id": frame_serial, "arrival_us": monotonic_us()}
                        await inbound.put(item)
                        self.recorder.add("frame_arrival", connection=connection, request_type=kind,
                                          seq=item["seq"], generation=item["generation"],
                                          action=item["action"], frame_id=frame_serial,
                                          queue_depth=inbound.qsize())
                finally:
                    await inbound.put(None)

            async def receive_upstream() -> None:
                try:
                    async for message in upstream:
                        await outbound.put(message)
                finally:
                    await outbound.put(None)

            async def next_response() -> WSMsgType:
                while True:
                    message = await outbound.get()
                    if message is None:
                        raise RuntimeError("vehicle simulator WebSocket closed before replying")
                    if message.type == WSMsgType.TEXT:
                        try:
                            value = json.loads(message.data)
                        except ValueError:
                            value = {}
                        # Probe ACK is asynchronous and belongs to the preceding
                        # drive. Forward it without consuming the next command's reply.
                        if isinstance(value, dict) and value.get("t") in ("probe_ack", "probe_status"):
                            await client.send_str(message.data)
                            self.recorder.add("async_probe_reply_forwarded", connection=connection,
                                              response_type=value.get("t"))
                            continue
                    return message

            async def dispatch_fifo() -> None:
                while True:
                    item = await inbound.get()
                    if item is None:
                        break
                    dispatch_us = monotonic_us()
                    self.recorder.add("handler_dispatch", connection=connection,
                                      request_type=item["kind"], seq=item["seq"],
                                      frame_id=item["frame_id"],
                                      queue_wait_us=dispatch_us-item["arrival_us"],
                                      queue_depth=inbound.qsize())
                    await upstream.send_str(item["data"])
                    response = await next_response()
                    response_us = monotonic_us()
                    response_type = "unknown"
                    if response.type == WSMsgType.TEXT:
                        try:
                            response_type = json.loads(response.data).get("t", "unknown")
                        except (ValueError, AttributeError):
                            pass
                    delay_ms = self.policy.take(item["kind"])
                    block_start = self.recorder.add(
                        "response_block_start", connection=connection, request_type=item["kind"],
                        response_type=response_type, seq=item["seq"], delay_ms=delay_ms,
                        upstream_reply_us=response_us, queue_depth=inbound.qsize(),
                    )
                    if delay_ms:
                        await asyncio.sleep(delay_ms / 1000)
                    block_end = self.recorder.add(
                        "response_block_end", connection=connection, request_type=item["kind"],
                        response_type=response_type, seq=item["seq"], delay_ms=delay_ms,
                        block_start_us=block_start["host_us"], queue_depth=inbound.qsize(),
                    )
                    if response.type == WSMsgType.TEXT and not client.closed:
                        await client.send_str(response.data)
                        self.recorder.add("client_response_sent", connection=connection,
                                          request_type=item["kind"], response_type=response_type,
                                          seq=item["seq"], response_us=response_us,
                                          sent_after_block_us=block_end["host_us"])
                    elif response.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                        break

            client_reader = asyncio.create_task(receive_client())
            upstream_reader = asyncio.create_task(receive_upstream())
            try:
                await dispatch_fifo()
            finally:
                for task in (client_reader, upstream_reader):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(client_reader, upstream_reader, return_exceptions=True)
        except Exception as exc:
            self.recorder.add("relay_error", connection=connection, error=type(exc).__name__,
                              message=str(exc)[:240])
            if not client.closed:
                await client.close(code=1011, message=b"lease_lab_relay_error")
        finally:
            if upstream is not None and not upstream.closed:
                await upstream.close()
            if not client.closed:
                await client.close()
            self.recorder.add("connection_closed", connection=connection)
        return client


def port_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def choose_ports(relay_port: int, simulator_port: int) -> tuple[int, int]:
    if relay_port != simulator_port and port_available(relay_port) and port_available(simulator_port):
        return relay_port, simulator_port
    for candidate in range(8850, 8900):
        if port_available(candidate) and port_available(candidate + 1):
            print(f"Requested ports busy; using loopback ports {candidate}/{candidate + 1}", flush=True)
            return candidate, candidate + 1
    raise RuntimeError("No free adjacent loopback ports found in 8848-8900")


async def get_json(session: ClientSession, url: str) -> dict[str, Any]:
    async with session.get(url) as response:
        response.raise_for_status()
        return await response.json()


async def post_json(session: ClientSession, url: str, payload: dict[str, Any]) -> dict[str, Any]:
    async with session.post(url, json=payload) as response:
        response.raise_for_status()
        return await response.json()


async def wait_until(predicate, description: str, timeout: float = 8.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        value = predicate()
        last = await value if asyncio.iscoroutine(value) else value
        if last:
            return last
        await asyncio.sleep(interval)
    raise AssertionError(f"Timed out waiting for {description}; last={last}")


async def run_existing_suite(simulator_url: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / "existing_vehicle_suite.log"
    command = [sys.executable, str(ROOT / "test/vehicle_sim/check_lab.py"),
               "--url", simulator_url, "--output", str(output / "artifacts")]
    print("Running existing vehicle browser suite for healthy hold, CDP multitouch/steer/release, STOP, timeout and no-replay coverage...", flush=True)
    process = await asyncio.create_subprocess_exec(
        *command, cwd=ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    with log_path.open("w", encoding="utf-8") as log:
        assert process.stdout is not None
        while line := await process.stdout.readline():
            decoded = line.decode("utf-8", errors="replace")
            log.write(decoded)
            log.flush()
            if decoded.startswith(("PASS ", "EXPECTED HAZARD", "SIM ")) or "Traceback" in decoded:
                print("[existing-suite] " + decoded.rstrip(), flush=True)
    result = await process.wait()
    if result:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        raise RuntimeError(f"existing vehicle browser suite failed ({result}); see {log_path}\n{tail}")


async def wait_server_state(api: ClientSession, simulator_url: str, predicate, description: str,
                            timeout: float = 8.0) -> dict[str, Any]:
    async def check():
        state = await get_json(api, simulator_url + "/api/state")
        return state if predicate(state) else None
    return await wait_until(check, description, timeout)


async def open_control_page(browser, relay_url: str):
    context = await browser.new_context(viewport={"width": 1200, "height": 900})
    await context.add_init_script(BROWSER_TRACE)
    page = await context.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda error: print("[browser pageerror] " + str(error)[:240], flush=True))
    page.on("console", lambda message: print("[browser console] " + message.text[:240], flush=True)
            if message.type == "error" else None)
    page.on("requestfailed", lambda request: print("[browser requestfailed] " + request.url[:180], flush=True))
    await page.goto(relay_url + "/dashboard", wait_until="domcontentloaded")
    await page.locator("#open-cockpit").wait_for()
    if await page.locator("#cockpit").is_hidden():
        await page.locator("#open-cockpit").click()
    await page.wait_for_function("document.querySelector('#telemetry')?.dataset.fresh === 'true'")
    await page.wait_for_function("!document.querySelector('#forward').disabled")
    await page.locator("#cockpit-settings").click()
    avoidance = page.locator("#cockpit-avoidance")
    if await avoidance.get_attribute("aria-pressed") != "true":
        await avoidance.click()
    await page.locator("#cockpit-speed").evaluate(
        "(el, value) => {el.value=String(value);el.dispatchEvent(new Event('input',{bubbles:true}));el.blur()}", 30
    )
    await page.locator("#settings-close").click()
    await page.locator("#forward").focus()
    await page.wait_for_function("typeof window.awcarHoldDiagnostics === 'function'")
    return context, page


async def capture_page_trace(page) -> dict[str, Any]:
    return await page.evaluate("window.__leaseLabTrace()")


async def run_delay_scenario(name: str, delay_kind: str, delay_ms: int, api: ClientSession,
                             simulator_url: str, relay: BlockingRelay, browser,
                             output: Path) -> dict[str, Any]:
    await post_json(api, simulator_url + "/api/settings", {"reset": True, "obstacles": []})
    context, page = await open_control_page(browser, f"http://127.0.0.1:{relay.relay_port}")
    event_start = len(relay.recorder.events)
    try:
        await page.keyboard.down("w")
        await wait_server_state(api, simulator_url,
                                lambda s: s["phase"] == "forward" and any(s["pwm"]) and s["driver"],
                                name + " initial healthy motion")
        await page.wait_for_timeout(220)
        before = await get_json(api, simulator_url + "/api/state")
        if before["max_drive_gap_us"] >= 250000:
            raise AssertionError(f"{name}: healthy pre-fault drive gap already exceeded lease: {before}")

        relay.policy.set_once(delay_kind, delay_ms)
        block = await wait_until(
            lambda: _find_block(relay.recorder.events, event_start, delay_kind, delay_ms),
            f"{name} response block start", timeout=5,
        )
        expiry_state = await wait_server_state(
            api, simulator_url,
            lambda s: s["phase"] == "lease_expired" and s["pwm"] == [0, 0] and not s["driver"],
            name + " 250 ms lease expiry and zero PWM", timeout=5,
        )
        block_end = await wait_until(
            lambda: _find_block_end(relay.recorder.events, event_start, block),
            name + " response block end", timeout=5,
        )
        await wait_until(
            lambda: _page_hold_end(page), name + " browser sees lease expiry", timeout=6,
        )
        await page.keyboard.up("w")
        await wait_until(
            lambda: _find_server_event(api, simulator_url, "neutral", after_us=block_end["host_us"]),
            name + " browser neutral reaches simulator", timeout=5,
        )
        await page.wait_for_timeout(250)

        browser_trace = await capture_page_trace(page)
        simulator_trace = await get_json(api, simulator_url + "/api/trace")
        simulator_state = await get_json(api, simulator_url + "/api/state")
        async with api.get(simulator_url + "/api/log.csv") as response:
            response.raise_for_status()
            csv_data = await response.read()
        relay_events = list(relay.recorder.events)[event_start:]
        if browser_trace["dropped"] or simulator_trace["dropped"] or relay.recorder.dropped:
            raise AssertionError("Trace overflow: evidence incomplete")

        arrival_ids = [e["frame_id"] for e in relay_events if e["event"] == "frame_arrival"]
        dispatch_ids = [e["frame_id"] for e in relay_events if e["event"] == "handler_dispatch"]
        if dispatch_ids != sorted(dispatch_ids):
            raise AssertionError(f"{name}: relay dispatched frames out of FIFO order: {dispatch_ids}")

        drive_sends = [e for e in browser_trace["events"]
                       if e["event"] == "ws_send_returned" and e.get("kind") == "drive"]
        browser_gaps = [round(drive_sends[i]["browser_ms"] - drive_sends[i-1]["browser_ms"], 2)
                        for i in range(1, len(drive_sends))]
        drive_enqueues = [e for e in simulator_trace["events"] if e["event"] == "enqueue"]
        expired = [e for e in simulator_trace["events"]
                   if e["event"] == "consume_decide" and e.get("phase") == "lease_expired"]
        neutrals = [e for e in simulator_trace["events"]
                    if e["event"] == "neutral" and e["host_us"] >= block_end["host_us"]]
        arrival_depths = [e.get("queue_depth", 0) for e in relay_events if e["event"] == "frame_arrival"]
        next_dispatch = next((e for e in relay_events if e["event"] == "handler_dispatch"
                              and e["host_us"] > block["host_us"]), None)
        blocked_dispatch_gap_us = (next_dispatch["host_us"] - block["host_us"]
                                   if next_dispatch else None)
        browser_end = browser_trace.get("hold", {}).get("lastEnd") or {}

        if not expired:
            raise AssertionError(f"{name}: simulator trace has no lease_expired decision")
        if not neutrals:
            raise AssertionError(f"{name}: browser expiry did not deliver neutral")
        if expiry_state["pwm"] != [0, 0] or expiry_state["driver"]:
            raise AssertionError(f"{name}: lease expiry did not cut output: {expiry_state}")
        if simulator_state["pwm"] != [0, 0] or simulator_state["driver"]:
            raise AssertionError(f"{name}: output not zero after browser neutral: {simulator_state}")
        if browser_end.get("reason") != "lease_expired":
            raise AssertionError(f"{name}: browser did not cancel the old hold: {browser_end}")
        if len(drive_sends) < 3 or not browser_gaps or max(browser_gaps) >= 250:
            raise AssertionError(f"{name}: browser did not maintain sub-250ms send cadence: {browser_gaps}")
        if not drive_enqueues or simulator_state["max_drive_gap_us"] < 250000:
            raise AssertionError(f"{name}: no receiver-side gap crossing the lease")
        if not arrival_depths or max(arrival_depths) < 2:
            raise AssertionError(f"{name}: relay did not accumulate a FIFO backlog")

        scenario = {
            "name": name,
            "blocked_request_type": delay_kind,
            "blocked_response_type": block.get("response_type"),
            "configured_delay_ms": delay_ms,
            "measured_block_ms": round((block_end["host_us"] - block["host_us"]) / 1000, 2),
            "blocked_dispatch_gap_ms": (round(blocked_dispatch_gap_us / 1000, 2)
                                         if blocked_dispatch_gap_us is not None else None),
            "relay_max_queue_depth": max(arrival_depths, default=0),
            "fifo_frames_arrived": len(arrival_ids),
            "fifo_frames_dispatched": len(dispatch_ids),
            "fifo_order_preserved": dispatch_ids == sorted(dispatch_ids),
            "browser_drive_sends": len(drive_sends),
            "browser_max_drive_send_gap_ms": max(browser_gaps, default=None),
            "simulator_max_drive_receive_gap_us": simulator_state["max_drive_gap_us"],
            "lease_expired_decisions": len(expired),
            "neutral_events_after_block": len(neutrals),
            "browser_hold_end_reason": browser_end.get("reason"),
            "expired_state": expiry_state,
            "final_state": simulator_state,
        }
        stem = output / name
        stem.with_suffix(".csv").write_bytes(csv_data)
        stem.with_suffix(".trace.json").write_text(json.dumps({
            "scenario": scenario,
            "browser": browser_trace,
            "relay": {"clock": "host monotonic microseconds", "events": relay_events},
            "simulator": simulator_trace,
        }, indent=2), encoding="utf-8")
        print(f"PASS {name}: {scenario['measured_block_ms']} ms {delay_kind} block, "
              f"max receive gap {scenario['simulator_max_drive_receive_gap_us']} us, "
              f"relay FIFO max {scenario['relay_max_queue_depth']}", flush=True)
        return scenario
    finally:
        if not page.is_closed():
            with contextlib.suppress(Exception):
                await page.keyboard.up("w")
            await context.close()


def _find_block(events, start: int, kind: str, delay_ms: int):
    values = list(events)[start:]
    return next((e for e in values if e["event"] == "response_block_start"
                 and e.get("request_type") == kind and e.get("delay_ms") == delay_ms), None)


def _find_block_end(events, start: int, block: dict[str, Any]):
    values = list(events)[start:]
    return next((e for e in values if e["event"] == "response_block_end"
                 and e.get("host_us", 0) >= block["host_us"]
                 and e.get("request_type") == block["request_type"]
                 and e.get("seq") == block.get("seq")
                 and e.get("delay_ms") == block["delay_ms"]), None)


async def _page_hold_end(page):
    if page.is_closed():
        return None
    try:
        return await page.evaluate("window.awcarHoldDiagnostics()?.lastEnd?.reason === 'lease_expired'")
    except Exception:
        return None


async def _find_server_event(api: ClientSession, url: str, name: str, after_us: int):
    trace = await get_json(api, url + "/api/trace")
    return next((e for e in trace["events"] if e["event"] == name and e["host_us"] >= after_us), None)


async def main_async(args) -> int:
    relay_port, simulator_port = choose_ports(args.relay_port, args.simulator_port)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    output = (args.output / run_id).resolve()
    output.mkdir(parents=True, exist_ok=False)
    simulator_url = f"http://127.0.0.1:{simulator_port}"
    relay_url = f"http://127.0.0.1:{relay_port}"
    server_log = (output / "vehicle_sim_server.log").open("w", encoding="utf-8")
    server = subprocess.Popen(
        [sys.executable, str(ROOT / "test/vehicle_sim/server.py"), "--port", str(simulator_port)],
        cwd=ROOT, stdout=server_log, stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    relay = BlockingRelay(simulator_port, relay_port)
    result: dict[str, Any] = {
        "model": "single synchronous dispatcher; FIFO receive queue; delay after simulator reply and before browser send",
        "actual_esp_idf_httpd": False,
        "loopback_only": True,
        "ports": {"relay": relay_port, "vehicle_simulator": simulator_port},
        "command": [sys.executable, "test/lease_lab/run_browser.py", *sys.argv[1:]],
        "delay_ms": args.delay_ms,
        "existing_suite": {"run": not args.skip_existing_suite},
        "scenarios": [],
        "limits": [
            "Vehicle simulator uses native C++ Control/FrontAvoidance but host ticker and synthetic SPI/ACK.",
            "Relay models single-task head-of-line blocking; it does not run ESP-IDF httpd_ws_send_frame or Wi-Fi/TCP firmware.",
            "Browser performance.now, relay host monotonic, and simulator sim_us are distinct clocks; only relay/server host_us share host monotonic origin.",
        ],
    }
    try:
        timeout = ClientTimeout(total=3)
        async with ClientSession(timeout=timeout) as api:
            await wait_until(
                lambda: _simulator_ready(api, simulator_url, server),
                "vehicle simulator startup", timeout=30, interval=0.1,
            )
            marker = await get_json(api, simulator_url + "/api/state")
            if marker.get("simulator") is not True:
                raise RuntimeError("Refusing browser control tests without simulator=true")

            if not args.skip_existing_suite:
                await run_existing_suite(simulator_url, output / "existing_suite")
                result["existing_suite"].update({"returncode": 0,
                    "summary": str(output / "existing_suite" / "artifacts" / "summary.json")})

            await relay.start()
            print(f"Vehicle simulator: {simulator_url}; blocking relay: {relay_url}", flush=True)
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                try:
                    result["scenarios"].append(await run_delay_scenario(
                        "drive_result_stall", "drive", args.delay_ms, api, simulator_url,
                        relay, browser, output,
                    ))
                    result["scenarios"].append(await run_delay_scenario(
                        "status_response_stall", "status", args.delay_ms, api, simulator_url,
                        relay, browser, output,
                    ))
                finally:
                    await browser.close()
            if relay.recorder.dropped:
                raise AssertionError(f"Relay trace overflow: {relay.recorder.dropped}")
            result["result"] = "PASS"
    except Exception as exc:
        result["result"] = "FAIL"
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        await relay.close()
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
        server_log.close()
        result.setdefault("result", "INCOMPLETE")
        relay_trace_path = output / "relay.trace.json"
        relay_trace_path.write_text(json.dumps(relay.recorder.snapshot(), indent=2), encoding="utf-8")
        result["relay_trace_file"] = str(relay_trace_path)
        (output / "summary.partial.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    (output / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (output / "summary.partial.json").unlink(missing_ok=True)
    print(f"PASS lease transport lab; artifacts: {output}", flush=True)
    return 0


async def _simulator_ready(api: ClientSession, url: str, process: subprocess.Popen) -> bool:
    if process.poll() is not None:
        raise RuntimeError(f"vehicle simulator exited with code {process.returncode}")
    try:
        state = await get_json(api, url + "/api/state")
        return state.get("simulator") is True
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relay-port", type=int, default=8848)
    parser.add_argument("--simulator-port", type=int, default=8849)
    parser.add_argument("--delay-ms", type=int, default=350,
                        help="one-shot per-type response block; must exceed the 250 ms avoidance lease")
    parser.add_argument("--skip-existing-suite", action="store_true",
                        help="skip existing healthy/multitouch/STOP/timeout regression coverage")
    parser.add_argument("--output", type=Path, default=ROOT / "build/lease_lab/browser_transport")
    args = parser.parse_args()
    if not 251 <= args.delay_ms <= 900:
        parser.error("--delay-ms must be 251..900 ms")
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("Interrupted; owned loopback server was stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
