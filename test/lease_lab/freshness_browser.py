"""Loopback browser freshness experiment; actual native Lab, not ESP HTTPD."""
import asyncio
import json
from pathlib import Path
import random
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"build/python_packages"))
from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from playwright.async_api import async_playwright
from freshness_fixture import FreshLab,make_fresh_app
from epoch_browser import Harness
from replay_review import Relay,now
from run_browser import choose_ports,wait_until

OUT=ROOT/"build/lease_lab/freshness"

class FreshRelay(Relay):
    def __init__(self,*args):
        super().__init__(*args)
        self.down_delay=0
        self.delay_ask=0
        self.delay_proof=0
        self.received=[]
        self.profile=None
        self.up_rng=None
        self.down_rng=None

    def set_profile(self,profile,seed):
        """Seeded per-frame delays, with FIFO preserved in both directions.
        Loss is application-frame deletion, not TCP packet loss/retransmit.
        Only positive requests and challenges can be deleted in this profile.
        """
        self.profile=profile
        self.up_rng=random.Random(seed)
        self.down_rng=random.Random(seed ^ 0x5A17)

    def sample(self,lane,eligible):
        if not self.profile:
            return 0,False
        rng=self.up_rng if lane=="up" else self.down_rng
        lo,hi=self.profile[lane]
        delay=rng.randint(lo,hi)*1000
        drop=eligible and rng.random()<self.profile["loss"]
        return delay,drop

    def down_eligible(self,obj):
        return obj["t"]=="fresh_challenge"

    async def ws(self,request):
        if request.remote!="127.0.0.1" or request.headers.get("Origin")!=f"http://127.0.0.1:{self.port}" or self.active:
            raise web.HTTPForbidden()
        self.active=True
        self.connection+=1
        conn=self.connection
        self.queue.clear()
        self.paused=False
        self.permits=0
        browser=web.WebSocketResponse(max_msg_size=512)
        await browser.prepare(request)
        try:
            async with self.session.ws_connect(self.upstream+"/ws",origin=self.upstream,max_msg_size=16384) as vehicle:
                async def receive():
                    async for msg in browser:
                        if msg.type!=WSMsgType.TEXT:
                            continue
                        x=json.loads(msg.data)
                        assert x["t"] in ("drive","neutral","stop","mode","status","clearance","latency","probe_status")
                        self.serial+=1
                        f=dict(conn=conn,id=self.serial,kind=x["t"],fresh=x.get("fresh"),
                               seq=x.get("hold_seq"),generation=x.get("generation"),hold_id=x.get("hold_id"),
                               action=x.get("action"),speed=x.get("speed"),avoid=x.get("avoid"))
                        delay,drop=self.sample("up",x["t"]=="drive" and x.get("speed",0)>0)
                        f.update(delay_us=delay,drop=drop)
                        a=self.record("arrival",**f)
                        self.queue.append((msg.data,f,a["host_us"]))
                        self.received.append((x,f,a["host_us"]))
                        self.wake.set()

                async def forward():
                    while True:
                        if not self.queue or (self.paused and not self.permits):
                            self.wake.clear()
                            await self.wake.wait()
                            continue
                        if self.paused:
                            self.permits-=1
                        raw,f,at=self.queue.popleft()
                        remaining=(at+f["delay_us"]-now())/1000000
                        if remaining>0:
                            await asyncio.sleep(remaining)
                        if f["drop"]:
                            self.record("drop_up",**f,queue_age_us=now()-at)
                            self.record("forwarded",**f)
                            continue
                        delay=self.delay_ask if f["fresh"]=="ask" else self.delay_proof if f["fresh"]=="proof" else 0
                        if delay:
                            await asyncio.sleep(delay)
                        self.record("dispatch",**f,queue_age_us=now()-at)
                        await vehicle.send_str(raw)
                        self.record("forwarded",**f)

                down=asyncio.Queue()
                async def read_replies():
                    async for msg in vehicle:
                        if msg.type!=WSMsgType.TEXT:
                            continue
                        x=json.loads(msg.data)
                        delay,drop=self.sample("down",self.down_eligible(x))
                        self.record("reply",conn=conn,kind=x["t"],seq=x.get("hold_seq"),
                                    generation=x.get("generation"),reason=x.get("reason"),
                                    delay_us=delay,drop=drop)
                        if x["t"]=="fresh_challenge":
                            delay+=int(self.down_delay*1000000)
                        await down.put((msg.data,x,now()+delay,drop))
                    await down.put(None)

                async def replies():
                    while True:
                        item=await down.get()
                        if item is None:
                            return
                        raw,x,due,drop=item
                        remaining=(due-now())/1000000
                        if remaining>0:
                            await asyncio.sleep(remaining)
                        if drop:
                            self.record("drop_down",conn=conn,kind=x["t"],seq=x.get("hold_seq"),
                                        generation=x.get("generation"))
                            continue
                        await browser.send_str(raw)
                        self.record("delivered_reply",conn=conn,kind=x["t"],seq=x.get("hold_seq"),
                                    generation=x.get("generation"))
                tasks=[asyncio.create_task(fn()) for fn in (receive,forward,read_replies,replies)]
                try:
                    done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                    for t in done:
                        t.result()
                finally:
                    for t in tasks:t.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
        finally:
            self.active=False
            self.queue.clear()
            await browser.close()
        return browser

