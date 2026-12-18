"""Rolling server-grant evaluation. Reuses earlier seeded sweep and zero lane.
Only loopback, host native fixture, synthetic SPI ACK.
"""
import asyncio
import json
from pathlib import Path
import random
import sys

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from playwright.async_api import async_playwright
from rolling_fixture import RollingLab, make_rolling_app
import freshness_sweep as sweep
import priority_browser as priority
from priority_browser import PriorityRelay, PriorityCases
from replay_review import now
from run_browser import choose_ports,wait_until

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"build/lease_lab/rolling_grants"


class RollingRelay(PriorityRelay):
    def set_profile(self,profile,seed):
        super().set_profile(profile,seed)
        self.zero_rng=random.Random(seed ^ 0xA7)

    def down_eligible(self,obj):
        return "rolling_grant" in obj or super().down_eligible(obj)

    async def priority(self,request):
        # Shared seeded profile for both logical channels; not independence
        # of RF. Zero loss here is application-message deletion.
        if self.profile:
            lo,hi=self.profile["up"]
            await asyncio.sleep(self.zero_rng.randint(lo,hi)/1000)
            if self.zero_rng.random()<self.profile["loss"]:
                self.record("priority_profile_drop",conn=self.connection)
                return web.json_response({"ok":False},status=503)
        return await super().priority(request)


class RollingCases(PriorityCases):
    async def open(self,avoid):
        await super().open(avoid)
        await self.page.wait_for_function("typeof window.__rollingGrant()?.token==='string'")
        await self.wait_generation()

    async def first(self,avoid,policy):
        await self.open(avoid)
        try:
            await self.pause()
            await self.page.keyboard.down("w")
            await self.queued("drive")
            self.relay.lane("deliver" if policy=="early" else "gate" if policy=="late" else "drop")
            pre=self.state()
            assert self.stopped()
            begin=now()
            await self.page.keyboard.up("w")
            end=now()
            await self.queued("neutral")
            await wait_until(lambda:any(e["event"]=="priority_arrival" for e in self.records()),"zero request")
            if policy=="early":
                await self.wait_lane(kind="neutral")
            if policy in ("both_lost","expired"):
                await self.drop_fifo_zero()
            if policy=="expired":
                await asyncio.sleep(.56)
            f=await self.next_frame(lambda f:f["kind"]=="drive")
            if policy in ("late","both_lost"):
                await wait_until(self.moving,"valid first unseen grant can move",timeout=.21,interval=.005)
                if policy=="late":
                    self.relay.lane("deliver")
                    await self.wait_lane(kind="neutral")
            await asyncio.sleep(.57)
            for raw,q,at in self.relay.queue:
                if policy in ("both_lost","expired") and q["kind"] in ("neutral","stop"):
                    q["drop"]=True
            await self.drain()
            await asyncio.sleep(.1)
            assert self.stopped()
            t=self.timeline(begin,end,pre,now())
            hazard=policy in ("late","both_lost")
            assert t["post_release_power_edge"]==hazard,(policy,t)
            if policy=="both_lost":
                assert self.events("fresh_timeout") and not self.events("priority_zero")
            accepted=[e for e in self.events("fresh_accept") if e["seq"]==f["seq"]]
            if policy=="expired":
                assert not accepted and not self.events("priority_zero")
            if policy=="early":
                assert not accepted
            return await self.save_case("rolling_"+("avoid" if avoid else "plain")+"_first_"+policy,
                avoid=avoid,policy=policy,expected_counterexample=hazard,
                accepted_grant_age_us=(accepted[0]["at_us"]-accepted[0]["issue_us"]) if accepted else None,**t)
        finally:
            await self.close()

    async def common_gate(self,avoid):
        await self.open(avoid)
        try:
            await self.fresh_press()
            await asyncio.sleep(.12)
            await self.pause()
            await self.queued("drive")
            self.relay.lane("gate")
            pre=self.state()
            begin=now()
            await self.page.keyboard.up("w")
            end=now()
            await self.queued("neutral")
            await asyncio.sleep(.62)
            assert self.stopped()
            assert not self.events("priority_zero")
            timeout=self.events("fresh_timeout")[-1]
            self.relay.lane("deliver")
            await self.wait_lane(kind="neutral")
            await self.drain()
            await asyncio.sleep(.12)
            assert self.no_power(timeout["host_us"]) and self.stopped()
            return await self.save_case("rolling_"+("avoid" if avoid else "plain")+"_common_gate",
                avoid=avoid,gate_ms=620,no_replay=True,**self.timeline(begin,end,pre,now()))
        finally:
            await self.close()

    async def ack_loss(self):
        await self.open(True)
        try:
            self.lab.faults["front"]="weak"
            await self.fresh_press()
            await asyncio.sleep(.3)
            assert self.moving()
            old=self.state()["generation"]
            mark=now()
            self.lab.faults["spi"]=True
            await wait_until(lambda:self.state()["generation"]!=old,"ACK lapse")
            await wait_until(lambda:self.state()["pwm"]==[0,0] and not self.state()["driver"],"ACK lapse zero")
            assert any(e["phase"]=="ack_lost" for e in self.events("fresh_native_latch"))
            self.lab.faults["spi"]=False
            await self.wait_generation()
            await asyncio.sleep(.2)
            assert self.stopped()
            await self.page.keyboard.up("w")
            await self.fresh_press()
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"fresh recovery")
            zero=next(e for e in self.lab.lease_trace if e["event"]=="consume_decide" and
                        e["host_us"]>=mark and not e["driver"] and e["pwm"]==[0,0])
            return await self.save_case("rolling_ack_fail_open",weak_allowed=True,no_auto_resume=True,
                                       fault_to_zero_ms=(zero["host_us"]-mark)/1000)
        finally:
            self.lab.faults["spi"]=False
            self.lab.faults["front"]=False
            await self.close()


