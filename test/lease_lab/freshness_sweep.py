"""Paired, seeded loopback measurements. Baseline is unmodified vehicle Lab/HTML.
Transit delay preserves FIFO; loss is synthetic application-frame deletion.
All reported times are host or fixture clock, not physical stopping distance.
"""
import asyncio
import json
from pathlib import Path
import statistics
import sys
from collections import Counter

from aiohttp import ClientSession, ClientTimeout, web
from playwright.async_api import async_playwright
from freshness_fixture import FreshLab, make_fresh_app, Lab, simulator, context, snapshot
from freshness_browser import FreshRelay, Cases
from replay_review import now
from run_browser import choose_ports, wait_until

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build/lease_lab/freshness/sweep"
PROFILES = {
    "clean": dict(up=(0,0),down=(0,0),loss=0),
    "jitter": dict(up=(10,30),down=(10,30),loss=.05),
    "stress": dict(up=(35,75),down=(35,75),loss=.10),
}
SEEDS = {"clean":1612,"jitter":20261216,"stress":20261217}


def baseline_app(lab):
    app=web.Application(client_max_size=8192)
    app["native"]=lab
    app.cleanup_ctx.append(context)
    html=(ROOT/"esp/motion/web/index.html").read_text(encoding="utf-8")
    # Read-only test hook, no change to input, send, status or motor logic.
    assert html.count("function stale() {")==1
    html=html.replace("function stale() {",
                      "window.__epochTest={status:()=>status}; function stale() {")
    async def dashboard(request):
        assert request.remote=="127.0.0.1"
        return web.Response(text=html,content_type="text/html")
    app.add_routes([web.get("/dashboard",dashboard),web.get("/ws",simulator.websocket),
                    web.get("/api/state",snapshot)])
    return app


def is_powered(e):
    return e["driver"] and any(e["pwm"])


def positive_ack(e):
    return is_powered(e) and e["ack_valid"] and any(e["ack"])


def qstats(values):
    return dict(n=len(values),min_ms=min(values,default=None),
                median_ms=statistics.median(values) if values else None,
                max_ms=max(values,default=None))