class Cases(Harness):
    async def wait_generation(self):
        async def caught_up():
            observed=await self.page.evaluate("window.__epochTest.status()?.generation")
            return observed == self.state()["generation"]
        await wait_until(caught_up,"browser catches current generation",timeout=5)

    async def fresh_press(self):
        await self.wait_generation()
        mark=now()
        await self.page.keyboard.down("w")
        await wait_until(self.moving,"fresh press")
        return (now()-mark)/1000

    def proof_count(self):
        return len(self.events("fresh_consume"))

    async def finish_case(self,name,**fields):
        assert not self.errors,self.errors
        assert self.lab.trace_dropped==0
        trace=[e for e in self.relay.events if e.get("conn")==self.relay.connection]
        arrivals=[e["id"] for e in trace if e["event"]=="arrival"]
        dispatch=[e["id"] for e in trace if e["event"]=="dispatch"]
        assert dispatch==arrivals[:len(dispatch)]
        data=dict(case=name,**fields,browser=await self.page.evaluate("window.__review()"),
                  relay=trace,simulator=list(self.lab.lease_trace),
                  native_source_sha256=self.lab.source_hash)
        (OUT/(name+".json")).write_text(json.dumps(data,indent=2),encoding="utf-8")
        print("PASS",name,json.dumps(fields),flush=True)
        return dict(case=name,**fields)

    async def healthy(self,avoid):
        await self.open(avoid)
        try:
            latency=await self.fresh_press()
            old=self.state()["generation"]
            await self.page.keyboard.down("a")
            await wait_until(lambda:self.lab.state()["action"]=="forward_left","steer left")
            await self.page.keyboard.up("a")
            await wait_until(lambda:self.lab.state()["action"]=="forward","steer release")
            await asyncio.sleep(6)
            assert self.moving() and self.state()["generation"]==old
            receipts=self.events("fresh_consume")
            gaps=[b["rx_us"]-a["rx_us"] for a,b in zip(receipts,receipts[1:])]
            assert len(receipts)>20
            mark=now()
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"release")
            release_ms=(now()-mark)/1000
            await self.wait_generation()
            lat2=await self.fresh_press()
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"second release")
            return await self.finish_case("healthy_avoid" if avoid else "healthy_plain",
                 press_to_ack_ms=latency,second_press_to_ack_ms=lat2,release_to_zero_ack_ms=release_ms,
                 accepted_proofs=len(receipts),max_rx_gap_us=max(gaps))
        finally:
            await self.close()

    async def unseen(self,avoid):
        await self.open(avoid)
        try:
            await self.pause()
            await self.page.keyboard.down("w")
            await self.queued("drive")
            await self.page.keyboard.up("w")
            await self.queued("neutral")
            await asyncio.sleep(.56)
            mark=now()
            await self.drain()
            await asyncio.sleep(.2)
            assert self.stopped() and self.no_power(mark)
            assert not self.events("fresh_accept")
            await self.wait_generation()
            await self.fresh_press()
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"fresh release")
            return await self.finish_case("unseen_avoid" if avoid else "unseen_plain",no_replay=True)
        finally:
            await self.close()

    async def proof_delay(self,avoid,delay_ms):
        await self.open(avoid)
        try:
            # Open FIFO long enough to receive a challenge, then hold its proof.
            await self.pause()
            await self.page.keyboard.down("w")
            await self.queued("drive")
            first=await self.step("drive")
            assert first["fresh"]=="ask"
            await wait_until(lambda:any(f["fresh"]=="proof" for _,f,_ in self.relay.queue),"queued proof")
            release_begin=now()
            await self.page.keyboard.up("w")
            release=now()
            await self.queued("neutral")
            await asyncio.sleep(delay_ms/1000)
            # Forward until the proof; keep neutral behind it to expose the
            # indistinguishable two-world window. Observe actual native output.
            proof=None
            while self.relay.queue:
                f=await self.relay.step()
                if f["fresh"]=="proof":
                    proof=f
                    break
            assert proof
            dispatch=next(e for e in self.relay.events if e["event"]=="dispatch" and e["id"]==proof["id"])
            issue=next(e for e in self.events("fresh_issue") if e["seq"]==proof["seq"])
            ttl_age=self.lab.clock()-issue["issue_us"]
            # No subsequent proof or zero until cutoff; native ACK is observed.
            await asyncio.sleep(.60 if not avoid else .36)
            assert self.stopped()
            powered=[e for e in self.lab.lease_trace if e["event"]=="consume_decide" and
                     e["host_us"]>=release and e["driver"] and any(e["pwm"])]
            accepts=[e for e in self.events("fresh_accept") if e["seq"]==proof["seq"]]
            # Actual token age at dispatch, not configured sleep, determines
            # the outcome; browser/host scheduling jitter is measurable.
            reject_after_ttl=delay_ms>self.lab.ttl_us/1000
            if reject_after_ttl:
                assert not accepts,(delay_ms,ttl_age,accepts)
            if delay_ms==0 and self.lab.ttl_us>=150000:
                assert accepts,(delay_ms,ttl_age,accepts)
            assert bool(powered)==bool(accepts)
            zero=next((e for e in self.lab.lease_trace if powered and e["event"]=="consume_decide" and
                       e["host_us"]>powered[-1]["host_us"] and not e["driver"] and e["pwm"]==[0,0]),None)
            if powered:
                assert zero is not None
                assert zero["tick_us"]-issue["output_deadline_us"]<100000
                assert zero["tick_us"]>=issue["output_deadline_us"]-30000
            ack_zero=next((e for e in self.lab.lease_trace if zero and e["event"]=="consume_decide" and
                       e["host_us"]>=zero["host_us"] and e["ack"]==[0,0]),None)
            await self.drain()
            assert self.stopped()
            return await self.finish_case(f"proof_{'avoid' if avoid else 'plain'}_{delay_ms}",
                delay_ms=delay_ms,queue_age_us=dispatch["queue_age_us"],challenge_age_sample_us=ttl_age,
                accepted=bool(accepts),movement_after_release=bool(powered),
                release_to_zero_ms=(zero["host_us"]-release)/1000 if zero else 0,
                release_to_zero_upper_ms=(zero["host_us"]-release_begin)/1000 if zero else 0,
                release_to_zero_ack_upper_ms=(ack_zero["host_us"]-release_begin)/1000 if ack_zero else None,
                release_begin_host_us=release_begin,release_end_host_us=release,
                issue_us=issue["issue_us"],output_deadline_us=issue["output_deadline_us"],
                accepted_at_us=accepts[0]["at_us"] if accepts else None,
                zero_tick_us=zero["tick_us"] if zero else None)
        finally:
            await self.close()

    async def nonce_delay(self,avoid):
        await self.open(avoid)
        try:
            self.relay.down_delay=.24
            await self.page.keyboard.down("w")
            await asyncio.sleep(.32)
            await self.page.keyboard.up("w")
            release=now()
            self.relay.down_delay=0
            await asyncio.sleep(.5)
            assert self.stopped() and not self.events("fresh_accept")
            return await self.finish_case("delayed_nonce_"+("avoid" if avoid else "plain"),
                                         no_replay=True,release_host_us=release)
        finally:
            self.relay.down_delay=0
            await self.close()

    async def many_presses(self,avoid):
        await self.open(avoid)
        try:
            await self.pause()
            for i in range(3):
                await self.page.keyboard.down("w")
                await self.queued("drive",i+1)
                await self.page.keyboard.up("w")
                await self.queued("neutral",i+1)
            # No command yet reached server. Release all three before drain.
            mark=now()
            await asyncio.sleep(.56)
            await self.drain()
            await asyncio.sleep(.2)
            assert self.stopped() and self.no_power(mark)
            assert not self.events("fresh_accept")
            await self.wait_generation()
            latency=await self.fresh_press()
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"fresh after queued cycles")
            return await self.finish_case("many_presses_"+("avoid" if avoid else "plain"),
                queued_cycles=3,no_replay=True,fresh_press_to_ack_ms=latency)
        finally:
            await self.close()

    async def ack_and_fail_open(self):
        await self.open(True)
        try:
            self.lab.faults["front"]="weak"
            await self.fresh_press()
            await asyncio.sleep(.35)
            assert self.moving(),"fail-open weak front altered"
            old=self.state()["generation"]
            mark=now()
            self.lab.faults["spi"]=True
            await wait_until(lambda:self.state()["generation"]!=old,"ACK lapse epoch rotation")
            await wait_until(lambda:self.state()["pwm"]==[0,0] and not self.state()["driver"],"ACK lapse zero")
            latches=self.events("fresh_native_latch")
            assert any(e["phase"]=="ack_lost" for e in latches),latches
            self.lab.faults["spi"]=False
            await self.wait_generation()
            await asyncio.sleep(.22)
            assert self.stopped()
            await self.page.keyboard.up("w")
            await self.fresh_press()
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"ACK recovery fresh release")
            first_zero=next(e for e in self.lab.lease_trace if e["event"]=="consume_decide" and
                            e["host_us"]>=mark and not e["driver"] and e["pwm"]==[0,0])
            return await self.finish_case("ack_fail_open",weak_front_allowed=True,
                stale_ack_zero_ms=(first_zero["host_us"]-mark)/1000,no_auto_resume=True)
        finally:
            self.lab.faults["spi"]=False
            self.lab.faults["front"]=False
            await self.close()

    async def frozen(self,avoid):
        await self.open(avoid)
        try:
            await self.fresh_press()
            old=self.state()["generation"]
            # Real Chromium main thread stall. No synthetic server clocks.
            await self.page.evaluate("()=>{let end=performance.now()+620;while(performance.now()<end){}}")
            await wait_until(self.stopped,"browser frozen timeout")
            assert self.state()["generation"]!=old
            await self.wait_generation()
            await asyncio.sleep(.12)
            assert self.stopped()
            await self.page.keyboard.up("w")
            await self.fresh_press()
            await self.page.keyboard.press("Space")
            await wait_until(self.stopped,"STOP")
            await self.page.keyboard.up("w")
            return await self.finish_case("frozen_avoid" if avoid else "frozen_plain",old=old,new=self.state()["generation"])
        finally:
            await self.close()

    async def touch(self):
        await self.open(True)
        try:
            cdp=await self.ctx.new_cdp_session(self.page)
            await cdp.send("Emulation.setTouchEmulationEnabled",{"enabled":True,"maxTouchPoints":5})
            async def point(selector,id):
                b=await self.page.locator(selector).bounding_box()
                return dict(x=b["x"]+b["width"]/2,y=b["y"]+b["height"]/2,id=id)
            f,l,r=[await point("#"+a,i) for i,a in enumerate(("forward","left","right"),1)]
            async def touch(kind,pts):
                await cdp.send("Input.dispatchTouchEvent",{"type":kind,"touchPoints":pts})
            await touch("touchStart",[f])
            await wait_until(self.moving,"touch forward")
            await touch("touchStart",[f,l])
            await wait_until(lambda:self.lab.state()["action"]=="forward_left","touch left")
            await touch("touchStart",[f,l,r])
            await wait_until(lambda:self.lab.state()["action"]=="forward_right","touch right")
            await touch("touchEnd",[l])
            await touch("touchEnd",[r])
            await wait_until(lambda:self.lab.state()["action"]=="forward","touch restored")
            await touch("touchEnd",[])
            await wait_until(self.stopped,"touch zero")
            await cdp.detach()
            return await self.finish_case("multitouch",pass_=True)
        finally:
            await self.close()

