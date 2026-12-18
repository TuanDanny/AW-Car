"""Independent replay review at 990373d. Real browser and two loopback WS hops.
The relay gates FIFO delivery, never changes or synthesizes browser commands.
No ESP HTTPD, hardware, or physical motor execution is claimed.
"""
import asyncio
from collections import deque
import ctypes as ct
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "utils"))
from build_host import compiler
from run_browser import choose_ports, wait_until

TRACE = """(() => {
  const events = [];
  const mark = (event, fields={}) => events.push({event, ms:performance.now(), ...fields});
  window.__review = () => ({events, hold:window.awcarHoldDiagnostics?.()});
  for (const kind of ['keydown','keyup']) window.addEventListener(kind,e=>{
    if(e.code==='KeyW') mark(kind,{trusted:e.isTrusted,repeat:e.repeat,code:e.code});
  },true);
  for (const kind of ['pointerdown','pointerup','pointercancel','blur','pagehide'])
    window.addEventListener(kind,e=>mark(kind,{trusted:e.isTrusted}),true);
  document.addEventListener('visibilitychange',()=>mark('visibility',{hidden:document.hidden}));
  const send=WebSocket.prototype.send;
  WebSocket.prototype.send=function(payload){
    const result=send.call(this,payload);
    const x=JSON.parse(payload);
    mark('send',{kind:x.t,seq:x.hold_seq??null,generation:x.generation??null,
      hold_ms:x.hold_ms??null,action:x.action??null,avoid:x.avoid??null,
      buffered:this.bufferedAmount});
    return result;
  };
})();"""


def now():
    return time.monotonic_ns() // 1000


class Relay:
    def __init__(self, session, upstream, port):
        self.session, self.upstream, self.port = session, upstream, port
        self.events = []
        self.queue = deque()
        self.wake = asyncio.Event()
        self.paused = False
        self.permits = 0
        self.serial = 0
        self.connection = 0
        self.active = False

    def record(self, event, **fields):
        row = dict(event=event, host_us=now(), **fields)
        self.events.append(row)
        return row

    async def dashboard(self, request):
        assert request.remote == "127.0.0.1"
        async with self.session.get(self.upstream + "/dashboard") as response:
            return web.Response(body=await response.read(), content_type="text/html")

    async def ws(self, request):
        if request.remote != "127.0.0.1" or request.headers.get("Origin") != f"http://127.0.0.1:{self.port}" or self.active:
            raise web.HTTPForbidden()
        self.active = True
        self.connection += 1
        conn = self.connection
        self.queue.clear()
        self.paused = False
        self.permits = 0
        browser = web.WebSocketResponse(max_msg_size=512)
        await browser.prepare(request)
        try:
            async with self.session.ws_connect(self.upstream + "/ws", origin=self.upstream, max_msg_size=16384) as vehicle:
                async def receive():
                    async for message in browser:
                        if message.type != WSMsgType.TEXT:
                            continue
                        payload = json.loads(message.data)
                        if payload["t"] not in {"status", "drive", "neutral", "stop", "mode", "clearance", "probe_status", "latency"}:
                            raise AssertionError("unexpected browser command")
                        self.serial += 1
                        fields = dict(conn=conn, id=self.serial, kind=payload["t"],
                                      seq=payload.get("hold_seq"), generation=payload.get("generation"),
                                      action=payload.get("action"), speed=payload.get("speed"),
                                      avoid=payload.get("avoid"), hold_ms=payload.get("hold_ms"))
                        arrival = self.record("arrival", **fields)
                        self.queue.append((message.data, fields, arrival["host_us"]))
                        self.wake.set()

                async def forward():
                    while True:
                        if not self.queue or (self.paused and self.permits == 0):
                            self.wake.clear()
                            await self.wake.wait()
                            continue
                        if self.paused:
                            self.permits -= 1
                        raw, fields, arrived = self.queue.popleft()
                        self.record("dispatch", **fields, arrival_us=arrived, queue_age_us=now()-arrived)
                        await vehicle.send_str(raw)
                        self.record("forwarded", **fields)

                async def replies():
                    async for message in vehicle:
                        if message.type == WSMsgType.TEXT:
                            obj = json.loads(message.data)
                            self.record("reply", conn=conn, kind=obj.get("t"), reason=obj.get("reason"),
                                        generation=obj.get("generation"), phase=obj.get("front_avoidance"))
                            await browser.send_str(message.data)

                tasks = [asyncio.create_task(fn()) for fn in (receive, forward, replies)]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as exc:
            self.record("error", conn=conn, error=repr(exc))
            raise
        finally:
            self.active = False
            self.queue.clear()
            await browser.close()
        return browser

    def pause(self):
        assert not self.queue
        self.paused = True
        self.record("gate_closed", conn=self.connection)

    async def step(self):
        assert self.paused and self.queue
        target = self.queue[0][1]
        self.permits += 1
        self.wake.set()
        await wait_until(lambda: any(e["event"] == "forwarded" and e["id"] == target["id"]
                                     for e in self.events), "FIFO forwarded", timeout=3)
        return target

    def resume(self):
        self.paused = False
        self.wake.set()
        self.record("gate_open", conn=self.connection)


