"""Deterministic paired network-policy experiment, NOT a browser/ESP emulator.

Real native Control and FrontAvoidance via sim_api; injected 5ms owner ticks,
clear synthetic ranges and previous-TX ACK. The protocol, client input,
network scheduling and server guard are explicit models. No socket or board.
"""
import ctypes as ct
import gzip
import hashlib
import heapq
import json
import os
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "utils"))
from build_host import BUILD, compiler, build

OUT = ROOT / "build/lease_lab/transport_policy"
SEEDS = (1612, 20261216, 20261217, 20261218, 20261219, 20261220, 20261221, 20261222)
PROFILES = {
    "clean": (0, 0, 0),
    "jitter": (10, 30, .05),
    "stress": (35, 75, .10),
    "burst": (10, 30, .05),
    "hol": (10, 30, .05),
}
POLICIES = {
    "baseline": ("baseline", 0, 100),
    "epoch_receipt": ("epoch", 0, 100),
    "proof150": ("proof", 150, 100),
    "rolling200": ("rolling", 200, 100),
    "pulse200_50": ("pulse", 200, 50),
    "pulse200_25": ("pulse", 200, 25),
    "pulse200_25_tx25": ("pulse", 200, 25),
    "pulse200_25_window2": ("pulse", 200, 25),
    "pulse200_25_window4": ("pulse", 200, 25),
}
HOL = ((1800, 2075), (4300, 4600))
BURST = ((1800, 1980), (4300, 4520))
# 4 presses: long hold with steering, then 3 short holds. Gaps allow
# quiescence/epoch acknowledgement, not an oracle that re-stamps held input.
HOLDS = ((200, 6200), (7000, 7450), (8250, 8700), (9500, 9950))
HORIZON = 11000


class Native:
    def __init__(self):
        manifest = json.loads((BUILD/"manifest.json").read_text()) if (BUILD/"manifest.json").exists() else build(run=False)
        self.hash = manifest["source_sha256"]
        self.directory = os.add_dll_directory(str(compiler().parent)) if os.name == "nt" else None
        self.dll = d = ct.CDLL(manifest["library"])
        d.avoid_create.restype = ct.c_void_p
        d.avoid_control.restype = ct.c_void_p
        for method in ("avoid_destroy", "avoid_control", "avoid_cancel", "avoid_clear_hold_batch"):
            getattr(d, method).argtypes = [ct.c_void_p]
        d.avoid_queue_hold.argtypes = [ct.c_void_p,ct.c_uint64]
        d.car_event.argtypes = [ct.c_void_p]+[ct.c_uint]*5+[ct.c_uint64]
        d.car_event.restype = ct.c_int
        d.avoid_step.argtypes = [ct.c_void_p,ct.c_uint64,ct.c_int,ct.c_bool,ct.POINTER(ct.c_uint32),
            ct.POINTER(ct.c_uint64),ct.c_uint64,ct.c_uint64,ct.c_uint,ct.c_bool,ct.c_uint,ct.POINTER(ct.c_int)]