class Sweep(Cases):
    def native_edges(self,start,end):
        return [e for e in self.lab.lease_trace if e["event"]=="consume_decide"
                and start<=e["host_us"]<=end]

    async def attempt(self,duration,steer=False):
        await self.wait_generation()
        await self.page.wait_for_function("!document.querySelector('#forward').disabled")
        g=self.state()["generation"]
        start=now()
        await self.page.keyboard.down("w")
        down_end=now()
        if steer:
            await asyncio.sleep(.4)
            await self.page.keyboard.down("a")
            await asyncio.sleep(.25)
            await self.page.keyboard.up("a")
            await asyncio.sleep(.25)
            await self.page.keyboard.down("d")
            await asyncio.sleep(.25)
            await self.page.keyboard.up("d")
        await asyncio.sleep(max(0,duration-(now()-start)/1e6))
        pre=self.state()
        release_begin=now()
        await self.page.keyboard.up("w")
        release_end=now()
        # Allow bounded profiles + native lease to quiesce. This captures
        # delayed positive edges, not only the first zero.
        await asyncio.sleep(.72)
        end=now()
        assert self.stopped(),self.state()
        edges=self.native_edges(start,end)
        ack=next((e for e in edges if e["host_us"]<release_begin and positive_ack(e)),None)
        after=[e for e in edges if e["host_us"]>=release_end]
        last_power=max((e["host_us"] for e in after if is_powered(e)),default=release_end)
        zero=next((e for e in after if e["host_us"]>=last_power and
                   not e["driver"] and e["pwm"]==[0,0]),None)
        zero_ack=next((e for e in after if zero and e["host_us"]>=zero["host_us"]
                       and e["ack_valid"] and e["ack"]==[0,0]),None)
        was_powered=pre["driver"] and any(pre["pwm"])
        any_after=any(is_powered(e) for e in after)
        if was_powered or any_after:
            assert zero is not None, "Missing final zero edge; cannot report zero latency"
        # Bound timestamps by Playwright call begin/end, no clock subtraction
        # between browser perf.now and server time.
        return dict(generation=g,hold_ms=(release_begin-start)/1000,
                    press_begin_host_us=start,press_end_host_us=down_end,
                    release_begin_host_us=release_begin,release_end_host_us=release_end,
                    first_ack_host_us=ack["host_us"] if ack else None,
                    first_ack_upper_ms=(ack["host_us"]-start)/1000 if ack else None,
                    powered_at_release=was_powered,post_release_power_edge=any_after,
                    late_start_after_release=not was_powered and any_after,
                    zero_upper_ms=(zero["host_us"]-release_begin)/1000 if was_powered or any_after else 0,
                    zero_ack_upper_ms=(zero_ack["host_us"]-release_begin)/1000 if zero_ack and (was_powered or any_after) else
                                      (None if was_powered or any_after else 0),
                    zero_host_us=zero["host_us"] if zero else None,
                    zero_ack_host_us=zero_ack["host_us"] if zero_ack else None,
                    epoch_changed_during_hold=pre["generation"]!=g,
                    end_reason=pre["reason"],stopped_at_end=True)

    async def profile_case(self,variant,avoid,profile):
        self.relay.set_profile(None,0)
        await self.open(avoid)
        try:
            self.relay.set_profile(PROFILES[profile],SEEDS[profile])
            a=await self.attempt(6,steer=True)
            attempts=[a]
            for _ in range(3):
                attempts.append(await self.attempt(.45))
            self.relay.set_profile(None,0)
            await asyncio.sleep(.12)
            trace=[e for e in self.relay.events if e.get("conn")==self.relay.connection]
            native=list(self.lab.lease_trace)
            arrivals=[e for e in trace if e["event"]=="arrival"]
            disposition=[e for e in trace if e["event"] in ("dispatch","drop_up")]
            assert [e["id"] for e in disposition]==[e["id"] for e in arrivals[:len(disposition)]]
            first,last=attempts[0]["press_begin_host_us"],now()
            key=lambda e:(e.get("generation"),e.get("seq"))
            req=[e for e in arrivals if e["kind"]=="drive" and e.get("speed",0)>0 and
                 e["fresh"]!="proof" and first<=e["host_us"]<=last]
            reqkeys={key(e) for e in req}
            proof=[e for e in arrivals if e["fresh"]=="proof" and e["kind"]=="drive"]
            consumed={ (b["generation"],b["seq"]) for e in native if e["event"]=="consume_decide"
                      for b in e["batch"] if b.get("speed",0)>0 } & reqkeys
            missing=len(reqkeys-consumed)
            issued=[e for e in native if e["event"]=="fresh_issue"]
            rejected=Counter(e["reason"] for e in native if e["event"]=="fresh_reject")
            s=dict(variant=variant,avoid=avoid,profile=profile,seed=SEEDS[profile],
                   profile_config=PROFILES[profile],attempts=attempts,
                   requested=len(reqkeys),proof_sent=len(proof),challenge_issued=len(issued),
                   consumed=len(consumed),intent_not_consumed=missing,
                   intent_not_consumed_pct=round(100*missing/max(1,len(reqkeys)),2),
                   drop_up=sum(e["event"]=="drop_up" for e in trace),
                   drop_down=sum(e["event"]=="drop_down" for e in trace),
                   rejects=dict(rejected),
                   missed_presses=sum(x["first_ack_upper_ms"] is None for x in attempts),
                   press_ack=qstats([x["first_ack_upper_ms"] for x in attempts if x["first_ack_upper_ms"] is not None]),
                   release_zero=qstats([x["zero_upper_ms"] for x in attempts]),
                   release_ack=qstats([x["zero_ack_upper_ms"] for x in attempts if x["zero_ack_upper_ms"] is not None]),
                   long_hold_reached_end=bool(a["powered_at_release"] and not a["epoch_changed_during_hold"]),
                   trace_dropped=self.lab.trace_dropped)
            assert not self.errors and not self.lab.trace_dropped
            name=f"{variant}_{'avoid' if avoid else 'plain'}_{profile}"
            (OUT/(name+".json")).write_text(json.dumps(dict(**s,simulator=native,relay=trace,
                  browser=await self.page.evaluate("window.__review()")),indent=2),encoding="utf-8")
            print("MEASURE",name,"requests",s["requested"],"unconsumed",s["intent_not_consumed_pct"],
                  "misses",s["missed_presses"],"press_ack",s["press_ack"],"zero_ack",s["release_ack"],
                  "long_hold",s["long_hold_reached_end"],flush=True)
            return s
        finally:
            self.relay.set_profile(None,0)
            await self.close()

    async def unseen_pair(self,variant,avoid):
        self.relay.set_profile(None,0)
        await self.open(avoid)
        try:
            await self.pause()
            await self.page.keyboard.down("w")
            await self.queued("drive")
            release_begin=now()
            await self.page.keyboard.up("w")
            release_end=now()
            await self.queued("neutral")
            await asyncio.sleep(.56)
            assert self.stopped()
            f=await self.step("drive")
            dispatch=next(e for e in self.relay.events if e["event"]=="dispatch" and e["id"]==f["id"])
            # Keep neutral behind delayed first drive/ask for the same window.
            await asyncio.sleep(.11)
            movement=bool(self.moving())
            assert movement==(variant=="baseline"),(variant,avoid,self.state())
            await self.drain()
            await wait_until(self.stopped,"paired final zero")
            end=now()
            edges=self.native_edges(release_end,end)
            powered=[e for e in edges if is_powered(e)]
            assert bool(powered)==movement
            zero=next((e for e in edges if powered and e["host_us"]>powered[-1]["host_us"]
                       and not e["driver"] and e["pwm"]==[0,0]),None)
            ack=next((e for e in edges if zero and e["host_us"]>=zero["host_us"]
                      and e["ack_valid"] and e["ack"]==[0,0]),None)
            result=dict(variant=variant,avoid=avoid,queue_age_us=dispatch["queue_age_us"],
                        movement_after_release=movement,
                        release_to_zero_upper_ms=(zero["host_us"]-release_begin)/1000 if zero else 0,
                        release_to_ack_upper_ms=(ack["host_us"]-release_begin)/1000 if ack else None,
                        first_power_after_release_ms=(powered[0]["host_us"]-release_begin)/1000 if powered else None)
            name=f"{variant}_{'avoid' if avoid else 'plain'}_unseen"
            (OUT/(name+".json")).write_text(json.dumps(dict(**result,simulator=list(self.lab.lease_trace),
                relay=[e for e in self.relay.events if e.get("conn")==self.relay.connection],
                browser=await self.page.evaluate("window.__review()")),indent=2),encoding="utf-8")
            print("EXPECTED COUNTEREXAMPLE" if movement else "PASS",name,result,flush=True)
            return result
        finally:
            await self.close()