def direct_control():
    """Compare fixture behavior against separate raw Control object, no vehicle fixture."""
    manifest = json.loads((ROOT / "build/host/manifest.json").read_text())
    dll_dir = os.add_dll_directory(str(compiler().parent)) if os.name == "nt" else None
    lib = ct.CDLL(manifest["library"])
    lib.car_create.argtypes = [ct.c_uint]
    lib.car_create.restype = ct.c_void_p
    lib.car_destroy.argtypes = [ct.c_void_p]
    lib.car_event.argtypes = [ct.c_void_p] + [ct.c_uint]*5 + [ct.c_uint64]
    lib.car_event.restype = ct.c_int
    lib.car_state.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_uint, ct.c_uint64]
    ptr = lib.car_create(321)
    trace = []
    def event(kind, ms, a=0, b=0):
        assert lib.car_event(ptr,kind,a,b,0,0,ms)
    def sample(label, ms):
        buf = ct.create_string_buffer(2048)
        lib.car_state(ptr,buf,len(buf),ms)
        s = json.loads(buf.value)
        trace.append(dict(label=label, ms=ms, **s))
        return s
    def tick(ms):
        event(6,ms)
        event(0,ms)
    def drive(ms):
        event(6,ms)
        event(1,ms,1,30)
        tick(ms)
        tick(ms+1)
    try:
        drive(100)
        assert sample("initial",101)["left"] > 0
        tick(600)
        s = sample("timeout",600)
        assert s["reason"] == "manual_timeout" and s["left"] == 0 and s["generation"] == 321
        drive(700)
        assert sample("late_first_drive",701)["left"] > 0
        event(1,750,0,0)
        tick(750)
        s = sample("neutral",750)
        assert s["reason"] == "released" and s["left"] == 0 and s["generation"] == 321
        drive(800)
        assert sample("late_second_drive",801)["left"] > 0
        event(1,850,0,0)
        tick(850)
        drive(900)
        assert sample("fresh_drive",901)["left"] > 0
        assert all(s["generation"] == 321 for s in trace)
        return dict(source_sha256=manifest["source_sha256"], trace=trace)
    finally:
        lib.car_destroy(ptr)
        if dll_dir:
            dll_dir.close()


