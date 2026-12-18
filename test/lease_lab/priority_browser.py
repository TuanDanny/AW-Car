"""Paired priority-zero lane experiment, loopback only.
A real browser sends a separate HTTP POST while its drive WebSocket FIFO is
gated. Native Control/FrontAvoidance are unchanged. No ESP/RF/FPGA claim.
"""
import asyncio
import json
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from playwright.async_api import async_playwright
from freshness_fixture import FreshLab, make_fresh_app, Lab
from freshness_browser import FreshRelay, Cases
from freshness_sweep import baseline_app, is_powered
from priority_fixture import PriorityLab, make_priority_app
from replay_review import now
from run_browser import choose_ports, wait_until

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"build/lease_lab/priority_zero"


class PriorityRelay(FreshRelay):
    def __init__(self,*args):
        super().__init__(*args)
        self.lane_policy="deliver"
        self.lane_gate=asyncio.Event()
        self.lane_gate.set()

    def lane(self,policy):
        self.lane_policy=policy
        if policy=="gate":
            self.lane_gate.clear()
        else:
            self.lane_gate.set()

    async def priority(self,request):
        if request.remote!="127.0.0.1" or request.headers.get("Origin")!=f"http://127.0.0.1:{self.port}":
            raise web.HTTPForbidden()
        x=await request.json()
        f=dict(conn=self.connection,kind=x.get("t"),zero_id=x.get("zero_id"))
        policy=self.lane_policy
        a=self.record("priority_arrival",**f,policy=policy)
        if policy=="drop":
            self.record("priority_drop",**f)
            return web.json_response({"ok":False},status=503)
        if policy=="gate":
            await self.lane_gate.wait()
        self.record("priority_dispatch",**f,queue_age_us=now()-a["host_us"])
        async with self.session.post(self.upstream+"/priority-zero",json=x,
                                     headers={"Origin":self.upstream}) as r:
            data=await r.json()
            self.record("priority_reply",**f,ok=data.get("ok"),duplicate=data.get("duplicate",False),
                        reason=data.get("reason"))
            return web.json_response(data,status=r.status)


