"""Test-only rolling grants: piggyback permission on STATUS and accepted drive reply.
No per-drive ask/proof exchange, no client-clock authority. Reuse priority zero
and native expiry/consume guard. Each grant's deadline is fixed at issuance.
"""
import asyncio
import json
from collections import OrderedDict
import secrets
from aiohttp import WSMsgType, web
from priority_fixture import PriorityLab, priority_dashboard
from freshness_fixture import Lab, simulator, context, snapshot, settings, trace_download

MAX_SAFE=2**53-1

class RollingLab(PriorityLab):
    def __init__(self,ttl_us=200000,stream_ms=0,coherent=False):
        self.grants=OrderedDict()
        self.grant_id=0
        self.latest_grant=0
        self.stream_ms=stream_ms
        self.coherent=coherent
        super().__init__(ttl_us)

    def invalidate(self):
        self.grants.clear()
        self.latest_grant=0
        super().invalidate()

    def event(self,kind,a=0,b=0,duration=0,generation=0):
        if kind==4 or (kind==3 and a==8):
            self.grant_id=0
        return super().event(kind,a,b,duration,generation)

    def boundary_pending(self):
        """Valid renewal received strictly before the previous cutoff.

        The control snapshot may run on the exact cutoff tick. In that
        case a fresh, already queued proof may renew, but a late receipt
        or an expired proof may not. No client clock is involved.
        """
        p=self.pending_proof
        d=self.deadline_us
        s=self.state()
        at=self.clock()
        return bool(self.coherent and p and d is not None and
                    self.epoch_generation==s["generation"]==p["generation"] and
                    s["front_avoidance"] not in ("lease_expired","ack_lost") and
                    p["rx_us"]<d<=at<min(p["expires_us"],p["output_deadline_us"]) and
                    p["output_deadline_us"]>d)

    def guard(self,consume=False):
        if self.boundary_pending():
            if not consume:
                # Don't discard the pre-cutoff receipt, and don't commit
                # permission before the native consume boundary.
                return
            old=self.deadline_us
            self.deadline_us=self.pending_proof["output_deadline_us"]
            self.trace("rolling_boundary_renew",old_deadline_us=old,
                       new_deadline_us=self.deadline_us,
                       rx_us=self.pending_proof["rx_us"],
                       seq=self.pending_proof["seq"],at_us=self.clock())
        super().guard(consume)
        g=self.state()["generation"]
        now=self.clock()
        for token,entry in list(self.grants.items()):
            if entry["generation"]!=g or now>=entry["expires_us"]:
                del self.grants[token]

    def issue(self,s):
        if (self.owner is None or self.owner.closed or s["mode"]!="manual" or
                s["maintenance"] or not s["fpga_connected"] or self.grant_id>=MAX_SAFE):
            return None
        self.grant_id+=1
        at=self.clock()
        token=secrets.token_hex(16)
        entry=dict(generation=s["generation"],session=self.session,grant_id=self.grant_id,
                   issue_us=at,expires_us=at+self.ttl_us)
        self.grants[token]=entry
        while len(self.grants)>32:
            self.grants.popitem(last=False)
        self.trace("rolling_issue",**entry)
        return dict(token=token,id=self.grant_id,generation=s["generation"])

    def command(self,obj):
        self.guard()
        kind=obj.get("t")
        if kind=="status":
            reply=super().command(obj)
            grant=self.issue(reply) if not self.stream_ms else None
            if grant:
                reply["rolling_grant"]=grant
            return reply
        if kind!="drive" or obj.get("speed")==0:
            return super().command(obj)
        if self.boundary_pending():
            # Don't overwrite the renewal that proved continuity before
            # the old cutoff with a later receipt before control consumes.
            return self.reject("pending_on_boundary",obj)
        s=self.state()
        seq,hold=obj.get("hold_seq"),obj.get("hold_id")
        if (type(obj.get("generation")) is not int or obj["generation"]!=s["generation"] or
                s["mode"]!="manual" or s["maintenance"] or not s["fpga_connected"]):
            return self.reject("generation_mode_link",obj)
        if (type(seq) is not int or not 0<seq<=MAX_SAFE or type(hold) is not int or not 0<hold<=MAX_SAFE or
                obj.get("action") not in simulator.ACTION or obj["action"]=="neutral" or
                type(obj.get("speed")) is not int or not 0<obj["speed"]<=100 or type(obj.get("avoid")) is not bool or
                obj.get("fresh")!="grant"):
            return self.reject("invalid_grant_drive",obj)
        token=obj.get("grant")
        p=self.grants.get(token) if isinstance(token,str) else None
        at=self.clock()
        if (p is None or p["session"]!=self.session or p["generation"]!=s["generation"] or
                at>=p["expires_us"] or seq<=self.last_proof or p["grant_id"]<self.latest_grant):
            return self.reject("expired_duplicate_reordered_grant",obj)
        self.last_proof=seq
        self.latest_grant=p["grant_id"]
        # Latest pending only. Do not let old tokens extend a new deadline.
        if self.pending_proof is not None:
            self.trace("fresh_supersede_pending",seq=self.pending_proof["seq"])
            self.trace_pending.clear()
            self.reflex.dll.avoid_clear_hold_batch(self.fixture)
        result=Lab.command(self,obj)
        if result.get("ok") and result.get("reason")=="received":
            self.pending_proof=dict(p,seq=seq,hold_id=hold,rx_us=self.received_us,
                                    output_deadline_us=p["issue_us"]+(250000 if obj["avoid"] else 500000))
            self.trace("fresh_accept",**self.pending_proof,at_us=at)
            # This grant is permission for future live input, not renewal of
            # the current accepted drive's output deadline. If the reply
            # itself is delayed, the server clock still expires it.
            grant=self.issue(s) if not self.stream_ms else None
            if grant:
                result["rolling_grant"]=grant
        return result