async def scenario(browser, relay, api, url, relay_url, avoid, output):
    async def get(path):
        async with api.get(url + path) as response:
            response.raise_for_status()
            return await response.json()
    async def state():
        return await get("/api/state")
    async def stopped():
        s = await state()
        return s if s["pwm"] == [0,0] and not s["driver"] and s["ack"] == [0,0] else None
    async def moving():
        s = await state()
        return s if s["pwm"][0] > 0 and s["driver"] and s["ack"][0] > 0 else None
    async def reset():
        async with api.post(url+"/api/settings",json=dict(reset=True,obstacles=[],faults=dict(
            front=False,left=False,right=False,rear=False,spi=False,hold=False,gyro=False))) as response:
            assert (await response.json())["ok"]
    await reset()
    context = await browser.new_context(viewport={"width":1200,"height":900})
    await context.add_init_script(TRACE)
    page = await context.new_page()
    wire = []
    def observe_ws(ws):
        def sent(payload):
            if isinstance(payload,str):
                x = json.loads(payload)
                wire.append(dict(host_us=now(),kind=x["t"],seq=x.get("hold_seq"),
                                 generation=x.get("generation"),hold_ms=x.get("hold_ms")))
        ws.on("framesent",sent)
    page.on("websocket",observe_ws)
    markers = []
    name = "avoid" if avoid else "plain"
    async def mark(label):
        row = dict(label=label, host_us=now(), browser_ms=await page.evaluate("performance.now()"))
        markers.append(row)
        return row
    try:
        await page.goto(relay_url+"/dashboard")
        await page.locator("#open-cockpit").click()
        await page.wait_for_function("!document.querySelector('#forward').disabled")
        await page.locator("#cockpit-settings").click()
        toggle = page.locator("#cockpit-avoidance")
        if (await toggle.get_attribute("aria-pressed") == "true") != avoid:
            await toggle.click()
        await page.locator("#cockpit-speed").evaluate(
            "(e)=>{e.value='1';e.dispatchEvent(new Event('input',{bubbles:true}));e.blur()}")
        await page.locator("#settings-close").click()
        await page.locator("#forward").focus()
        await mark("first_down")
        await page.keyboard.down("w")
        initial = await wait_until(moving,"healthy initial hold")
        await asyncio.sleep(.08)
        # Pause only after a live positive control; both releases precede any drain.
        await wait_until(lambda: not relay.queue,"empty live FIFO")
        relay.pause()
        gate = relay.events[-1]["host_us"]
        await wait_until(lambda: any(e["kind"]=="drive" for _,e,_ in relay.queue),"queued first hold")
        await page.keyboard.up("w")
        await mark("first_up")
        await wait_until(lambda: any(e["kind"]=="neutral" for _,e,_ in relay.queue),"queued first neutral")
        await mark("second_down")
        await page.keyboard.down("w")
        await wait_until(lambda: any(e["kind"]=="drive" and e["id"] >
            next(f["id"] for _,f,_ in relay.queue if f["kind"]=="neutral") for _,e,_ in relay.queue),"queued second hold")
        await asyncio.sleep(.09)
        await page.keyboard.up("w")
        await mark("second_up")
        await wait_until(lambda: sum(e["kind"]=="neutral" for _,e,_ in relay.queue)>=2,"queued second neutral")
        assert not await page.locator("#forward").evaluate("e=>e.classList.contains('is-held')")
        queued = [dict(f,arrival_us=t) for _,f,t in relay.queue]
        n1,n2 = [f for f in queued if f["kind"]=="neutral"][:2]
        first = [f for f in queued if f["kind"]=="drive" and f["id"]<n1["id"]]
        second = [f for f in queued if f["kind"]=="drive" and n1["id"]<f["id"]<n2["id"]]
        assert first and second and all(f["generation"]==initial["generation"] and f["avoid"]==avoid for f in first+second)
        # Wait until both old hold frames have spent >500 ms in the relay.
        await asyncio.sleep(.56)
        timeout = await wait_until(stopped,"timeout before FIFO drain")
        assert timeout["generation"]==initial["generation"]
        if avoid:
            assert timeout["phase"]=="lease_expired",timeout
        before_drain = await mark("before_drain")
        checkpoints = []
        for expected in queued:
            frame = await relay.step()
            assert frame["id"]==expected["id"]
            # Each drive gets its own consume and previous-TX ACK opportunity.
            if frame["kind"]=="drive":
                await asyncio.sleep(.085)
                s = await state()
                assert s["generation"]==initial["generation"]
                expected_move = not avoid or frame["id"]>n1["id"]
                assert (s["pwm"][0]>0 and s["ack"][0]>0 and s["driver"])==expected_move,(name,frame,s)
                if not expected_move:
                    assert s["phase"]=="lease_expired" and s["pwm"]==[0,0]
                checkpoints.append(dict(frame=frame,state=s,host_us=now()))
            elif frame["kind"]=="neutral":
                s=await wait_until(stopped,"delayed neutral zero plus ACK")
                assert s["generation"]==initial["generation"]
                checkpoints.append(dict(frame=frame,state=s,host_us=now()))
            else:
                await asyncio.sleep(.015)
        # Extra stale-status neutral/status frames, if any, follow the second release.
        assert await stopped()
        after_drain = await mark("after_drain")
        relay.resume()
        await page.wait_for_function("!document.querySelector('#forward').disabled")
        # Stale status can reset dashboard's avoidance toggle, reselect for control.
        await page.locator("#cockpit-settings").click()
        if (await toggle.get_attribute("aria-pressed")=="true")!=avoid:
            await toggle.click()
        await page.locator("#settings-close").click()
        await page.locator("#forward").focus()
        await mark("fresh_down")
        await page.keyboard.down("w")
        fresh = await wait_until(moving,"fresh press after drain")
        await page.keyboard.up("w")
        await mark("fresh_up")
        await wait_until(stopped,"fresh release")
        client = await page.evaluate("window.__review()")
        trace = await get("/api/trace")
        events = [e for e in relay.events if e.get("conn")==relay.connection]
        assert not trace["dropped"] and not any(e["event"]=="error" for e in events)
        keys = [e for e in client["events"] if e["event"] in ("keydown","keyup")]
        assert [e["event"] for e in keys]==["keydown","keyup"]*3 and all(e["trusted"] and not e["repeat"] for e in keys),keys
        assert keys[3]["ms"]<before_drain["browser_ms"]<after_drain["browser_ms"]<keys[4]["ms"]
        all_dispatch = [e for e in events if e["event"]=="dispatch"]
        arrivals = [e for e in events if e["event"]=="arrival"]
        assert [e["id"] for e in all_dispatch]==[e["id"] for e in arrivals[:len(all_dispatch)]]
        assert all(e["host_us"]>=before_drain["host_us"] for e in all_dispatch if e["id"] in {f["id"] for f in queued})
        sim = trace["events"]
        # No new browser press, controller takeover, STOP, or generation
        # transition can account for the replay between gate and fresh press.
        assert not any(e["event"]=="control_event" and gate<=e["host_us"]<after_drain["host_us"] for e in sim)
        assert not any(e["event"]=="handler" and e.get("kind") in ("stop","mode","clearance")
                       and gate<=e["host_us"]<after_drain["host_us"] for e in sim)
        last_live = max((e for e in sim if e["event"]=="consume_decide" and e["batch"]
                         and e["host_us"]<before_drain["host_us"]),key=lambda e:e["host_us"])
        stop_edge = next(e for e in sim if e["event"]=="consume_decide" and
                         last_live["host_us"]<e["host_us"]<before_drain["host_us"] and
                         e["pwm"]==[0,0] and not e["driver"])
        timeout_age_us = stop_edge["tick_us"] - (last_live["batch"][-1]["received_us"] if avoid else last_live["tick_us"])
        assert timeout_age_us >= (250000 if avoid else 500000), (last_live,stop_edge)
        assert not any(e["event"]=="handler" and e.get("kind") in ("neutral","drive") and
                       last_live["host_us"]<e["host_us"]<before_drain["host_us"] for e in sim)
        proof = []
        for f in first+second:
            dispatch = next(e for e in all_dispatch if e["id"]==f["id"])
            assert dispatch["queue_age_us"]>500000
            send = next(e for e in client["events"] if e["event"]=="send" and e["seq"]==f["seq"])
            k = 0 if f in first else 2
            assert keys[k]["ms"]<=send["ms"]<=keys[k+1]["ms"],(send,keys)
            assert send["generation"]==f["generation"] and any(e["seq"]==f["seq"] and e["generation"]==f["generation"] for e in wire)
            handler = next(e for e in sim if e["event"]=="handler" and e.get("seq")==f["seq"] and e["generation"]==f["generation"])
            enqueue = next(e for e in sim if e["event"]=="enqueue" and e.get("seq")==f["seq"] and e["generation"]==f["generation"])
            consume = next(e for e in sim if e["event"]=="consume_decide" and any(
                b["seq"]==f["seq"] and b["generation"]==f["generation"] for b in e["batch"]))
            assert dispatch["host_us"]<=handler["host_us"]<=enqueue["host_us"]<=consume["host_us"]
            assert len(consume["batch"])==1,consume
            checkpoint = next(c for c in checkpoints if c["frame"]["id"]==f["id"])
            window = [e for e in sim if consume["host_us"]<=e["host_us"]<=checkpoint["host_us"] and e["event"]=="consume_decide"]
            powered = [e for e in window if e["pwm"][0]>0 and e["driver"]]
            expected_move = not avoid or f in second
            assert bool(powered)==expected_move,(f,window)
            ack = next((e for e in window if e["ack_valid"] and e["ack"][0]>0 and any(
                q["tx_seq"]==e["ack_seq"] for q in powered)),None)
            # An unchanged PWM/ACK may not emit a further trace edge for each
            # heartbeat; the first drive of each moving hold must show the ACK.
            if expected_move and f in (first[0],second[0]):
                assert ack is not None,(f,window)
            proof.append(dict(frame=f,send=send,dispatch=dispatch,handler=handler,enqueue=enqueue,
                              consume=consume,powered=powered[:1],matching_ack=ack,checkpoint=checkpoint))
        neutral_handlers = [e for e in sim if e["event"]=="handler" and e.get("kind")=="neutral"
                            and e["host_us"]>=before_drain["host_us"]]
        assert len(neutral_handlers)>=2
        first_neutral = neutral_handlers[0]
        neutral_dispatch = next(e for e in all_dispatch if e["id"]==n1["id"])
        second_handler = next(p["handler"] for p in proof if p["frame"]==second[0])
        assert neutral_dispatch["host_us"]<=first_neutral["host_us"]<second_handler["host_us"]
        zero = [e for e in sim if first_neutral["host_us"]<=e["host_us"]<second_handler["host_us"]
                and e["event"]=="consume_decide" and e["pwm"]==[0,0] and not e["driver"] and e["ack"]==[0,0]]
        # For avoidance, output was already zero when neutral arrives. Cancel
        # changes phase from lease_expired to idle, producing a trace edge.
        assert zero,(name,first_neutral,second_handler)
        assert zero[0]["ack_valid"] and zero[0]["phase"]=="idle"
        fresh_send = next(e for e in client["events"] if e["event"]=="send" and e["kind"]=="drive"
                          and keys[4]["ms"]<=e["ms"]<=keys[5]["ms"])
        assert fresh_send["seq"]>max(f["seq"] for f in first+second)
        assert fresh_send["generation"]==fresh["generation"]==initial["generation"]
        fresh_consume = next(e for e in sim if e["event"]=="consume_decide" and any(
            b["seq"]==fresh_send["seq"] and b["generation"]==fresh_send["generation"] for b in e["batch"]))
        assert fresh_consume["host_us"]>after_drain["host_us"]
        result = dict(case=name,generation=initial["generation"],initial=initial,timeout=timeout,
                      first_seqs=[e["seq"] for e in first],second_seqs=[e["seq"] for e in second],
                      last_live=last_live,stop_edge=stop_edge,timeout_age_us=timeout_age_us,
                      neutral_dispatch=neutral_dispatch,first_neutral=first_neutral,neutral_zero=zero[0],
                      fresh=fresh,fresh_send=fresh_send,fresh_consume=fresh_consume,proof=proof,
                      markers=markers,keys=keys,queued=queued,relay=events,wire=wire,browser=client,simulator=trace)
        (output/(name+".json")).write_text(json.dumps(result,indent=2),encoding="utf-8")
        print(name, "PASS", "generation",initial["generation"],"first",result["first_seqs"],
              "second",result["second_seqs"],"first replay",not avoid,"second replay",True,flush=True)
        return {k:result[k] for k in ("case","generation","timeout","timeout_age_us","first_seqs","second_seqs","neutral_zero","fresh","fresh_send")}
    except Exception:
        (output/(name+".failure.json")).write_text(json.dumps(dict(
            browser=await page.evaluate("window.__review?.()"),relay=relay.events,wire=wire,
            simulator=await get("/api/trace"),markers=markers),indent=2),encoding="utf-8")
        raise
    finally:
        relay.resume()
        await context.close()
        await wait_until(lambda:not relay.active,"relay connection closed",timeout=5)