async def raw(lab,api,url):
    lab.reset_world()
    lab.obstacles=[]
    async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as ws:
        s=await ws.receive_json()
        g=s["generation"]
        async def send(x):
            await ws.send_json(x)
            return await ws.receive_json()
        def ask(seq,generation=g,avoid=False):
            return dict(t="drive",fresh="ask",generation=generation,hold_id=1,
                        hold_seq=seq,action="forward",speed=1,avoid=avoid)
        def proof(ch):
            return dict(ch,t="drive",fresh="proof")
        async def challenge(seq,gen=g,avoid=False):
            r=await send(ask(seq,gen,avoid))
            assert r["t"]=="fresh_challenge",r
            return r
        c1=await challenge(1)
        c2=await challenge(2)
        assert (await send(proof(c2)))["ok"]
        assert not (await send(proof(c1)))["ok"]
        assert not (await send(proof(c2)))["ok"]
        assert not (await send(ask(1)))["ok"]
        assert not (await send(dict(ask(3),generation=None)))["ok"]
        await wait_until(lambda:lab.state()["left"]>0,"raw moving")
        c3=await challenge(3)
        # Zero arrives before a pending proof; current-owner immediate zero.
        assert (await send(dict(t="neutral")))["ok"]
        assert lab.state()["left"]==0 and not lab.state()["driver"]
        assert not (await send(proof(c3)))["ok"]
        g2=lab.state()["generation"]
        c4=await challenge(4,g2)
        assert (await send(dict(t="stop")))["ok"]
        assert not (await send(proof(c4)))["ok"]
        # Directly create pending proof and advance monotonic fixture time before
        # next consume, no native motion should result from expired mailbox.
        g3=lab.state()["generation"]
        c5=await challenge(5,g3)
        assert lab.command(proof(c5))["ok"]
        assert lab.pending_proof
        lab.pending_proof["expires_us"]=lab.clock()
        lab.guard(consume=True)
        assert not lab.trace_pending and lab.last_input==-1 and lab.state()["left"]==0
        assert (await send(dict(t="mode",mode="ai")))["ok"]
        ga=lab.state()["generation"]
        assert not (await send(ask(6,ga)))["ok"]
        assert lab.event(7,1,1,900,ga)
        await wait_until(lambda:lab.state()["left"]>0,"native AI")
        assert not (await send(dict(t="neutral")))["ok"]
        await asyncio.sleep(.55)
        assert lab.state()["mode"]=="ai" and lab.state()["left"]>0
        assert (await send(dict(t="stop")))["ok"]
        assert lab.state()["left"]==0
        # old socket invalidated, old proof cannot be accepted by new owner.
        g4=lab.state()["generation"]
        c6=await challenge(7,g4)
        async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as other:
            ns=await other.receive_json()
            assert ns["generation"]!=g4
            await other.send_json(proof(c6))
            assert not (await other.receive_json())["ok"]
            assert (await ws.receive(timeout=3)).type in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.CLOSING)
    data=dict(case="raw_order_zero_ai_takeover",duplicate_rejected=True,reordered_rejected=True,
              zero_before_proof=True,stop_before_proof=True,consume_expired=True,ai_preserved=True,
              old_session_rejected=True,simulator=list(lab.lease_trace))
    (OUT/"raw_order_zero_ai_takeover.json").write_text(json.dumps(data,indent=2),encoding="utf-8")
    print("PASS raw_order_zero_ai_takeover",flush=True)
    return {k:v for k,v in data.items() if k!="simulator"}

