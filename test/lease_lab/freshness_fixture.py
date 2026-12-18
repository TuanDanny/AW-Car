"""Test-only, server-clock challenge prototype. No product source changes."""
from pathlib import Path
import secrets
import sys
from collections import OrderedDict

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"test/vehicle_sim"))
from epoch_fixture import EpochLab,dashboard_text,Lab,simulator,context,snapshot,settings,trace_download
from aiohttp import web

class FreshLab(EpochLab):
    def __init__(self,ttl_us=150000):
        self.ttl_us=ttl_us
        self.challenges=OrderedDict()
        self.high_seq=0
        self.last_proof=0
        self.pending_proof=None
        self.session=0
        super().__init__()

    def invalidate(self):
        self.challenges.clear()
        self.pending_proof=None
        self.high_seq=self.last_proof=0

    def event(self,kind,a=0,b=0,duration=0,generation=0):
        if kind in (2,3,4,8):
            self.invalidate()
            if kind==3 and a==8:
                self.session+=1
        if kind==5 and hasattr(self,"fixture"):
            self.guard(consume=True)
            # Avoid double guard via EpochLab.event.
            return Lab.event(self,kind,a,b,duration,generation)
        return super().event(kind,a,b,duration,generation)

    def clock(self):
        return max(1000,self.now()*1000)

    def guard(self,consume=False):
        current=self.state()
        generation=current["generation"]
        at=self.clock()
        if self.deadline_us is not None and current["front_avoidance"] in ("lease_expired","ack_lost"):
            self.trace("fresh_native_latch",phase=current["front_avoidance"],generation=generation)
            self.event(3,4)
        if self.deadline_us is not None and at>=self.deadline_us:
            old,deadline=self.epoch_generation,self.deadline_us
            self.event(3,4)
            self.trace("fresh_timeout",old_generation=old,generation=self.state()["generation"],
                       deadline_us=deadline,at_us=at)
        generation=self.state()["generation"]
        if self.pending_proof is not None:
            p=self.pending_proof
            if p["generation"]!=generation or at>=p["expires_us"] or at>=p["output_deadline_us"]:
                self.trace("fresh_consume_reject",seq=p["seq"],at_us=at,reason="epoch_or_expiry")
                self.pending_proof=None
                self.trace_pending.clear()
                self.last_input=-1
                self.reflex.dll.avoid_clear_hold_batch(self.fixture)
            elif consume:
                self.pending_proof=None
                self.epoch_generation=generation
                self.deadline_us=p["output_deadline_us"]
                self.last_epoch_rx=p["rx_us"]
                self.trace("fresh_consume",**p,at_us=at)
        # Native transitions that bypass wrapper: drop any stale mailbox input.
        if any(p["generation"]!=generation for p in self.trace_pending):
            self.trace("fresh_consume_reject",reason="generation",at_us=at)
            self.trace_pending.clear()
            self.last_input=-1
            self.reflex.dll.avoid_clear_hold_batch(self.fixture)
        if self.epoch_generation is not None and self.epoch_generation!=generation:
            self.deadline_us=self.epoch_generation=self.last_epoch_rx=None
            self.invalidate()
        for token,p in list(self.challenges.items()):
            if p["generation"]!=generation or at>=p["expires_us"]:
                del self.challenges[token]

    def reject(self,reason,obj):
        self.trace("fresh_reject",reason=reason,seq=obj.get("hold_seq"),fresh=obj.get("fresh"),
                   request_generation=obj.get("generation"),generation=self.state()["generation"])
        return dict(t="result",ok=False,reason="fresh_reject",detail=reason)

    def command(self,obj):
        self.guard()
        kind=obj.get("t")
        s=self.state()
        if kind=="neutral" or (kind=="drive" and type(obj.get("speed")) is int and obj["speed"]==0):
            if s["mode"]!="manual":
                return self.reject("manual_only_zero",obj)
            # No proof, epoch or waiting needed for zero. Rotate even if idle:
            # a release may arrive ahead of an unseen ask/proof.
            self.event(3,1)
            z=self.state()
            self.trace("fresh_zero",generation=z["generation"],old_generation=s["generation"],
                       pwm=[z["left"],z["right"]],driver=z["driver"])
            return dict(t="result",ok=True,reason="received")
        if kind!="drive":
            return Lab.command(self,obj)
        if (type(obj.get("generation")) is not int or obj["generation"]!=s["generation"] or
                s["mode"]!="manual" or s["maintenance"] or not s["fpga_connected"]):
            return self.reject("generation_mode_link",obj)
        seq=obj.get("hold_seq")
        hold=obj.get("hold_id")
        if (type(seq) is not int or not 0<seq<=9007199254740991 or
                type(hold) is not int or not 0<hold<=9007199254740991 or
                obj.get("action") not in simulator.ACTION or obj["action"]=="neutral" or
                type(obj.get("speed")) is not int or not 0<obj["speed"]<=100 or
                type(obj.get("avoid")) is not bool):
            return self.reject("invalid",obj)
        command={k:obj[k] for k in ("generation","hold_seq","hold_id","action","speed","avoid")}
        at=self.clock()
        if obj.get("fresh")=="ask":
            if seq<=self.high_seq:
                return self.reject("duplicate_or_reordered_ask",obj)
            self.high_seq=seq
            token=secrets.token_hex(16)
            p=dict(generation=s["generation"],seq=seq,hold_id=hold,session=self.session,
                   issue_us=at,expires_us=at+self.ttl_us,
                   output_deadline_us=at+(250000 if obj["avoid"] else 500000),command=command)
            self.challenges[token]=p
            while len(self.challenges)>8:
                self.challenges.popitem(last=False)
            self.trace("fresh_issue",**p)
            return dict(t="fresh_challenge",nonce=token,**command)
        if obj.get("fresh")!="proof":
            return self.reject("proof_required",obj)
        token=obj.get("nonce")
        p=self.challenges.pop(token,None) if isinstance(token,str) else None
        if (p is None or p["command"]!=command or p["session"]!=self.session or
                seq<=self.last_proof or at>=p["expires_us"]):
            return self.reject("expired_duplicate_reordered_or_mismatch",obj)
        self.last_proof=seq
        # A single latest positive input is sufficient. Discard older unconsumed
        # proof rather than letting an expired entry contaminate a new batch.
        if self.pending_proof is not None:
            self.trace("fresh_supersede_pending",seq=self.pending_proof["seq"])
            self.trace_pending.clear()
            self.reflex.dll.avoid_clear_hold_batch(self.fixture)
        result=Lab.command(self,obj)
        if result.get("ok") and result.get("reason")=="received":
            self.pending_proof=dict(p,rx_us=self.received_us)
            self.trace("fresh_accept",**self.pending_proof,at_us=at)
        return result

