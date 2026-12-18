"""Test-only second, zero-only HTTP lane sharing the native vehicle Lab.
Not network independence: both paths use the same host/event loop here.
"""
from collections import OrderedDict
import secrets

from aiohttp import web
from freshness_fixture import FreshLab, fresh_dashboard, simulator, context, snapshot, settings, trace_download


class PriorityLab(FreshLab):
    def __init__(self, ttl_us=150000):
        self.zero_cap = None
        self.zero_seen = OrderedDict()
        super().__init__(ttl_us)

    def event(self, kind, a=0, b=0, duration=0, generation=0):
        if kind == 4 or (kind == 3 and a == 8):
            self.zero_cap = secrets.token_hex(16) if kind == 3 else None
            self.zero_seen.clear()
        return super().event(kind, a, b, duration, generation)

    def state(self):
        s = super().state()
        if self.zero_cap and self.owner is not None:
            s["priority_cap"] = self.zero_cap
        return s

    def zero(self, obj, lane):
        """Single event-loop transaction; no await between owner check and zero.
        Keep distinct stop/neutral ids; do not suppress a unique late zero.
        """
        kind, zid = obj.get("t"), obj.get("zero_id")
        if kind not in ("neutral", "stop"):
            return dict(t="result",ok=False,reason="zero_only")
        valid_id = type(zid) is int and 0 < zid <= 9007199254740991
        key = (kind,zid) if valid_id else None
        if key is not None and key in self.zero_seen:
            self.trace("priority_duplicate", lane=lane,kind=kind,zero_id=zid,
                       generation=self.state()["generation"])
            return dict(t="result",ok=True,reason="received",duplicate=True)
        old = self.state()["generation"]
        reply = super().command(obj)
        if reply.get("ok"):
            if key is not None:
                self.zero_seen[key] = True
                # Eviction can cause another conservative stop, never allow
                # nonzero or treat a new STOP as an old neutral.
                while len(self.zero_seen)>128:
                    self.zero_seen.popitem(last=False)
            s = self.state()
            self.trace("priority_zero",lane=lane,kind=kind,zero_id=zid,
                       old_generation=old,generation=s["generation"],
                       pwm=[s["left"],s["right"]],driver=s["driver"])
        return reply

    def command(self,obj):
        if obj.get("t") in ("stop","neutral"):
            return self.zero(obj,"fifo")
        return super().command(obj)

    def priority(self,obj):
        # Owner binding, not a second controller. A delayed HTTP request may
        # execute only if the exact current owner capability still matches.
        cap=obj.get("cap")
        if (self.owner is None or self.owner.closed or not self.zero_cap or
                not isinstance(cap,str) or not secrets.compare_digest(cap,self.zero_cap)):
            self.trace("priority_reject",reason="stale_or_missing_owner",kind=obj.get("t"))
            return dict(t="result",ok=False,reason="stale_or_missing_owner")
        if (obj.get("t") not in ("neutral","stop") or type(obj.get("zero_id")) is not int
                or not 0<obj["zero_id"]<=9007199254740991):
            self.trace("priority_reject",reason="invalid_zero",kind=obj.get("t"))
            return dict(t="result",ok=False,reason="invalid_zero")
        return self.zero(obj,"priority")


def priority_dashboard():
    html=fresh_dashboard()
    old="function send(message) {\n        if (!open()) return false;"
    assert html.count(old)==1
    html=html.replace(old,"""let priorityZeroId = 0;
      function send(message) {
        // Copy the same logical zero to both transports. No retry or replay
        // of old positive commands, and never wait for HTTP before WS.send.
        if (message.t === 'neutral' || message.t === 'stop') {
          if (priorityZeroId < Number.MAX_SAFE_INTEGER) {
            const zero_id = ++priorityZeroId;
            message = {...message, zero_id};
            if (received && typeof status?.priority_cap === 'string') {
              const body = JSON.stringify({t:message.t, zero_id, cap:status.priority_cap});
              fetch('/priority-zero', {method:'POST',headers:{'Content-Type':'application/json'},
                body,keepalive:true,cache:'no-store'}).catch(()=>{});
            }
          }
          // Exhaustion leaves ordinary WS zero available without dedup.
        }
        if (!open()) return false;""")
    return html


def make_priority_app(lab):
    app=web.Application(client_max_size=8192)
    app["native"]=lab
    app.cleanup_ctx.append(context)
    html=priority_dashboard()
    async def dashboard(request):
        assert request.remote=="127.0.0.1"
        return web.Response(text=html,content_type="text/html",headers={"Cache-Control":"no-store"})
    async def zero(request):
        if request.remote!="127.0.0.1" or request.headers.get("Origin")!=f"http://{request.host}":
            raise web.HTTPForbidden()
        try:
            obj=await request.json()
        except (ValueError,TypeError):
            raise web.HTTPBadRequest()
        if not isinstance(obj,dict):
            raise web.HTTPBadRequest()
        result=lab.priority(obj)
        # Receipt only; not a physical/matching SPI ACK.
        return web.json_response(result,status=200 if result.get("ok") else 403,
                                 headers={"Cache-Control":"no-store"})
    app.add_routes([web.get("/dashboard",dashboard),web.get("/ws",simulator.websocket),
                    web.post("/priority-zero",zero),web.get("/api/state",snapshot),
                    web.post("/api/settings",settings),web.get("/api/trace",trace_download)])
    return app