async def main():
    global OUT
    ttl=int(sys.argv[1]) if len(sys.argv)>1 else 150
    assert 60<=ttl<=200
    OUT=OUT/f"ttl-{ttl}"
    OUT.mkdir(parents=True,exist_ok=True)
    lab=FreshLab(ttl*1000)
    rp,sp=choose_ports(8862,8863)
    server=web.AppRunner(make_fresh_app(lab))
    await server.setup()
    relay_runner=None
    results=[]
    try:
        await web.TCPSite(server,"127.0.0.1",sp).start()
        url=f"http://127.0.0.1:{sp}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
            relay=FreshRelay(api,url,rp)
            app=web.Application()
            app.router.add_get("/dashboard",relay.dashboard)
            app.router.add_get("/ws",relay.ws)
            relay_runner=web.AppRunner(app)
            await relay_runner.setup()
            await web.TCPSite(relay_runner,"127.0.0.1",rp).start()
            async with async_playwright() as p:
                browser=await p.chromium.launch(headless=True)
                try:
                    h=Cases(lab,relay,f"http://127.0.0.1:{rp}",browser)
                    for avoid in (False,True):
                        for fn in (lambda:h.healthy(avoid),lambda:h.unseen(avoid),
                                   lambda:h.proof_delay(avoid,0),lambda:h.proof_delay(avoid,30),
                                   lambda:h.proof_delay(avoid,ttl+70),lambda:h.many_presses(avoid),
                                   lambda:h.frozen(avoid),lambda:h.nonce_delay(avoid)):
                            results.append(await fn())
                    results.append(await h.touch())
                    results.append(await h.ack_and_fail_open())
                except Exception:
                    (OUT/"failure.json").write_text(json.dumps(dict(
                        results=results,simulator=list(lab.lease_trace),relay=relay.events),indent=2),encoding="utf-8")
                    raise
                finally:
                    await browser.close()
            results.append(await raw(lab,api,url))
        summary=dict(commit="84f6d27",ttl_ms=ttl,ports=[rp,sp],cases=results,
                     native_source_sha256=lab.source_hash,model="server-clock nonce + native Control/FrontAvoidance, real browser and loopback FIFO")
        (OUT/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
        print("PASS all",len(results),"cases",OUT,flush=True)
    finally:
        if relay_runner:await relay_runner.cleanup()
        await server.cleanup()

if __name__=="__main__":
    asyncio.run(main())