class PriorityCases(Cases):
    async def open(self,avoid):
        self.relay.lane("deliver")
        await super().open(avoid)

    async def close(self):
        self.relay.lane("deliver")
        await super().close()

    def records(self):
        return [e for e in self.relay.events if e.get("conn")==self.relay.connection]

    async def next_frame(self, predicate):
        # Unlike Harness.step, do not impose an extra artificial sleep.
        while self.relay.queue:
            f=await self.relay.step()
            if predicate(f):
                return f
        raise AssertionError("target frame missing")

    async def wait_lane(self, event="priority_zero", lane="priority", kind=None):
        return await wait_until(lambda:next((e for e in self.events(event)
            if e.get("lane")==lane and (kind is None or e.get("kind")==kind)),None),
            "priority lane receipt",timeout=3,interval=.005)

    async def drop_fifo_zero(self):
        await self.queued("neutral")
        for raw,f,at in self.relay.queue:
            if f["kind"] in ("neutral","stop"):
                f["drop"]=True

    def timeline(self,release_begin,release_end,pre,until):
        native=[e for e in self.lab.lease_trace if e["event"]=="consume_decide"
                and release_begin<=e["host_us"]<=until]
        post=[e for e in native if e["host_us"]>=release_end]
        powered=[e for e in post if is_powered(e)]
        was_powered=pre["driver"] and any(pre["pwm"])
        last_power=max((e["host_us"] for e in powered),default=release_begin)
        zero=next((e for e in native if e["host_us"]>=last_power and
                   not e["driver"] and e["pwm"]==[0,0]),None)
        ack=next((e for e in native if zero and e["host_us"]>=zero["host_us"]
                  and e["ack_valid"] and e["ack"]==[0,0]),None)
        if was_powered or powered:
            assert zero is not None,"missing zero trace"
        return dict(release_begin_host_us=release_begin,release_end_host_us=release_end,
                    powered_at_release=bool(was_powered),post_release_power_edge=bool(powered),
                    first_power_after_release_ms=(powered[0]["host_us"]-release_begin)/1000 if powered else None,
                    final_zero_upper_ms=(zero["host_us"]-release_begin)/1000 if (was_powered or powered) else 0,
                    final_ack_upper_ms=(ack["host_us"]-release_begin)/1000 if ack and (was_powered or powered) else None,
                    final_zero_host_us=zero["host_us"] if zero else None,
                    zero_ack_host_us=ack["host_us"] if ack else None)

    async def save_case(self,name,**fields):
        assert not self.errors,self.errors
        assert self.lab.trace_dropped==0
        trace=self.records()
        arrivals=[e["id"] for e in trace if e["event"]=="arrival"]
        dispatched=[e["id"] for e in trace if e["event"] in ("dispatch","drop_up")]
        assert dispatched==arrivals[:len(dispatched)]
        (OUT/(name+".json")).write_text(json.dumps(dict(case=name,**fields,relay=trace,
            simulator=list(self.lab.lease_trace),browser=await self.page.evaluate("window.__review()"),
            native_source_sha256=self.lab.source_hash),indent=2),encoding="utf-8")
        print("CASE",name,json.dumps(fields),flush=True)
        return dict(case=name,**fields)

    async def first_press(self,variant,avoid,policy):
        await self.open(avoid)
        try:
            await self.pause()
            await self.page.keyboard.down("w")
            await self.queued("drive")
            if variant!="baseline":
                await self.next_frame(lambda f:f["fresh"]=="ask")
                await wait_until(lambda:any(f["fresh"]=="proof" for _,f,_ in self.relay.queue),
                                 "proof queued before release",interval=.005)
            if variant=="dual":
                self.relay.lane("gate" if policy=="late" else "drop" if policy in ("lane_lost","both_lost","blackout") else "deliver")
            pre=self.state()
            assert self.stopped()
            release_begin=now()
            await self.page.keyboard.up("w")
            release_end=now()
            await self.queued("neutral")
            if variant=="dual":
                await wait_until(lambda:any(e["event"]=="priority_arrival" and e["kind"]=="neutral" for e in self.records()),
                                 "browser emitted separate HTTP zero",interval=.005)
                if policy in ("fast","fifo_lost"):
                    z=await self.wait_lane(kind="neutral")
                    assert z["pwm"]==[0,0] and not z["driver"]
                if policy in ("fifo_lost","both_lost","blackout"):
                    await self.drop_fifo_zero()
            if policy=="blackout":
                # Both stop copies lost, no delivery of any positive frame
                # until the original challenge deadline has elapsed.
                await asyncio.sleep(.62)
            f=await self.next_frame(lambda f:f["kind"]=="drive" and
                                    (variant=="baseline" or f["fresh"]=="proof"))
            await asyncio.sleep(.035)
            # Fast path must reject even a proof that would still be valid.
            expect_move = variant!="dual" or policy in ("late","lane_lost","both_lost")
            if expect_move:
                await wait_until(self.moving,"valid pre-release proof produces PWM",timeout=.19,interval=.005)
            if policy=="late":
                self.relay.lane("deliver")
                await self.wait_lane(kind="neutral")
            if policy=="lane_lost":
                await self.next_frame(lambda f:f["kind"]=="neutral")
            # Preserve FIFO gating long enough for original timeout to act.
            await asyncio.sleep(.60 if not avoid else .32)
            assert self.stopped(),self.state()
            # All queued zero copies in explicit loss cases are deleted; no
            # accidentally restored zero from the original release.
            if variant=="dual" and policy in ("fifo_lost","both_lost","blackout"):
                for raw,q,at in self.relay.queue:
                    if q["kind"] in ("neutral","stop"):
                        q["drop"]=True
            await self.drain()
            await asyncio.sleep(.10)
            assert self.stopped()
            t=self.timeline(release_begin,release_end,pre,now())
            assert t["post_release_power_edge"]==expect_move,(variant,policy,t)
            accepted=[e for e in self.events("fresh_accept") if e["seq"]==f["seq"]]
            revoked_age=None
            lane_receipt=None
            if variant=="dual" and policy in ("fast","fifo_lost","blackout"):
                assert not accepted
            if variant=="dual" and policy in ("fast","fifo_lost"):
                issued=next(e for e in self.events("fresh_issue") if e["seq"]==f["seq"])
                rejected=next(e for e in self.events("fresh_reject") if e["seq"]==f["seq"] and e["fresh"]=="proof")
                zero=next(e for e in self.events("priority_zero") if e["lane"]=="priority")
                revoked_age=rejected["sim_us"]-issued["issue_us"]
                assert rejected["reason"]=="generation_mode_link"
                assert 0<=revoked_age<self.lab.ttl_us,(issued,rejected)
                assert zero["host_us"]<rejected["host_us"]
                lane_receipt=(zero["host_us"]-release_begin)/1000
            if variant=="dual" and policy=="both_lost":
                assert self.events("fresh_timeout") and not self.events("priority_zero")
                assert any(e["event"]=="drop_up" and e["kind"]=="neutral" for e in self.records())
            if variant=="dual" and policy=="blackout":
                assert not self.events("priority_zero") and not self.events("fresh_accept")
            if variant=="dual" and policy=="lane_lost":
                assert any(e["lane"]=="fifo" for e in self.events("priority_zero"))
            if variant=="dual" and policy=="fast":
                assert any(e["event"]=="priority_duplicate" for e in self.lab.lease_trace)
            name=f"{variant}_{'avoid' if avoid else 'plain'}_first_{policy}"
            dispatch=next(e for e in self.records() if e["event"]=="dispatch" and e["id"]==f["id"])
            return await self.save_case(name,variant=variant,avoid=avoid,policy=policy,
                expected_counterexample=expect_move,first_frame_queue_age_us=dispatch["queue_age_us"],
                accepted_proof_age_us=(accepted[0]["at_us"]-accepted[0]["issue_us"]) if accepted else None,
                revoked_valid_proof_age_us=revoked_age,priority_receipt_upper_ms=lane_receipt,
                **t)
        finally:
            await self.close()

    async def active_blackout(self,avoid):
        await self.open(avoid)
        try:
            await self.fresh_press()
            g=self.state()["generation"]
            await self.pause()
            await self.queued("drive")
            self.relay.lane("drop")
            pre=self.state()
            assert self.moving()
            release_begin=now()
            await self.page.keyboard.up("w")
            release_end=now()
            await self.drop_fifo_zero()
            await wait_until(self.stopped,"watchdog with both lanes blocked",timeout=.8,interval=.005)
            timeout=next(e for e in self.events("fresh_timeout") if e["old_generation"]==g)
            # Restore transport after timeout; all old positive frames rejected.
            for raw,f,at in self.relay.queue:
                if f["kind"] in ("neutral","stop"):
                    f["drop"]=True
            await self.drain()
            await asyncio.sleep(.10)
            assert self.stopped() and self.no_power(timeout["host_us"])
            assert not self.events("priority_zero")
            return await self.save_case("dual_"+("avoid" if avoid else "plain")+"_active_blackout",
                avoid=avoid,watchdog=True,deadline_us=timeout["deadline_us"],
                timeout_at_us=timeout["at_us"],no_replay_after_timeout=True,
                **self.timeline(release_begin,release_end,pre,now()))
        finally:
            await self.close()

    async def active_gate(self,variant,avoid):
        await self.open(avoid)
        try:
            await self.fresh_press()
            await asyncio.sleep(.12)
            await self.pause()
            await self.queued("drive")
            pre=self.state()
            assert self.moving()
            release_begin=now()
            await self.page.keyboard.up("w")
            release_end=now()
            await self.queued("neutral")
            if variant=="dual":
                z=await self.wait_lane(kind="neutral")
                assert z["pwm"]==[0,0] and not z["driver"]
            # Same 620ms upstream gate, no stop deletion. Measure the zero
            # while all main WS frames remain blocked.
            await asyncio.sleep(.62)
            assert self.stopped()
            before_drain=now()
            gated=self.timeline(release_begin,release_end,pre,before_drain)
            # Let each queued drive actually reach a native tick rather than
            # mask replay by draining it in the same tick as neutral.
            for _ in range(len(self.relay.queue)):
                f=await self.relay.step()
                if f["kind"]=="drive":
                    await asyncio.sleep(.055)
            self.relay.resume()
            await wait_until(self.stopped,"final zero after active gate drain")
            await asyncio.sleep(.10)
            replay=not self.no_power(before_drain)
            assert replay==(variant=="baseline" and not avoid),(variant,avoid,replay)
            return await self.save_case(f"{variant}_{'avoid' if avoid else 'plain'}_active_gate",
                variant=variant,avoid=avoid,gate_ms=620,replay_after_drain=replay,
                gate_zero_upper_ms=gated["final_zero_upper_ms"],
                gate_ack_upper_ms=gated["final_ack_upper_ms"],
                **self.timeline(release_begin,release_end,pre,now()))
        finally:
            await self.close()

    async def delayed_duplicate(self,avoid):
        await self.open(avoid)
        try:
            await self.fresh_press()
            self.relay.lane("gate")
            await self.page.keyboard.up("w")
            z=await self.wait_lane(lane="fifo",kind="neutral")
            await wait_until(self.stopped,"FIFO zero")
            await self.wait_generation()
            await self.fresh_press()
            generation=self.state()["generation"]
            mark=now()
            self.relay.lane("deliver")
            duplicate=await self.wait_lane(event="priority_duplicate",kind="neutral")
            assert duplicate["zero_id"]==z["zero_id"]
            await asyncio.sleep(.14)
            assert self.moving() and self.state()["generation"]==generation
            assert not any(e["host_us"]>=mark for e in self.events("priority_zero"))
            assert not any(e["event"]=="consume_decide" and e["host_us"]>=mark and
                           (not e["driver"] or not any(e["pwm"])) for e in self.lab.lease_trace)
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"second release")
            return await self.save_case("dual_"+("avoid" if avoid else "plain")+"_delayed_duplicate",
                avoid=avoid,old_zero_id=z["zero_id"],new_hold_generation=generation,
                duplicate_no_false_stop=True)
        finally:
            await self.close()

    async def healthy(self,variant,avoid):
        await self.open(avoid)
        try:
            mark=now()
            await self.page.keyboard.down("w")
            await wait_until(self.moving,"initial ACK",interval=.005)
            press_ack=(now()-mark)/1000
            g=self.state()["generation"]
            await self.page.keyboard.down("a")
            await wait_until(lambda:self.lab.state()["action"]=="forward_left","left")
            await self.page.keyboard.up("a")
            await wait_until(lambda:self.lab.state()["action"]=="forward","forward")
            await asyncio.sleep(6)
            assert self.moving() and self.state()["generation"]==g
            pre=self.state()
            release_begin=now()
            await self.page.keyboard.up("w")
            release_end=now()
            await wait_until(self.stopped,"healthy zero",interval=.005)
            await asyncio.sleep(.12)
            t=self.timeline(release_begin,release_end,pre,now())
            if variant=="dual":
                assert len(self.events("priority_zero"))==1,self.events("priority_zero")
                assert len(self.events("priority_duplicate"))==1,self.events("priority_duplicate")
            return await self.save_case(f"{variant}_{'avoid' if avoid else 'plain'}_healthy",
                variant=variant,avoid=avoid,press_to_ack_poll_upper_ms=press_ack,hold_6s=True,**t)
        finally:
            await self.close()

    async def many_holds(self,avoid):
        await self.open(avoid)
        try:
            # Three rapid released holds while drive FIFO blocked. Priority
            # zeros rotate epoch; all old asks are incapable of powering.
            await self.pause()
            mark=now()
            for i in range(3):
                await self.page.keyboard.down("w")
                await self.queued("drive",i+1)
                await self.page.keyboard.up("w")
                await self.queued("neutral",i+1)
            await wait_until(lambda:len(self.events("priority_zero"))>=3,"3 independent zeros")
            await self.drain()
            await asyncio.sleep(.10)
            assert self.stopped() and self.no_power(mark)
            assert not self.events("fresh_accept")
            await self.wait_generation()
            await self.fresh_press()
            # Actual STOP via keyboard, not synthetic HTTP request.
            self.relay.lane("deliver")
            await self.pause()
            mark2=now()
            await self.page.keyboard.press("Space")
            await self.queued("stop")
            z=await self.wait_lane(kind="stop")
            assert z["pwm"]==[0,0] and not z["driver"]
            await wait_until(self.stopped,"priority STOP ACK")
            await self.drain()
            await asyncio.sleep(.1)
            assert self.stopped() and self.no_power(z["host_us"])
            await self.page.keyboard.up("w")
            return await self.save_case("dual_"+("avoid" if avoid else "plain")+"_many_holds",
                avoid=avoid,queued_released_holds=3,priority_stop_receive_ms=(z["host_us"]-mark2)/1000,
                no_replay=True)
        finally:
            await self.close()


