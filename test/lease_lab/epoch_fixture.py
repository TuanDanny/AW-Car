"""Test-only epoch guard around the existing vehicle Lab. No product edits."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "test/vehicle_sim"))
from server import Lab, simulator, context, snapshot, settings, trace_download, download
from aiohttp import web

class EpochLab(Lab):
    def __init__(self):
        self.deadline_us = None
        self.epoch_generation = None
        self.last_epoch_rx = None
        super().__init__()

    def event(self, kind, a=0, b=0, duration=0, generation=0):
        if kind in (2, 3, 4, 8):
            self.deadline_us = self.epoch_generation = self.last_epoch_rx = None
        if kind == 5 and hasattr(self, "fixture"):
            # Lab.ticker invokes this synchronously BEFORE taking its pending
            # input and native HoldBatch snapshot. No await between this guard
            # and avoid_step_quality. This is a host scheduling model.
            self.guard()
        return super().event(kind, a, b, duration, generation)

    def guard(self):
        now = max(1000, self.now()*1000)
        generation = self.state()["generation"]
        if self.deadline_us is not None and generation != self.epoch_generation:
            self.trace("epoch_consume_reject", generation=generation,
                       pending=[p["seq"] for p in self.trace_pending])
            self.trace_pending.clear()
            self.last_input = -1
            self.intent = None
            self.reflex.dll.avoid_cancel(self.fixture)
            self.deadline_us = self.epoch_generation = self.last_epoch_rx = None
        if self.deadline_us is not None and now >= self.deadline_us:
            old, deadline, rx = generation, self.deadline_us, self.last_epoch_rx
            pending = [p["seq"] for p in self.trace_pending]
            # Native Control::stop(ManualTimeout) zeros output and rotates
            # generation; Lab.event also clears pending + reflex latch.
            self.event(3, 4)
            self.trace("epoch_timeout", old_generation=old,
                       generation=self.state()["generation"], deadline_us=deadline,
                       last_rx_us=rx, at_us=now, pending=pending)
        # Generation changed outside the regular event path (e.g. a native
        # transition between enqueue and consume). Never apply stale input.
        generation = self.state()["generation"]
        if any(p["generation"] != generation for p in self.trace_pending):
            self.trace("epoch_consume_reject", generation=generation,
                       pending=[p["seq"] for p in self.trace_pending])
            self.trace_pending.clear()
            self.last_input = -1
            self.intent = None
            self.reflex.dll.avoid_clear_hold_batch(self.fixture)

    def command(self, obj):
        self.guard()  # Do not accept a late frame before the next control tick.
        kind = obj.get("t")
        current = self.state()["generation"]
        positive_drive = kind == "drive" and obj.get("speed") != 0
        if positive_drive and (
            type(obj.get("generation")) is not int or obj["generation"] != current
        ):
            self.trace("epoch_reject", kind=kind, seq=obj.get("hold_seq"),
                       request_generation=obj.get("generation"), generation=current)
            return {"t":"result", "ok":False, "reason":"stale_generation",
                    "request_generation":obj.get("generation"), "generation":current}
        if kind == "neutral" and self.state()["mode"] != "manual":
            return {"t":"result","ok":False,"reason":"wrong_mode"}
        if kind == "drive" and type(obj.get("speed")) is int and obj["speed"] == 0:
            # Current owner zero takes priority; do not gate on epoch.
            return self.command({"t":"neutral", "generation":obj.get("generation")})
        result = super().command(obj)
        if result.get("ok") and kind == "drive" and result.get("reason") == "received":
            if obj["speed"] > 0:
                self.last_epoch_rx = self.received_us
                self.epoch_generation = current
                self.deadline_us = self.received_us + (250000 if obj.get("avoid") else 500000)
                self.trace("epoch_renew", generation=current, seq=obj.get("hold_seq"),
                           rx_us=self.received_us, deadline_us=self.deadline_us)
            else:
                self.deadline_us = self.epoch_generation = self.last_epoch_rx = None
        elif result.get("ok") and kind == "neutral":
            self.deadline_us = self.epoch_generation = self.last_epoch_rx = None
            s = self.state()
            self.trace("epoch_zero", generation=s["generation"],
                       request_generation=obj.get("generation"),
                       pwm=[s["left"],s["right"]], driver=s["driver"])
        return result


def dashboard_text():
    """Apply checked substitutions in memory to the real dashboard."""
    html = (ROOT / "esp/motion/web/index.html").read_text(encoding="utf-8")
    def change(old, new):
        nonlocal html
        assert html.count(old) == 1, old
        html = html.replace(old, new, 1)
    change("const hadHeld = held !== null;", "const hadHeld = held !== null; const oldEpoch = held?.generation;")
    change("if (neutral && hadHeld && status?.mode === 'manual') send({ t: 'neutral' });",
           "if (neutral && hadHeld && status?.mode === 'manual') send({ t: 'neutral', generation: oldEpoch });")
    change("if (!canDrive()) { clearHeld(true, 'not_ready'); return; }",
           "if (!canDrive() || held.generation !== status?.generation) { clearHeld(true, 'not_ready'); return; }")
    change("command.generation = status.generation;", "command.generation = held.generation;")
    change("held = { action: drivingAction, blockedAt:",
           "held = { action: drivingAction, generation: held?.generation ?? status.generation, blockedAt:")
    change("if (!canDrive()) return;\n        $('cockpit-notice').hidden = true;",
           "if (!canDrive() || inheritedKeys.size || epochBlockedPointers.size || !Number.isInteger(status?.generation)) return;\n        $('cockpit-notice').hidden = true;")
    change("const activeInputs = new Map();",
           """const activeInputs = new Map();
      const epochPointers = new Set(), epochBlockedPointers = new Set();
      window.addEventListener('pointerdown', e => {
        if (e.target.closest('[data-action]')) epochPointers.add(e.pointerId);
      }, true);
      for (const type of ['pointerup','pointercancel']) window.addEventListener(type, e => {
        epochPointers.delete(e.pointerId); epochBlockedPointers.delete(e.pointerId);
      }, true);
      function epochInvalidate() {
        epochPointers.forEach(p => epochBlockedPointers.add(p));
        clearHeld(false, 'mode_or_generation'); suspendKeys();
      }""")
    change("if (received && (data.maintenance || data.mode !== status.mode || data.generation !== status.generation)) clearHeld(false, 'mode_or_generation');",
           """if (!Number.isInteger(data.generation) || data.generation <= 0 || data.generation > 0xffffffff) return;
        if (received) {
          const delta = (data.generation - status.generation) >>> 0;
          if (delta >= 0x80000000) return; // regressive STATUS within one socket
          if (data.maintenance || data.mode !== status.mode || delta) epochInvalidate();
        }""")
    change("if (received && status?.mode === 'manual') send({ t: 'neutral' });",
           "if (received && status?.mode === 'manual') send({ t: 'neutral', generation: status.generation });")
    change("else if (data.t === 'result') {\n            if (data.ok === false) {",
           """else if (data.t === 'result') {
            if (data.reason === 'stale_generation') {
              // A late rejection of an old frame must not cancel a fresh hold.
              // STATUS is authoritative; never restamp/retry the rejected drive.
              return;
            }
            if (data.ok === false) {""")
    # Test-only explicit injection hooks. Never used to synthesize a fresh press.
    change("function stale() {", """window.__epochTest = { send, status: () => status, injectStatus: onStatus };
      function stale() {""")
    return html


def make_app(lab):
    app = web.Application(client_max_size=8192)
    app["native"] = lab
    app.cleanup_ctx.append(context)
    html = dashboard_text()
    async def dashboard(request):
        assert request.remote == "127.0.0.1"
        return web.Response(text=html, content_type="text/html")
    app.add_routes([web.get("/dashboard",dashboard),web.get("/ws",simulator.websocket),
                    web.get("/api/state",snapshot),web.post("/api/settings",settings),
                    web.get("/api/trace",trace_download),web.get("/api/log.csv",download)])
    return app