async def raw(lab,api,url):
    lab.reset_world();lab.obstacles=[]
    async def post(cap,id,kind="neutral"):
        async with api.post(url+"/priority-zero",json=dict(t=kind,cap=cap,zero_id=id),
                            headers={"Origin":url}) as r:
            return await r.json()
    async def send(ws,obj):
        await ws.send_json(obj);return await ws.receive_json()
    async def status(ws):
        return await send(ws,dict(t="status"))
    def drive(s,seq,hold=1):
        return dict(t="drive",fresh="grant",generation=s["generation"],hold_seq=seq,hold_id=hold,
                    grant=s["rolling_grant"]["token"],action="forward",speed=1,avoid=False)
    async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as a:
        await a.receive_json()
        s=await status(a)
        old=s["priority_cap"]
        d=drive(s,1)
        assert (await send(a,d))["ok"]
        assert not (await send(a,d))["ok"]
        # Old grant may not extend its own deadline; newer grant is selected
        # monotonically and old token cannot be relabelled with a larger seq.
        newer=await status(a)
        assert (await send(a,drive(newer,2)))["ok"]
        assert not (await send(a,dict(d,hold_seq=3)))["ok"]
        await wait_until(lambda:lab.state()["left"]>0,"raw drive")
        assert (await post(old,1))["ok"]
        assert not (await send(a,dict(d,hold_seq=4)))["ok"]
        s2=await status(a)
        assert (await send(a,drive(s2,4,2)))["ok"]
        await wait_until(lambda:lab.state()["left"]>0,"new hold")
        assert (await send(a,dict(t="neutral",zero_id=1)))["duplicate"]
        assert lab.state()["left"]>0
        assert (await post(old,2))["ok"]
        assert lab.state()["left"]==0 # expected distinct late zero false stop
        async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as b:
            await b.receive_json()
            s3=await status(b)
            assert (await a.receive(timeout=3)).type in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.CLOSING)
            assert not (await post(old,3,"stop"))["ok"]
            assert not (await send(b,dict(d,generation=s3["generation"],hold_seq=5)))["ok"]
            assert (await send(b,drive(s3,2)))["ok"]
            await wait_until(lambda:lab.state()["left"]>0,"new owner")
            assert (await send(b,dict(t="mode",mode="ai")))["ok"]
            ga=lab.state()["generation"]
            assert not (await send(b,dict(d,generation=ga,hold_seq=6)))["ok"]
            assert lab.event(7,1,1,900,ga)
            await wait_until(lambda:lab.state()["left"]>0,"AI native")
            assert not (await post(s3["priority_cap"],4))["ok"]
            assert (await post(s3["priority_cap"],5,"stop"))["ok"]
            assert lab.state()["left"]==0
    result=dict(case="raw",duplicate_rejected=True,regressive_grant_rejected=True,
                stale_owner_rejected=True,late_unique_zero_false_stop=True,
                duplicate_zero_preserves_new_hold=True,ai_neutral_rejected=True,ai_stop=True)
    (OUT/"raw.json").write_text(json.dumps(dict(**result,simulator=list(lab.lease_trace)),indent=2),encoding="utf-8")
    return result