def rolling_dashboard(status_ms=100,drive_ms=50):
    html=priority_dashboard()
    def change(old,new):
        nonlocal html
        assert html.count(old)==1,old
        html=html.replace(old,new,1)
    change("let priorityZeroId = 0;","""let priorityZeroId = 0;
      let rollingGrant = null;
      window.__rollingGrant = () => rollingGrant;
      function rememberGrant(data) {
        const g = data.rolling_grant;
        if (!g || !received || g.generation !== status?.generation ||
            !Number.isSafeInteger(g.id) || g.id <= 0 || typeof g.token !== 'string') return;
        if (!rollingGrant || rollingGrant.generation !== g.generation || g.id > rollingGrant.id)
          rollingGrant = g;
      }""")
    change("const command = { t: 'drive', action: held.action, speed: manualDutyPercent(), hold_seq: ++holdSequence,",
           """if (!rollingGrant || rollingGrant.generation !== held.generation) {
          if (now - held.startedAt >= (avoidanceEnabled ? 250 : 500)) {
            clearHeld(true, 'no_grant'); epochInvalidate(); return;
          }
          heldTimer = setTimeout(sendHeld, 20); return;
        }
        const command = { t: 'drive', action: held.action, speed: manualDutyPercent(), hold_seq: ++holdSequence,""")
    change("command.hold_id = held.id; command.fresh = 'ask';",
           "command.hold_id = held.id; command.fresh = 'grant'; command.grant = rollingGrant.token;")
    change("id: held?.id ?? ++freshHoldId, generation:",
           "id: held?.id ?? ++freshHoldId, startedAt: held?.startedAt ?? performance.now(), generation:")
    change("clearHeld(false, 'reconnect'); suspendKeys();",
           "clearHeld(false, 'reconnect'); rollingGrant = null; suspendKeys();")
    change("else if (data.t === 'status') onStatus(data);",
           "else if (data.t === 'status') { onStatus(data); rememberGrant(data); }")
    change("else if (data.t === 'result') {",
           "else if (data.t === 'result') {\n            rememberGrant(data);")
    # No challenge response path in this protocol. Drop unsolicited challenge
    # rather than allowing a second permission protocol to coexist.
    begin=html.index("if (data.t === 'fresh_challenge') {")
    end=html.index("else if (data.t === 'status')",begin)
    html=html[:begin]+"if (data.t === 'fresh_challenge') { return; }\n        else if (data.t === 'rolling_grant') rememberGrant(data);\n        "+html[end:]
    change("}, 100);\n      window.addEventListener('hashchange', syncProbe);",
           f"}}, {status_ms});\n      window.addEventListener('hashchange', syncProbe);")
    if drive_ms!=50:
        change("heldTimer = setTimeout(sendHeld, 50);",f"heldTimer = setTimeout(sendHeld, {drive_ms});")
        change("heldTimer = setTimeout(sendHeld, held.sent ? 50 : 8);",
               f"heldTimer = setTimeout(sendHeld, held.sent ? {drive_ms} : 8);")
    return html