class Sim:
    def __init__(self, native, policy, avoid, profile, seed, scenario="hold"):
        self.n = native
        self.d = native.dll
        self.ptr = self.d.avoid_create()
        self.control = self.d.avoid_control(self.ptr)
        self.policy = policy
        self.kind,self.ttl,self.period = POLICIES[policy]
        self.tx_period = 25 if "tx25" in policy or "window" in policy else 50
        self.window = 2 if "window2" in policy else 4 if "window4" in policy else 0
        self.inflight = []
        self.max_inflight = self.window_skips = 0
        self.avoid = avoid
        self.lease = 250 if avoid else 500
        self.profile,self.seed,self.scenario = profile,seed,scenario
        self.t = 1
        self.serial = self.seq = self.token = 0
        self.gen = self.client_gen = 1
        self.client_grant = None
        self.pending = []
        self.zero_pending = False
        self.deadline = None
        self.last_seq = self.last_token = 0
        self.zero_seen = set()
        self.issued = {}
        self.queue = []
        self.fifo = {}
        self.down = False
        self.hold = 0
        self.hold_gen = None
        self.action = 1
        self.output = (ct.c_int*7)()
        self.ranges = (ct.c_uint32*4)(1200,1200,1200,1200)
        self.stamps = (ct.c_uint64*4)()
        self.trace = []
        self.powered = False
        self.last_edge = None
        self.first_ack = {}
        self.false_stops = self.power_interruptions = 0
        self.expiry = 0
        self.accepted = self.sent = self.rejected = 0
        self.max_positive_queue = 0
        self.last_power = None
        self.replay_edges = 0
        self.post_release_power = 0
        self.zero_delivered = 0
        self.native_latch = 0
        self.first_hold_power = False
        self.first_hold_interrupted = False
        self.input_windows = (HOLDS if scenario=="hold" else
            ((200,260),) if scenario in ("first","first_valid") else
            ((200,260),(310,370),(1200,1500)) if scenario=="many_fifo" else ((200,1000),))
        self.end = HORIZON if scenario=="hold" else 2200
        self.trace_on = seed==SEEDS[0] or scenario!="hold"

    def log(self,event,**kw):
        if self.trace_on:
            self.trace.append(dict(ms=self.t,event=event,gen=self.gen,**kw))

    def rand(self,lane,field):
        # Time-indexed paired faults, independent of protocol traffic count.
        key=f"{self.seed}:{self.profile}:{lane}:{self.t//5}:{field}".encode()
        return int.from_bytes(hashlib.sha256(key).digest()[:8],"little")/2**64

    def network(self,lane,msg):
        lo,hi,loss = PROFILES[self.profile]
        if self.scenario in ("first","first_valid","many_fifo"):
            # First positive upstream delayed behind a short press. Both
            # zero copies lost. Challenge asks are also delayed.
            if self.scenario!="many_fifo" and msg["kind"] in ("zero","stop"):
                self.log("loss",lane=lane,msg=msg,reason="both_zero_lost")
                return
            if lane=="up" and msg["kind"] in ("drive","ask") and self.t<400:
                lo=hi=90 if self.scenario=="first_valid" else 570
            if self.scenario=="many_fifo" and msg["kind"]=="zero" and self.t<400:
                if lane=="aux": # explicitly lose auxiliary copies for old holds
                    self.log("loss",lane=lane,msg=msg,reason="aux_lost")
                    return
                lo=hi=570
        if self.scenario=="blackout" and self.t>=900 and self.t<1550:
            # Common delivery blackout, including both zero paths.
            self.log("loss",lane=lane,msg=msg,reason="common_blackout")
            return
        if self.profile=="burst" and any(a<=self.t<b for a,b in BURST):
            self.log("loss",lane=lane,msg=msg,reason="common_burst")
            return
        if self.rand(lane,"loss")<loss:
            self.log("loss",lane=lane,msg=msg,reason="seeded_application_deletion")
            return
        delay=lo+int(self.rand(lane,"delay")*(hi-lo+1))
        due=self.t+delay
        # Same WebSocket and server dispatcher suffer shared HOL. Even
        # compact grants and auxiliary zeros share this modeled dispatcher.
        if self.profile=="hol":
            for a,b in HOL:
                if self.t<b and due>=a:
                    due=max(due,b)
        if lane in ("up","down"):
            due=max(due,self.fifo.get(lane,0))
            self.fifo[lane]=due
        self.serial+=1
        heapq.heappush(self.queue,(due,self.serial,lane,msg))
        self.log("send",lane=lane,due_ms=due,msg=msg)
        self.max_positive_queue=max(self.max_positive_queue,sum(
            m["kind"] in ("drive","ask","proof") for _,_,l,m in self.queue if l=="up"))

    def token_msg(self,kind="grant",command=None):
        self.token+=1
        p=dict(kind=kind,token=self.token,issue=self.t,expires=self.t+self.ttl,generation=self.gen,accepted_seq=self.last_seq)
        if command is not None:
            p["command"]=command
        self.issued[self.token]=p
        self.log("issue",token=self.token,expires=p["expires"])
        return p

    def rotate(self,reason):
        if reason=="expiry":
            self.expiry+=1
            if self.down:
                self.false_stops+=1
                if self.hold==1 and self.first_hold_power:
                    self.first_hold_interrupted=True
        self.d.avoid_cancel(self.ptr)
        assert self.d.car_event(self.control,3,4 if reason=="expiry" else 1,0,0,0,self.t)
        self.gen+=1
        self.pending.clear()
        self.zero_pending=True
        self.deadline=None
        self.last_seq=self.last_token=0
        self.issued.clear()
        self.log("epoch_zero",reason=reason)

    def valid_pending(self):
        if not self.pending:
            return False
        p=self.pending[-1]
        return p["generation"]==self.gen and self.t<p["expires"] and self.t<p["cutoff"]

    def boundary_pending(self):
        return (self.deadline is not None and self.valid_pending() and
                self.pending[-1]["rx"]<self.deadline<=self.t and
                self.pending[-1]["cutoff"]>self.deadline)

    def guard(self):
        # Pending validated before the old deadline may bridge the boundary.
        # It cannot grant output unless it remains valid at native consume.
        # No extra grace or synthetic renewal when no pending is present.
        if self.kind!="baseline" and self.deadline is not None and self.t>=self.deadline:
            if not self.boundary_pending():
                self.rotate("expiry")

    def status(self):
        msg=dict(kind="status",generation=self.gen,phase=int(self.output[0]))
        if self.kind=="rolling":
            msg["grant"]=self.token_msg()
        self.network("down",msg)

    def send_drive(self):
        if not self.down or self.hold_gen!=self.client_gen:
            return
        if self.window and len(self.inflight)>=self.window:
            self.window_skips+=1
            self.log("coalesce_latest",action=self.action,inflight=len(self.inflight))
            return
        self.seq+=1
        c=dict(kind="drive",generation=self.hold_gen,seq=self.seq,hold=self.hold,action=self.action,origin=self.t)
        if self.kind=="proof":
            c["kind"]="ask"
        elif self.kind in ("rolling","pulse"):
            p=self.client_grant
            if p is None or p["generation"]!=self.hold_gen:
                return
            c["token"]=p["token"]
        self.sent+=1
        if self.window:
            self.inflight.append(self.seq)
            self.max_inflight=max(self.max_inflight,len(self.inflight))
        self.network("up",c)

    def input(self,down):
        self.down=down
        if down:
            self.hold+=1
            self.hold_gen=self.client_gen
            self.action=1
            self.log("press",hold=self.hold,client_gen=self.client_gen)
            self.send_drive()
        else:
            self.log("release",hold=self.hold)
            self.hold_gen=None
            z=dict(kind="zero",zid=self.hold,generation=self.client_gen)
            self.network("up",z)
            if self.kind!="baseline":
                self.network("aux",z.copy())

    def receive(self,lane,m):
        self.log("receive",lane=lane,msg=m)
        k=m["kind"]
        if lane=="down":
            if k=="status":
                if m["generation"]>self.client_gen:
                    self.client_gen=m["generation"]
                    self.hold_gen=None # no implicit re-arm
                    self.client_grant=None
                    self.inflight.clear()
                if m["generation"]==self.client_gen:
                    if self.kind=="baseline" and self.avoid and m["phase"] in (5,6) and self.hold_gen is not None:
                        self.hold_gen=None
                        self.network("up",dict(kind="zero",zid=self.hold,generation=self.client_gen))
                    if m.get("grant"):
                        self.remember(m["grant"])
            elif k=="grant":
                self.remember(m)
            elif k=="challenge":
                c=m["command"]
                if self.down and self.hold_gen==c["generation"] and self.hold==c["hold"] and self.action==c["action"]:
                    self.network("up",dict(c,kind="proof",token=m["token"]))
            return
        self.guard()
        if k=="status_req":
            self.status()
            return
        if k=="zero":
            if self.kind!="baseline":
                if m["zid"] in self.zero_seen:
                    self.log("duplicate_zero",zid=m["zid"])
                    return
                self.zero_seen.add(m["zid"])
                if self.down and self.hold!=m["zid"]:
                    self.false_stops+=1
                    self.log("late_zero_stops_new_hold",zid=m["zid"])
                self.rotate("neutral")
            else:
                self.pending.clear()
                self.d.avoid_cancel(self.ptr)
                self.zero_pending=True
            self.zero_delivered+=1
            return
        if m["generation"]!=self.gen or self.zero_pending:
            self.rejected+=1
            self.log("reject",reason="epoch_or_zero",seq=m["seq"])
            return
        # Preserve the validated pre-cutoff batch until the owner consumes
        # it. A later frame must not overwrite evidence of continuity.
        if self.kind!="baseline" and self.boundary_pending():
            self.rejected+=1
            self.log("reject",reason="pending_on_boundary",seq=m["seq"])
            return
        if k=="ask" and self.kind=="proof":
            p=self.token_msg("challenge",m)
            self.network("down",p)
            return
        if self.kind=="baseline":
            p=dict(m,rx=self.t,expires=10**9,cutoff=10**9)
        elif self.kind=="epoch":
            # Receipt-origin deadline; epoch barrier, strict increasing seq.
            # No grant age evidence: first unseen delayed drive still valid.
            if m["seq"]<=self.last_seq:
                self.rejected+=1
                self.log("reject",reason="sequence",seq=m["seq"])
                return
            self.last_seq=m["seq"]
            p=dict(m,rx=self.t,expires=self.t+self.lease,cutoff=self.t+self.lease)
        else:
            g=self.issued.get(m.get("token"))
            if (g is None or g["generation"]!=self.gen or self.t>=g["expires"] or
                    m["seq"]<=self.last_seq or g["token"]<self.last_token or
                    (self.kind=="proof" and (k!="proof" or any(m[x]!=g["command"][x] for x in ("seq","hold","action","generation"))))):
                self.rejected+=1
                self.log("reject",reason="grant_or_sequence",seq=m["seq"])
                return
            if self.kind=="proof":
                self.issued.pop(g["token"])
            self.last_seq=m["seq"]
            self.last_token=g["token"]
            p=dict(m,rx=self.t,expires=g["expires"],cutoff=g["issue"]+self.lease,issue=g["issue"])
            assert p["cutoff"]<=self.t+self.lease
            if self.kind=="rolling":
                self.network("down",self.token_msg())
        self.accepted+=1
        self.pending.append(p)
        self.log("enqueue",seq=p["seq"],rx=self.t,cutoff=p["cutoff"])

    def remember(self,p):
        if p["generation"]!=self.client_gen:
            return
        if self.client_grant is None or p["token"]>self.client_grant["token"]:
            self.client_grant=p
            # Cumulative accepted sequence in a new grant. No timer
            # discards in-flight permission or invents acknowledgement.
            self.inflight=[seq for seq in self.inflight if seq>p["accepted_seq"]]

    def tick(self):
        self.guard()
        duty=-1
        action=self.action_native if hasattr(self,"action_native") else 1
        batch=[]
        if self.zero_pending:
            duty=0
            self.pending.clear()
            self.zero_pending=False
        elif self.pending:
            if self.kind=="baseline" or self.valid_pending():
                batch=self.pending[:]
                p=batch[-1]
                if self.kind!="baseline":
                    self.deadline=p["cutoff"]
                duty=30
                action=self.action_native=p["action"]
                # Preserve receive continuity of all accepted batch members.
                for q in batch:
                    self.d.avoid_queue_hold(self.ptr,q["rx"]*1000)
            else:
                self.log("consume_reject",reason="expired_pending",seq=self.pending[-1]["seq"])
            self.pending.clear()
        for i in range(4):
            self.stamps[i]=self.t*1000
        spi_ok=True # transport sweep only; ACK-loss tested by browser fixture
        self.d.avoid_step(self.ptr,self.t*1000,duty,spi_ok,self.ranges,self.stamps,
            self.t*1000,0,action,self.avoid,500,self.output)
        phase,act,left,right,driver,ack_l,ack_r=self.output
        powered=bool(driver and (left or right))
        state=(phase,act,left,right,driver,ack_l,ack_r)
        if state!=self.last_edge or batch:
            self.log("consume_pwm_ack",seqs=[p["seq"] for p in batch],action=act,
                     phase=phase,pwm=[left,right],driver=bool(driver),ack=[ack_l,ack_r],
                     tx_tick=self.t//5,ack_previous_tick=self.t//5-1)
            self.last_edge=state
        if self.kind!="baseline" and phase in (5,6) and self.deadline is not None:
            self.native_latch+=1
            self.rotate("expiry")
        if powered:
            self.last_power=self.t
            if not self.down:
                self.post_release_power+=5
                if not self.powered:
                    self.replay_edges+=1
            if self.down and self.hold==1:
                self.first_hold_power=True
            if self.down and (ack_l or ack_r) and self.hold not in self.first_ack:
                self.first_ack[self.hold]=self.t-self.input_windows[self.hold-1][0]
        elif self.powered and self.down:
            self.power_interruptions+=1
            if self.hold==1:
                self.first_hold_interrupted=True
        self.powered=powered

    def run(self):
        try:
            start={a for a,b in self.input_windows}
            end={b for a,b in self.input_windows}
            for self.t in range(1,self.end+1):
                if self.t in start:
                    self.input(True)
                if self.t in end:
                    self.input(False)
                if self.scenario=="hold" and self.t in (700,1150,1600,2150):
                    self.action={700:5,1150:1,1600:6,2150:1}[self.t]
                    self.log("steer",action=self.action)
                    self.send_drive()
                if self.down and self.t%self.tx_period==0 and self.t not in start:
                    self.send_drive()
                if self.t%100==0 or self.t==1:
                    self.network("up",dict(kind="status_req"))
                if self.kind=="pulse" and (self.t%self.period==0 or self.t==1):
                    self.network("down",self.token_msg())
                while self.queue and self.queue[0][0]<=self.t:
                    _,_,lane,msg=heapq.heappop(self.queue)
                    self.receive(lane,msg)
                # Keep issued grants bounded; old grant never re-issued.
                if self.t%50==0:
                    self.issued={k:v for k,v in self.issued.items() if self.t<v["expires"]}
                if self.t%5==0:
                    self.tick()
            assert not self.powered and not any(self.output[5:7]), (self.policy,self.profile,self.seed,self.scenario)
            return dict(policy=self.policy,avoid=self.avoid,profile=self.profile,seed=self.seed,scenario=self.scenario,
                        sent=self.sent,accepted=self.accepted,rejected=self.rejected,
                        max_positive_queue=self.max_positive_queue,expiry=self.expiry,native_latch=self.native_latch,
                        false_stops=self.false_stops,power_interruptions=self.power_interruptions,
                        max_inflight=self.max_inflight,window_skips=self.window_skips,misses=len(self.input_windows)-len(self.first_ack),
                        press_ack_ms=list(self.first_ack.values()),
                        continuous_first_hold=self.first_hold_power and not self.first_hold_interrupted,
                        replay_edges=self.replay_edges,post_release_power_ms=self.post_release_power,
                        final_power_ms=self.last_power,zero_delivered=self.zero_delivered,
                        stopped_at_end=True)
        finally:
            self.d.avoid_destroy(self.ptr)


def aggregate(rows):
    out=[]
    for policy in POLICIES:
        for avoid in (False,True):
            for profile in PROFILES:
                r=[x for x in rows if x["policy"]==policy and x["avoid"]==avoid and x["profile"]==profile and x["scenario"]=="hold"]
                lat=[v for x in r for v in x["press_ack_ms"]]
                out.append(dict(policy=policy,avoid=avoid,profile=profile,n=len(r),
                    continuous=sum(x["continuous_first_hold"] for x in r),
                    false_stops=sum(x["false_stops"] for x in r),misses=sum(x["misses"] for x in r),
                    press_ack_median=statistics.median(lat) if lat else None,
                    press_ack_max=max(lat,default=None),replay_edges=sum(x["replay_edges"] for x in r),
                    power_interruptions=sum(x["power_interruptions"] for x in r),
                    window_skips=sum(x["window_skips"] for x in r),
                    max_inflight=max(x["max_inflight"] for x in r),
                    max_positive_queue=max(x["max_positive_queue"] for x in r)))
    return out


def main():
    native=Native()
    OUT.mkdir(parents=True,exist_ok=True)
    rows=[]
    # Run all by default. Incremental run adds a new policy without
    # repeating already measured native cases from the same schema.
    only = sys.argv[1] if len(sys.argv)>1 else None
    if only:
        assert only in POLICIES
        previous=json.loads((OUT/"summary.json").read_text(encoding="utf-8"))
        assert previous["source_sha256"]==native.hash and previous["runner_sha256"]==hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        rows=[r for r in previous["rows"] if r["policy"]!=only]
    for policy in POLICIES:
        if only and policy!=only:
            continue
        for avoid in (False,True):
            for profile in PROFILES:
                for seed in SEEDS:
                    sim=Sim(native,policy,avoid,profile,seed)
                    rows.append(sim.run())
                    if sim.trace_on:
                        with gzip.open(OUT/f"{policy}-{avoid}-{profile}-{seed}.json.gz","wt",encoding="utf-8") as f:
                            json.dump(dict(result=rows[-1],timeline=sim.trace),f)
            for scenario in ("first","first_valid","many_fifo","blackout"):
                sim=Sim(native,policy,avoid,"clean",SEEDS[0],scenario)
                rows.append(sim.run())
                with gzip.open(OUT/f"{policy}-{avoid}-{scenario}.json.gz","wt",encoding="utf-8") as f:
                    json.dump(dict(result=rows[-1],timeline=sim.trace),f)
    # Counterexamples are expected outcomes, not passing no-replay checks.
    for r in rows:
        if r["scenario"]=="first":
            assert bool(r["replay_edges"])==(r["policy"] in ("baseline","epoch_receipt")),r
        if r["scenario"]=="blackout":
            assert r["replay_edges"]==0,r
        if r["scenario"]=="many_fifo":
            expected=2 if r["policy"]=="baseline" else 1 if r["policy"]=="epoch_receipt" else 0
            assert r["replay_edges"]==expected,r
        if r["scenario"]=="first_valid":
            assert bool(r["replay_edges"])==(r["policy"]!="proof150"),r
    summary=aggregate(rows)
    payload=dict(model="deterministic schedule + actual native Control/FrontAvoidance; synthetic ACK; no ESP/browser",
                 source_sha256=native.hash,runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),seeds=SEEDS,profiles=PROFILES,policies=POLICIES,rows=rows,aggregate=summary)
    (OUT/"summary.json").write_text(json.dumps(payload,indent=2),encoding="utf-8")
    print("DONE",len(rows),"runs; expected counterexamples are observations")
    for r in summary:
        print(r["policy"],"avoid" if r["avoid"] else "plain",r["profile"],
              "continuous",f'{r["continuous"]}/{r["n"]}',"miss",r["misses"],"false_stop",r["false_stops"],
              "ACK median",r["press_ack_median"],"replay",r["replay_edges"],"queue",r["max_positive_queue"],"interruptions",r["power_interruptions"],"window skips",r["window_skips"])
    for r in rows:
        if r["scenario"]!="hold":
            print("FOCUSED",r["policy"],r["avoid"],r["scenario"],"replay",r["replay_edges"],
                  "post release powered ms",r["post_release_power_ms"],"last power",r["final_power_ms"])


if __name__=="__main__":
    main()