async def raw_owner(lab,api,url):
    lab.reset_world()
    lab.obstacles=[]
    async def post(x):
        async with api.post(url+"/priority-zero",json=x,headers={"Origin":url}) as r:
            return await r.json()
    async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as a:
        s=await a.receive_json()
        cap=s["priority_cap"]
        g=s["generation"]
        async def send(ws,x):
            await ws.send_json(x)
            return await ws.receive_json()
        async def drive(ws,g,seq,avoid=False):
            ch=await send(ws,dict(t="drive",fresh="ask",generation=g,hold_id=seq,hold_seq=seq,
                                  action="forward",speed=1,avoid=avoid))
            assert ch["t"]=="fresh_challenge",ch
            assert (await send(ws,dict(ch,t="drive",fresh="proof")))["ok"]
            await wait_until(lambda:lab.state()["left"]>0,"raw movement",interval=.005)
        def zero(cap,id,kind="neutral"):
            return dict(cap=cap,zero_id=id,t=kind)
        await drive(a,g,1)
        assert (await post(zero(cap,1)))["ok"]
        g2=lab.state()["generation"]
        assert lab.state()["left"]==0
        await drive(a,g2,2)
        # Exact duplicate after a newer hold must not cause a false stop.
        dup=await send(a,dict(t="neutral",zero_id=1))
        assert dup["duplicate"] and lab.state()["left"]>0 and lab.state()["generation"]==g2
        # A different delayed zero in the same current session is conservative:
        # it is not knowable from ID alone whether this is a live release.
        assert (await post(zero(cap,2)))["ok"]
        assert lab.state()["left"]==0
        false_stop=True
        g3=lab.state()["generation"]
        await drive(a,g3,3)
        assert not (await post(dict(zero(cap,3),t="drive")))["ok"]
        assert not (await post(zero("wrong",3)))["ok"]
        assert lab.state()["left"]>0
        async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as b:
            ns=await b.receive_json()
            newcap,ng=ns["priority_cap"],ns["generation"]
            assert newcap!=cap and ng!=g3
            assert (await a.receive(timeout=3)).type in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.CLOSING)
            await drive(b,ng,1)
            for kind in ("neutral","stop"):
                assert not (await post(zero(cap,99,kind)))["ok"]
            assert lab.state()["generation"]==ng and lab.state()["left"]>0
            # Distinct kind with same numeric ID must not suppress STOP.
            assert (await post(zero(newcap,1)))["ok"]
            ng2=lab.state()["generation"]
            assert (await send(b,dict(t="mode",mode="ai")))["ok"]
            ga=lab.state()["generation"]
            assert lab.event(7,1,1,900,ga)
            await wait_until(lambda:lab.state()["left"]>0,"native AI")
            assert not (await post(zero(newcap,2)))["ok"]
            assert lab.state()["mode"]=="ai" and lab.state()["left"]>0
            assert (await post(zero(newcap,1,"stop")))["ok"]
            assert lab.state()["mode"]=="manual" and lab.state()["left"]==0
        await wait_until(lambda:lab.owner is None,"disconnect")
        assert not (await post(zero(newcap,3,"stop")))["ok"]
    result=dict(case="raw_owner_duplicate_false_stop_ai",old_owner_rejected=True,duplicate_no_stop=True,
                distinct_late_zero_false_stop=false_stop,nonzero_lane_rejected=True,
                invalid_cap_rejected=True,ai_neutral_rejected=True,priority_stop_ai=True,
                disconnected_cap_rejected=True)
    (OUT/"raw_owner.json").write_text(json.dumps(dict(**result,simulator=list(lab.lease_trace)),indent=2),encoding="utf-8")
    print("CASE raw_owner",result,flush=True)
    return result