async def run_variant(browser,variant,profiles):
    lab=Lab() if variant=="baseline" else FreshLab(int(variant.split("-")[1])*1000)
    app=baseline_app(lab) if variant=="baseline" else make_fresh_app(lab)
    rp,sp=choose_ports(8864,8865)
    runner=web.AppRunner(app)
    await runner.setup()
    relay_runner=None
    results=[]
    pairs=[]
    try:
        await web.TCPSite(runner,"127.0.0.1",sp).start()
        url=f"http://127.0.0.1:{sp}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
            relay=FreshRelay(api,url,rp)
            relay_app=web.Application()
            relay_app.add_routes([web.get("/dashboard",relay.dashboard),web.get("/ws",relay.ws)])
            relay_runner=web.AppRunner(relay_app)
            await relay_runner.setup()
            await web.TCPSite(relay_runner,"127.0.0.1",rp).start()
            h=Sweep(lab,relay,f"http://127.0.0.1:{rp}",browser)
            for avoid in (False,True):
                for profile in profiles:
                    results.append(await h.profile_case(variant,avoid,profile))
                if variant in ("baseline","ttl-150"):
                    pairs.append(await h.unseen_pair(variant,avoid))
    finally:
        if relay_runner:
            await relay_runner.cleanup()
        await runner.cleanup()
    return dict(variant=variant,ports=[rp,sp],native_source_sha256=lab.source_hash,
                measurements=results,unseen_pairs=pairs)


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    variants=sys.argv[1:] or ["baseline","ttl-100","ttl-150","ttl-200"]
    assert all(v in ("baseline","ttl-100","ttl-150","ttl-200") for v in variants)
    results=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        try:
            for variant in variants:
                results.append(await run_variant(browser,variant,list(PROFILES)))
                (OUT/"summary.json").write_text(json.dumps(dict(base="84f6d27",profiles=PROFILES,
                    seeds=SEEDS,variants=results,loss_model="application-positive-frame loss; not TCP"),indent=2),encoding="utf-8")
        finally:
            await browser.close()
    print("DONE",len(results),"variants",OUT,flush=True)


if __name__=="__main__":
    asyncio.run(main())