async def main():
    relay_port, sim_port = choose_ports(8854,8855)
    output = ROOT/"build/lease_lab/replay_review"
    output.mkdir(parents=True,exist_ok=True)
    url=f"http://127.0.0.1:{sim_port}"
    relay_url=f"http://127.0.0.1:{relay_port}"
    with (output/"server.log").open("w",encoding="utf-8") as log:
        server=subprocess.Popen([sys.executable,"-B","test/vehicle_sim/server.py","--port",str(sim_port)],
                                cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        runner=None
        try:
            async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
                async def ready():
                    if server.poll() is not None:
                        raise RuntimeError("fixture exited; see server.log")
                    try:
                        async with api.get(url+"/api/state") as r:
                            return (await r.json()).get("simulator") is True
                    except (OSError, asyncio.TimeoutError):
                        return False
                await wait_until(ready,"own fixture ready",timeout=45)
                direct=direct_control()
                relay=Relay(api,url,relay_port)
                app=web.Application()
                app.router.add_get("/dashboard",relay.dashboard)
                app.router.add_get("/ws",relay.ws)
                runner=web.AppRunner(app)
                await runner.setup()
                await web.TCPSite(runner,"127.0.0.1",relay_port).start()
                async with async_playwright() as p:
                    browser=await p.chromium.launch(headless=True)
                    try:
                        cases=[await scenario(browser,relay,api,url,relay_url,avoid,output) for avoid in (False,True)]
                    finally:
                        await browser.close()
                (output/"summary.json").write_text(json.dumps(dict(commit="990373d",ports=[relay_port,sim_port],
                    model="actual loopback WebSocket FIFO gating; native Control; host ticker/synthetic ACK",
                    direct_control=direct,cases=cases),indent=2),encoding="utf-8")
        finally:
            if runner:
                await runner.cleanup()
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


if __name__=="__main__":
    asyncio.run(main())