async def run_variant(browser,variant):
    lab=Lab() if variant=="baseline" else FreshLab() if variant=="ttl" else PriorityLab()
    vehicle=baseline_app(lab) if variant=="baseline" else make_fresh_app(lab) if variant=="ttl" else make_priority_app(lab)
    rp,sp=choose_ports(8868,8869)
    runner=web.AppRunner(vehicle);await runner.setup()
    relay_runner=None
    results=[]
    try:
        await web.TCPSite(runner,"127.0.0.1",sp).start()
        url=f"http://127.0.0.1:{sp}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
            relay=PriorityRelay(api,url,rp)
            app=web.Application()
            app.add_routes([web.get("/dashboard",relay.dashboard),web.get("/ws",relay.ws),
                            web.post("/priority-zero",relay.priority)])
            relay_runner=web.AppRunner(app);await relay_runner.setup()
            await web.TCPSite(relay_runner,"127.0.0.1",rp).start()
            h=PriorityCases(lab,relay,f"http://127.0.0.1:{rp}",browser)
            for avoid in (False,True):
                results.append(await h.healthy(variant,avoid))
                results.append(await h.active_gate(variant,avoid))
                policies=("fast","late","lane_lost","fifo_lost","both_lost","blackout") if variant=="dual" else ("fifo",)
                for policy in policies:
                    try:
                        results.append(await h.first_press(variant,avoid,policy))
                    except Exception:
                        (OUT/"failure.json").write_text(json.dumps(dict(variant=variant,avoid=avoid,policy=policy,
                          simulator=list(lab.lease_trace),relay=relay.events),indent=2),encoding="utf-8")
                        raise
                if variant=="dual":
                    results.append(await h.active_blackout(avoid))
                    results.append(await h.many_holds(avoid))
                    results.append(await h.delayed_duplicate(avoid))
            if variant=="dual":
                results.append(await raw_owner(lab,api,url))
    finally:
        if relay_runner:await relay_runner.cleanup()
        await runner.cleanup()
    return dict(variant=variant,ports=[rp,sp],cases=results,native_source_sha256=lab.source_hash)


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    results=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        try:
            for variant in ("baseline","ttl","dual"):
                results.append(await run_variant(browser,variant))
                (OUT/"summary.json").write_text(json.dumps(dict(base="e0e1ca6",
                    model="real browser + separate HTTP zero-only lane vs gated WS FIFO + native host ticker",
                    variants=results),indent=2),encoding="utf-8")
        finally:
            await browser.close()
    print("DONE",sum(len(v["cases"]) for v in results),"cases",OUT,flush=True)


if __name__=="__main__":
    asyncio.run(main())