async def streaming_ws(request):
    """Experimental small grant push and no positive success reply.

    This intentionally models a scheduler able to emit grants without
    waiting for another request. It is NOT ESP HTTPD or proof of its
    independent scheduling. Owner semantics follow simulator.websocket.
    """
    lab=request.app["native"]
    if request.remote!="127.0.0.1" or request.headers.get("Origin")!=f"http://{request.host}":
        raise web.HTTPForbidden()
    ws=web.WebSocketResponse(max_msg_size=512)
    await ws.prepare(request)
    old=lab.owner
    lab.owner=ws
    lab.event(3,8)
    if old is not None and not old.closed:
        await old.close(code=1001,message=b"controller_replaced")
    lock=asyncio.Lock()
    await ws.send_json(lab.state())
    async def stream():
        while lab.owner is ws and not ws.closed:
            async with lock:
                if lab.owner is not ws or ws.closed:
                    break
                lab.guard()
                grant=lab.issue(lab.state())
                if grant:
                    await ws.send_json(dict(t="rolling_grant",rolling_grant=grant))
            await asyncio.sleep(lab.stream_ms/1000)
    grants=asyncio.create_task(stream())
    try:
        async for msg in ws:
            if lab.owner is not ws:
                break
            if msg.type!=WSMsgType.TEXT:
                continue
            try:
                obj=json.loads(msg.data)
                result=lab.command(obj) if isinstance(obj,dict) else dict(t="result",ok=False,reason="invalid_json")
            except (ValueError,TypeError):
                result=dict(t="result",ok=False,reason="invalid_json")
            # No per-drive success response; errors and zero replies stay.
            if isinstance(obj,dict) and obj.get("t")=="drive" and obj.get("speed",0)>0 and result.get("ok"):
                continue
            async with lock:
                if lab.owner is ws and not ws.closed:
                    await ws.send_json(result)
    finally:
        grants.cancel()
        await asyncio.gather(grants,return_exceptions=True)
        if lab.owner is ws:
            lab.owner=None
            lab.event(4)
    return ws


def make_rolling_app(lab,status_ms=100,drive_ms=50):
    app=web.Application(client_max_size=8192)
    app["native"]=lab
    app.cleanup_ctx.append(context)
    html=rolling_dashboard(status_ms,drive_ms)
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
        return web.json_response(result,status=200 if result.get("ok") else 403,
                                 headers={"Cache-Control":"no-store"})
    app.add_routes([web.get("/dashboard",dashboard),web.get("/ws",streaming_ws if lab.stream_ms else simulator.websocket),
                    web.post("/priority-zero",zero),web.get("/api/state",snapshot),
                    web.post("/api/settings",settings),web.get("/api/trace",trace_download)])
    return app