async def variant(browser,ttl,status_ms,focused,stream_ms=0,drive_ms=50,coherent=False,
                  seed_offset=0,profiles=None):
    name=f"grant-{ttl}-status-{status_ms}"
    if stream_ms or coherent or seed_offset:
        name+=f"-stream-{stream_ms}-drive-{drive_ms}-coherent-{int(coherent)}-seed-{seed_offset}"
    lab=RollingLab(ttl*1000,stream_ms=stream_ms,coherent=coherent)
    rp,sp=choose_ports(8870,8871)
    runner=web.AppRunner(make_rolling_app(lab,status_ms,drive_ms));await runner.setup()
    relay_runner=None
    measurements=[];cases=[]
    try:
        await web.TCPSite(runner,"127.0.0.1",sp).start()
        url=f"http://127.0.0.1:{sp}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
            relay=RollingRelay(api,url,rp)
            app=web.Application()
            app.add_routes([web.get("/dashboard",relay.dashboard),web.get("/ws",relay.ws),
                            web.post("/priority-zero",relay.priority)])
            relay_runner=web.AppRunner(app);await relay_runner.setup()
            await web.TCPSite(relay_runner,"127.0.0.1",rp).start()
            h=sweep.Sweep(lab,relay,f"http://127.0.0.1:{rp}",browser)
            for avoid in (False,True):
                for profile in profiles or sweep.PROFILES:
                    measurements.append(await h.profile_case(name,avoid,profile))
            if focused:
                h=RollingCases(lab,relay,f"http://127.0.0.1:{rp}",browser)
                for avoid in (False,True):
                    for policy in ("early","late","both_lost","expired"):
                        cases.append(await h.first(avoid,policy))
                    cases.append(await h.common_gate(avoid))
                    cases.append(await h.active_blackout(avoid))
                    cases.append(await h.delayed_duplicate(avoid))
                    # Existing many-holds assertion requires no fresh_accept
                    # before fresh press and identical priority zero contract.
                    cases.append(await h.many_holds(avoid))
                cases.append(await h.ack_loss())
                if not stream_ms:
                    cases.append(await raw(lab,api,url))
    finally:
        if relay_runner:await relay_runner.cleanup()
        await runner.cleanup()
    return dict(variant=name,ttl_ms=ttl,status_ms=status_ms,stream_ms=stream_ms,
                drive_ms=drive_ms,coherent=coherent,seed_offset=seed_offset,measurements=measurements,
                cases=cases,ports=[rp,sp],native_source_sha256=lab.source_hash)


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    sweep.OUT=OUT
    priority.OUT=OUT
    results=[]
    configs=[dict(ttl=200,status_ms=100,focused=True),dict(ttl=200,status_ms=50,focused=False)]
    summary="summary.json"
    if len(sys.argv)>1 and sys.argv[1]=="stream":
        configs=[dict(ttl=200,status_ms=100,stream_ms=35,drive_ms=40,coherent=True,
                      seed_offset=offset,focused=offset==0,profiles=None if offset==0 else ("jitter","stress"))
                 for offset in (0,7919)]
        summary="stream-summary.json"
    elif len(sys.argv)>1:
        configs=[dict(ttl=int(sys.argv[1]),status_ms=int(sys.argv[2]),focused=int(sys.argv[2])==100)]
    original_seeds=dict(sweep.SEEDS)
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        try:
            for config in configs:
                sweep.SEEDS.update({k:v+config.get("seed_offset",0) for k,v in original_seeds.items()})
                results.append(await variant(browser,**config))
                (OUT/summary).write_text(json.dumps(dict(base="ae9a945",variants=results,
                    profiles=sweep.PROFILES,base_seeds=original_seeds,loss="application message deletion, including grant-bearing replies"),
                    indent=2),encoding="utf-8")
        finally:
            await browser.close()
    print("DONE",[(v["variant"],len(v["measurements"]),len(v["cases"])) for v in results],flush=True)


if __name__=="__main__":
    asyncio.run(main())