def fresh_dashboard():
    html=dashboard_text()
    def change(old,new):
        nonlocal html
        assert html.count(old)==1,old
        html=html.replace(old,new,1)
    change("let holdSequence = 0, lastHoldEnd = null;",
           "let holdSequence = 0, lastHoldEnd = null, freshHoldId = 0, freshLastProof = 0;")
    change("held = { action: drivingAction, generation: held?.generation ?? status.generation, blockedAt:",
           "held = { action: drivingAction, id: held?.id ?? ++freshHoldId, generation: held?.generation ?? status.generation, blockedAt:")
    # Existing sendHeld runs every 50 ms and has send-gap/backpressure checks.
    # Its return timestamp measures asks, not motor permission.
    change("command.generation = held.generation;",
           "command.generation = held.generation; command.hold_id = held.id; command.fresh = 'ask';")
    # No modular reuse of browser counters. At the safe-integer boundary,
    # stop locally and require a new document/socket, not a wrapped sequence.
    change("const command = { t: 'drive', action: held.action, speed: manualDutyPercent(), hold_seq: ++holdSequence,",
           """if (holdSequence >= Number.MAX_SAFE_INTEGER) {
          clearHeld(true, 'counter_exhausted'); epochInvalidate(); return;
        }
        const command = { t: 'drive', action: held.action, speed: manualDutyPercent(), hold_seq: ++holdSequence,""")
    change("if (!canDrive() || inheritedKeys.size || epochBlockedPointers.size || !Number.isInteger(status?.generation)) return;",
           "if (!canDrive() || inheritedKeys.size || epochBlockedPointers.size || !Number.isInteger(status?.generation) || freshHoldId >= Number.MAX_SAFE_INTEGER || holdSequence >= Number.MAX_SAFE_INTEGER) return;")
    change("if (data.t === 'status') onStatus(data);",
           """if (data.t === 'fresh_challenge') {
          // A queued challenge callback may run before sendHeld's timer when
          // the browser unfreezes. Apply the same gap check here too.
          if (held && held.lastSentAt !== null &&
              performance.now() - held.lastSentAt >= (avoidanceEnabled ? 250 : 500)) {
            clearHeld(true, 'send_gap'); epochInvalidate(); return;
          }
          if (held && canDrive() && held.generation === status?.generation &&
              held.generation === data.generation && held.id === data.hold_id &&
              held.action === data.action && manualDutyPercent() === data.speed &&
              avoidanceEnabled === data.avoid && Number.isSafeInteger(data.hold_seq) &&
              data.hold_seq > freshLastProof && data.hold_seq <= holdSequence &&
              typeof data.nonce === 'string' && socket.bufferedAmount === 0) {
            freshLastProof = data.hold_seq;
            send({t:'drive',fresh:'proof',nonce:data.nonce,generation:data.generation,
                  hold_seq:data.hold_seq,hold_id:data.hold_id,action:data.action,
                  speed:data.speed,avoid:data.avoid});
          }
        }
        else if (data.t === 'status') onStatus(data);""")
    change("if (data.reason === 'stale_generation') {",
           "if (data.reason === 'stale_generation' || data.reason === 'fresh_reject') {")
    change("window.__epochTest = { send, status: () => status, injectStatus: onStatus };",
           """window.__epochTest = { send, status: () => status, injectStatus: onStatus,
        setCounters: (seq,id) => { holdSequence=seq; freshHoldId=id; },
        counters: () => ({seq:holdSequence,id:freshHoldId,lastProof:freshLastProof}) };""")
    return html

def make_fresh_app(lab):
    app=web.Application(client_max_size=8192)
    app["native"]=lab
    app.cleanup_ctx.append(context)
    html=fresh_dashboard()
    async def dashboard(request):
        assert request.remote=="127.0.0.1"
        return web.Response(text=html,content_type="text/html")
    app.add_routes([web.get("/dashboard",dashboard),web.get("/ws",simulator.websocket),
                    web.get("/api/state",snapshot),web.post("/api/settings",settings),
                    web.get("/api/trace",trace_download)])
    return app
