"""Real Chromium + FIFO + native vehicle fixture, epoch prototype only."""
import asyncio
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "build/python_packages"))
from aiohttp import ClientSession, ClientTimeout, web, WSMsgType
from playwright.async_api import async_playwright
from epoch_fixture import EpochLab, make_app, simulator
from replay_review import Relay, TRACE, now
from run_browser import choose_ports, wait_until

OUT = ROOT / "build/lease_lab/epoch_browser"


class Harness:
    def __init__(self, lab, relay, url, browser):
        self.lab, self.relay, self.url, self.browser = lab, relay, url, browser

    def state(self):
        s = self.lab.state()
        return dict(generation=s["generation"], mode=s["mode"], reason=s["reason"],
                    phase=s["front_avoidance"], pwm=[s["left"],s["right"]],
                    driver=s["driver"], ack=list(self.lab.output[5:7]))

    def moving(self):
        s = self.state()
        return s if s["driver"] and s["pwm"][0] > 0 and s["ack"][0] > 0 else None

    def stopped(self):
        s = self.state()
        return s if not s["driver"] and s["pwm"] == s["ack"] == [0,0] else None

    def events(self, kind):
        return [e for e in self.lab.lease_trace if e["event"] == kind]

    async def open(self, avoid):
        self.lab.reset_world()
        self.lab.obstacles = []
        self.ctx = await self.browser.new_context(viewport={"width":1200,"height":900})
        await self.ctx.add_init_script(TRACE)
        self.page = await self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        await self.page.goto(self.url + "/dashboard")
        await self.page.locator("#open-cockpit").click()
        await self.page.wait_for_function("!document.querySelector('#forward').disabled")
        await self.page.locator("#cockpit-settings").click()
        toggle = self.page.locator("#cockpit-avoidance")
        if (await toggle.get_attribute("aria-pressed") == "true") != avoid:
            await toggle.click()
        await self.page.locator("#cockpit-speed").evaluate(
            "(e)=>{e.value='1';e.dispatchEvent(new Event('input',{bubbles:true}));e.blur()}")
        await self.page.locator("#settings-close").click()
        await self.page.locator("#forward").focus()
        await self.page.wait_for_function("typeof window.__epochTest === 'object'")

    async def close(self):
        self.relay.resume()
        await self.ctx.close()
        await wait_until(lambda:not self.relay.active,"relay close",timeout=5)

    async def pause(self):
        await wait_until(lambda:not self.relay.queue,"empty FIFO")
        self.relay.pause()

    async def queued(self, kind, count=1):
        return await wait_until(lambda: [f for _,f,_ in self.relay.queue if f["kind"]==kind]
                               if sum(f["kind"]==kind for _,f,_ in self.relay.queue)>=count else None,
                               "queued "+kind)

    async def step(self, target=None):
        while self.relay.queue:
            frame = await self.relay.step()
            await asyncio.sleep(.025)
            if target is None or frame["kind"]==target:
                return frame
        raise AssertionError("FIFO target missing: "+str(target))

    async def drain(self):
        # Bound the snapshot; dashboard STATUS continues producing frames.
        for _ in range(len(self.relay.queue)):
            await self.step()
        self.relay.resume()

    async def browser_epoch(self, generation):
        await self.page.wait_for_function("(g)=>window.__epochTest.status()?.generation===g",arg=generation)

    async def timeout(self, generation, avoid):
        expired = await wait_until(lambda: next((e for e in self.events("epoch_timeout")
                                     if e["old_generation"]==generation),None),"epoch timeout")
        assert expired["deadline_us"]-expired["last_rx_us"] == (250000 if avoid else 500000), expired
        assert 0 <= expired["at_us"]-expired["deadline_us"] < 100000, expired
        assert expired["generation"] != generation
        await wait_until(self.stopped,"timeout zero PWM/ACK")
        return expired

    def no_power(self, start, end=None):
        return not any(e["event"]=="consume_decide" and e["host_us"]>=start and
                       (end is None or e["host_us"]<end) and (e["driver"] or any(e["pwm"]))
                       for e in self.lab.lease_trace)

    async def save(self, name, **summary):
        assert not self.errors,self.errors
        assert self.lab.trace_dropped == 0
        client = await self.page.evaluate("window.__review()")
        trace = [e for e in self.relay.events if e.get("conn")==self.relay.connection]
        arrivals = [e["id"] for e in trace if e["event"]=="arrival"]
        dispatch = [e["id"] for e in trace if e["event"]=="dispatch"]
        assert dispatch == arrivals[:len(dispatch)], (arrivals,dispatch)
        assert not any(e["event"]=="error" for e in trace)
        data = dict(case=name, **summary, browser=client, relay=trace,
                    simulator=list(self.lab.lease_trace), native_source_sha256=self.lab.source_hash)
        (OUT/(name+".json")).write_text(json.dumps(data,indent=2),encoding="utf-8")
        print("PASS",name,json.dumps(summary),flush=True)
        return dict(case=name,**summary)

    async def backlog(self, avoid):
        await self.open(avoid)
        try:
            await self.page.keyboard.down("w")
            initial = await wait_until(self.moving,"healthy start")
            old = initial["generation"]
            await asyncio.sleep(.8)
            assert self.moving() and self.state()["generation"]==old
            await self.pause()
            await self.queued("drive")
            await self.page.keyboard.up("w")
            await self.queued("neutral")
            await self.page.keyboard.down("w")
            await self.queued("drive",2)
            await self.page.keyboard.up("w")
            await self.queued("neutral",2)
            queued = [f.copy() for _,f,_ in self.relay.queue]
            old_drives = [f for f in queued if f["kind"]=="drive"]
            assert len(old_drives)>=2 and all(f["generation"]==old for f in old_drives)
            expired = await self.timeout(old,avoid)
            new = expired["generation"]
            await self.drain()
            await self.browser_epoch(new)
            await asyncio.sleep(.15)
            assert self.stopped() and self.no_power(expired["host_us"])
            rejects = self.events("epoch_reject")
            assert all(any(r["seq"]==f["seq"] and r["kind"]=="drive" for r in rejects)
                       for f in old_drives), (old_drives,rejects)
            assert sum(r["request_generation"]==old for r in self.events("epoch_zero"))>=2
            # Stale nonzero frames cannot renew or interrupt a fresh press.
            await self.page.keyboard.down("w")
            fresh = await wait_until(self.moving,"new epoch physical press")
            assert fresh["generation"]==new
            mark = now()
            for obj in (dict(t="drive",action="forward",speed=1,avoid=avoid,generation=old,hold_seq=9001),
                        dict(t="drive",action="forward",speed=1,avoid=avoid,hold_seq=9002)):
                assert await self.page.evaluate("(obj)=>window.__epochTest.send(obj)",obj)
            await wait_until(lambda:sum(r["host_us"]>=mark for r in self.events("epoch_reject"))>=2,
                             "old/missing generation rejected")
            await asyncio.sleep(.18)
            assert self.moving() and self.state()["generation"]==new
            assert not any(e["event"]=="consume_decide" and e["host_us"]>=mark and
                           (not e["driver"] or not any(e["pwm"])) for e in self.lab.lease_trace)
            assert not any(e["event"]=="epoch_renew" and e.get("seq") in (9001,9002)
                           for e in self.lab.lease_trace)
            # Delayed zero from the CURRENT owner must still win at receipt.
            # A genuinely held current-generation input may issue new heartbeats.
            mark = now()
            assert await self.page.evaluate("(g)=>window.__epochTest.send({t:'neutral',generation:g})",old)
            zero = await wait_until(lambda:next((e for e in self.events("epoch_zero")
                         if e["host_us"]>=mark and e["request_generation"]==old),None),"old neutral immediate zero")
            assert zero["pwm"]==[0,0] and not zero["driver"]
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"fresh release")
            return await self.save("backlog_avoid" if avoid else "backlog_plain",
                old=old,new=new,queued_drives=len(old_drives),old_neutrals_accepted=2,
                expiry_age_us=expired["at_us"]-expired["last_rx_us"],
                late_neutral_immediate_zero=True,missing_generation_drive_rejected=True)
        finally:
            await self.close()

    async def held_and_status_race(self):
        await self.open(False)
        try:
            await self.page.keyboard.down("w")
            old = (await wait_until(self.moving,"live hold"))["generation"]
            old_status = await self.page.evaluate("window.__epochTest.status()")
            await self.pause()
            await self.queued("drive")
            expired = await self.timeout(old,False)
            new = expired["generation"]
            await self.drain()
            await self.browser_epoch(new)
            await asyncio.sleep(.18)
            # W physically remains down; a new steering key must not re-arm it.
            await self.page.keyboard.down("a")
            await asyncio.sleep(.12)
            await self.page.keyboard.up("a")
            assert self.stopped() and self.no_power(expired["host_us"])
            client = await self.page.evaluate("window.__review()")
            assert not any(e["event"]=="send" and e["kind"]=="drive" and e["generation"]==new
                           for e in client["events"])
            await self.page.keyboard.up("w")
            await self.page.keyboard.down("w")
            await wait_until(self.moving,"fresh after physical release")
            # Explicitly simulate regressive STATUS delivery (not natural TCP FIFO).
            await self.page.evaluate("(s)=>window.__epochTest.injectStatus(s)",old_status)
            assert await self.page.evaluate("window.__epochTest.status().generation")==new
            await asyncio.sleep(.15)
            assert self.moving()
            await self.page.keyboard.press("Space")
            await wait_until(self.stopped,"STOP")
            stopped_generation=self.state()["generation"]
            assert stopped_generation!=new
            await self.browser_epoch(stopped_generation)
            await asyncio.sleep(.13)
            assert self.stopped()
            await self.page.keyboard.up("w")
            await self.page.keyboard.down("w")
            await wait_until(self.moving,"fresh after STOP")
            # Reload with W held; inherited physical key requires keyup.
            before_reload=self.state()["generation"]
            await self.page.reload()
            await self.page.locator("#open-cockpit").click()
            await self.page.wait_for_function("!document.querySelector('#forward').disabled")
            await wait_until(lambda:self.state()["generation"]!=before_reload,"takeover generation")
            await wait_until(self.stopped,"reload stop")
            await asyncio.sleep(.2)
            assert self.stopped()
            await self.page.keyboard.up("w")
            await self.page.keyboard.down("w")
            await wait_until(self.moving,"fresh after reconnect")
            await self.page.keyboard.up("w")
            await wait_until(self.stopped,"reconnect release")
            return await self.save("held_status_stop_reconnect", old=old,new=new,
                held_not_restamped=True,regressive_status_ignored=True,
                stop_generation=stopped_generation,reconnect_generation=self.state()["generation"])
        finally:
            await self.close()

    async def counterexample(self, initial):
        await self.open(False)
        try:
            if not initial:
                await self.page.keyboard.down("w")
                await wait_until(self.moving,"pre-timeout live hold")
            generation=self.state()["generation"]
            await self.pause()
            previous_deadline=self.lab.deadline_us
            if initial:
                await self.page.keyboard.down("w")
            await self.queued("drive")
            await self.page.keyboard.up("w")
            await self.queued("neutral")
            # Initial drive has no receiver-side lease yet. A previously
            # active hold gets a short delay that still arrives before cutoff.
            await asyncio.sleep(.56 if initial else .08)
            if initial:
                assert self.stopped()
            else:
                assert self.moving()
            f=await self.step("drive")
            assert f["generation"]==generation
            dispatch=next(e for e in self.relay.events if e["event"]=="dispatch" and e["id"]==f["id"])
            if initial:
                assert previous_deadline is None and dispatch["queue_age_us"]>=500000
            else:
                assert previous_deadline is not None
            await wait_until(self.moving,"same-epoch stale physical press accepted")
            assert self.state()["generation"]==generation
            # In the pre-timeout case the queued old frame renews the lease.
            renewal=next(e for e in reversed(self.events("epoch_renew")) if e["seq"]==f["seq"])
            if not initial:
                assert renewal["rx_us"]<previous_deadline<renewal["deadline_us"],renewal
            await self.drain()
            await wait_until(self.stopped,"FIFO neutral")
            return await self.save("limit_initial_delayed_press" if initial else "limit_before_timeout",
                                   expected_counterexample=True,generation=generation,
                                   accepted_seq=f["seq"],queue_age_us=dispatch["queue_age_us"],
                                   previous_deadline_us=previous_deadline,
                                   renewed_deadline_us=renewal["deadline_us"])
        finally:
            await self.close()

    async def pointer_gate(self):
        await self.open(True)
        try:
            box=await self.page.locator("#forward").bounding_box()
            assert box
            await self.page.mouse.move(box["x"]+box["width"]/2,box["y"]+box["height"]/2)
            await self.page.mouse.down()
            old=(await wait_until(self.moving,"pointer hold"))["generation"]
            await self.pause()
            await self.queued("drive")
            expired=await self.timeout(old,True)
            new=expired["generation"]
            await self.drain()
            await self.browser_epoch(new)
            await self.page.keyboard.down("a")
            await asyncio.sleep(.13)
            await self.page.keyboard.up("a")
            assert self.stopped() and self.no_power(expired["host_us"])
            client=await self.page.evaluate("window.__review()")
            assert not any(e["event"]=="send" and e["kind"]=="drive" and e["generation"]==new
                           for e in client["events"])
            await self.page.mouse.up()
            await self.page.mouse.down()
            await wait_until(self.moving,"fresh pointer after release")
            await self.page.mouse.up()
            await wait_until(self.stopped,"fresh pointer release")
            return await self.save("pointer_epoch_gate",old=old,new=new,
                                   old_pointer_not_restamped=True,other_input_blocked=True)
        finally:
            await self.close()


async def raw_cases(lab, api, url):
    lab.reset_world()
    lab.obstacles=[]
    async def status(ws):
        await ws.send_json({"t":"status"})
        return await ws.receive_json()
    async def send(ws, obj):
        await ws.send_json(obj)
        return await ws.receive_json()
    async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as a:
        first=await a.receive_json()
        g=first["generation"]
        drive=dict(t="drive",action="forward",speed=1,avoid=False,generation=g,hold_seq=801)
        assert (await send(a,drive))["ok"]
        await wait_until(lambda:lab.state()["left"]>0,"raw old owner moving")
        async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as b:
            second=await b.receive_json()
            g2=second["generation"]
            assert g2!=g and second["left"]==0
            closed=await a.receive(timeout=3)
            assert closed.type in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.CLOSING),closed
            assert not (await send(b,drive))["ok"]
            assert not (await send(b,{k:v for k,v in drive.items() if k!="generation"}))["ok"]
            assert (await send(b,dict(t="mode",mode="ai")))["ok"]
            ai=await status(b)
            assert ai["mode"]=="ai" and ai["generation"]!=g2
            assert not (await send(b,{**drive,"generation":ai["generation"]}))["ok"]
            # Exercise native AI itself; Manual timeout must not affect AI.
            assert lab.event(7,1,1,1000,ai["generation"])
            await wait_until(lambda:lab.state()["left"]>0,"native AI moves")
            assert not (await send(b,dict(t="neutral",generation=g2)))["ok"]
            assert not (await send(b,dict(t="neutral",generation=ai["generation"])))["ok"]
            await asyncio.sleep(.56)
            assert lab.state()["mode"]=="ai" and lab.state()["left"]>0
            assert (await send(b,dict(t="stop")))["ok"]
            after=await status(b)
            assert after["mode"]=="manual" and after["left"]==0 and after["generation"]!=ai["generation"]
            # Force the native generation transition after enqueue and before
            # ticker's consume. Bypass the normal event() pending clear ONLY
            # to exercise the consume-side guard in this synthetic race.
            race_g=after["generation"]
            assert lab.command({**drive,"generation":race_g,"hold_seq":803})["ok"]
            assert any(p["seq"]==803 for p in lab.trace_pending)
            simulator.Native.event(lab,3,2)
            await wait_until(lambda:any(e["event"]=="epoch_consume_reject" and 803 in e["pending"]
                                        for e in lab.lease_trace),"consume-side rejection")
            assert not any(e["event"]=="consume_decide" and any(p["seq"]==803 for p in e["batch"])
                           for e in lab.lease_trace)
            assert lab.state()["left"]==0
            # Current-generation new command after the transition works.
            finalg=lab.state()["generation"]
            assert (await send(b,{**drive,"generation":finalg,"hold_seq":804}))["ok"]
            await wait_until(lambda:lab.state()["left"]>0,"fresh after consume race")
            assert (await send(b,dict(t="neutral")))["ok"]
            assert lab.state()["left"]==0 and not lab.state()["driver"]
            assert (await send(b,{**drive,"generation":finalg,"hold_seq":805}))["ok"]
            await wait_until(lambda:lab.state()["left"]>0,"fresh after missing-gen neutral")
            assert (await send(b,dict(t="drive",speed=0,generation=g)))["ok"]
            assert lab.state()["left"]==0 and not lab.state()["driver"]
    result=dict(case="owner_mode_pending_race",old=g,takeover=g2,ai=ai["generation"],
                stopped=after["generation"],after_race=finalg,old_socket_closed=True,
                native_ai_preserved=True,consume_reject=True)
    (OUT/"owner_mode_pending_race.json").write_text(json.dumps(dict(**result,
        simulator=list(lab.lease_trace)),indent=2),encoding="utf-8")
    print("PASS",result,flush=True)
    return result


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    relay_port,sim_port=choose_ports(8856,8857)
    lab=EpochLab()
    vehicle=web.AppRunner(make_app(lab))
    await vehicle.setup()
    relay_runner=None
    results=[]
    try:
        await web.TCPSite(vehicle,"127.0.0.1",sim_port).start()
        url=f"http://127.0.0.1:{sim_port}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
            relay=Relay(api,url,relay_port)
            app=web.Application()
            app.router.add_get("/dashboard",relay.dashboard)
            app.router.add_get("/ws",relay.ws)
            relay_runner=web.AppRunner(app)
            await relay_runner.setup()
            await web.TCPSite(relay_runner,"127.0.0.1",relay_port).start()
            async with async_playwright() as p:
                browser=await p.chromium.launch(headless=True)
                try:
                    h=Harness(lab,relay,f"http://127.0.0.1:{relay_port}",browser)
                    for fn in (lambda:h.backlog(False),lambda:h.backlog(True),
                               h.held_and_status_race,h.pointer_gate,lambda:h.counterexample(False),
                               lambda:h.counterexample(True)):
                        try:
                            results.append(await fn())
                        except Exception:
                            (OUT/"failure.json").write_text(json.dumps(dict(
                                simulator=list(lab.lease_trace),relay=relay.events),indent=2),encoding="utf-8")
                            raise
                finally:
                    await browser.close()
            results.append(await raw_cases(lab,api,url))
        summary=dict(commit="990373d",ports=[relay_port,sim_port],cases=results,
            model="test-only receive-time deadline guard + native Control.stop; existing vehicle ticker; real Chromium/FIFO; no ESP-IDF Runtime/HTTPD",
            limits=["Before timeout, same-generation delayed frames can renew the lease.",
                    "Initial delayed press has no receiver-side deadline yet.",
                    "Current-owner delayed neutral/zero must still stop immediately even if old or missing generation; availability tradeoff. Current physical hold can send new valid heartbeats.",
                    "Regressive STATUS injection is deliberate reordering, not normal TCP.",
                    "Initial stale STATUS may cause a missed press; server guard rejects old generation.",
                    "Host model uses millisecond timestamps and synthetic ACK; no RF/ESP scheduling evidence."])
        (OUT/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
        print("PASS all epoch prototype cases; artifacts",OUT,flush=True)
    finally:
        if relay_runner:
            await relay_runner.cleanup()
        await vehicle.cleanup()


if __name__=="__main__":
    asyncio.run(main())
