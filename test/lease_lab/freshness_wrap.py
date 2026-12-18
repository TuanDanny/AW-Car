"""Counter boundary tests: native Control, native SPI codec/fixture, browser.
No firmware, real FPGA link, or ESP timer rollover is exercised.
"""
import asyncio
import ctypes as ct
import json
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web
from playwright.async_api import async_playwright
from freshness_fixture import FreshLab,make_fresh_app
from freshness_browser import FreshRelay,Cases
from run_browser import choose_ports,wait_until

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"build/lease_lab/freshness/wrap"
MAX_SAFE=2**53-1


def native_boundaries(lab):
    dll=lab.dll
    p=dll.car_create(0xffffffff)
    samples=[]
    def state(now):
        buf=ct.create_string_buffer(2048)
        dll.car_state(p,buf,len(buf),now)
        return json.loads(buf.value)
    try:
        samples.append(state(1))
        assert samples[-1]["generation"]==0xffffffff
        assert dll.car_event(p,3,2,0,0,0,2)
        samples.append(state(2))
        assert samples[-1]["generation"]==1 and not samples[-1]["driver"]
        assert dll.car_event(p,2,1,0,0,0,3)
        samples.append(state(3))
        assert samples[-1]["generation"]==2
        assert dll.car_event(p,5,3,0,0,0,4)
        assert dll.car_event(p,6,0,0,0,0,4)
        assert not dll.car_event(p,7,1,1,100,0xffffffff,4)
        assert dll.car_event(p,7,1,1,100,2,4)
        assert dll.car_event(p,0,0,0,0,0,5)
        assert dll.car_event(p,0,0,0,0,0,6)
        samples.append(state(6))
        assert samples[-1]["left"]>0
    finally:
        dll.car_destroy(p)
    # Real C++ SPI codec crosses the uint16 boundary. Codec parsing alone is
    # deliberately NOT presented as a live stale-ACK association check.
    dll.codec_spi_encode.argtypes=[ct.c_uint,ct.c_int,ct.c_int,ct.POINTER(ct.c_ubyte)]
    dll.codec_spi_status.argtypes=[ct.POINTER(ct.c_ubyte),ct.POINTER(ct.c_uint)]
    dll.codec_spi_status.restype=ct.c_int
    def crc16(data):
        crc=0xffff
        for b in data:
            crc ^= b<<8
            for _ in range(8):
                crc=((crc<<1)^0x1021 if crc&0x8000 else crc<<1)&0xffff
        return crc
    codec=[]
    for seq in (65534,65535,65536,65537):
        buf=(ct.c_ubyte*32)()
        dll.codec_spi_encode(seq,0,0,buf)
        assert int.from_bytes(bytes(buf[4:6]),"little")==seq%65536
        raw=bytearray(32);raw[:3]=b"SR\x01";raw[4:6]=(seq%65536).to_bytes(2,"little")
        raw[30:32]=crc16(raw[:30]).to_bytes(2,"little")
        status=(ct.c_ubyte*32).from_buffer_copy(raw);out=(ct.c_uint*8)()
        assert dll.codec_spi_status(status,out)
        assert out[1]==seq%65536
        codec.append(dict(input=seq,decoded=out[1]))
    # Exercise actual FrontAvoidance fixture's internal 16-bit sequence
    # through 65536 synthetic ticks (separate fresh native instance).
    f=lab.reflex.dll.avoid_create()
    d=lab.reflex.dll
    distance=(ct.c_uint32*4)(1000,1000,1000,1000)
    stamps=(ct.c_uint64*4)()
    quality=(ct.c_uint8*4)()
    output=(ct.c_int*7)()
    edges=[]
    try:
        for i in range(65540):
            us=(i+1)*5000
            for j in range(4):stamps[j]=us
            inp=1 if i>=65530 and i<65538 else 0
            d.avoid_step_quality(f,us,inp,True,distance,stamps,us,us,
                                 1,False,500,output,quality,us)
            if i>=65528:
                edges.append(dict(tick=i,model_seq=i%65536,pwm=list(output[2:4]),ack=list(output[5:7])))
        assert any(e["pwm"][0]>0 for e in edges if e["tick"]==65536)
        assert edges[-1]["pwm"]==edges[-1]["ack"]==[0,0]
    finally:
        d.avoid_destroy(f)
    return dict(native_generation=samples,spi_codec=codec,native_fixture_edges=edges,
                limits="synthetic ACK sequence internal to fixture; no stale SPI frame injection or real FPGA validation")


async def browser_boundaries(h):
    await h.open(False)
    try:
        # Read-only synthetic STATUS injection, not a server generation change.
        seen=await h.page.evaluate("""()=>{
          const t=window.__epochTest, base={...t.status()};
          const vals=[0x7ffffff0,0xffffffde,0xffffffff,1,0xffffffff,0,0x80000001];
          return vals.map(g=>{t.injectStatus({...base,generation:g});return t.status().generation;});
        }""")
        assert seen==[0x7ffffff0,0xffffffde,0xffffffff,1,1,1,1],seen
    finally:
        await h.close()
    await h.open(False)
    try:
        await h.page.evaluate("(n)=>window.__epochTest.setCounters(n-2,10)",MAX_SAFE)
        await h.page.keyboard.down("w")
        await h.page.wait_for_function("window.awcarHoldDiagnostics().lastEnd?.reason==='counter_exhausted'")
        await wait_until(h.stopped,"counter exhaustion zero")
        await h.wait_generation()
        await h.page.keyboard.up("w")
        mark=len(h.events("fresh_issue"))
        await h.page.keyboard.press("w")
        await asyncio.sleep(.2)
        assert h.stopped() and len(h.events("fresh_issue"))==mark
        counters=await h.page.evaluate("window.__epochTest.counters()")
        assert counters["seq"]==MAX_SAFE
        # Hold identity counter also fails closed; no modular wrap.
        await h.page.evaluate("(n)=>window.__epochTest.setCounters(1,n)",MAX_SAFE)
        await h.page.keyboard.press("w")
        await asyncio.sleep(.15)
        assert h.stopped() and len(h.events("fresh_issue"))==mark
        await h.page.reload()
        await h.page.locator("#open-cockpit").click()
        await h.page.wait_for_function("!document.querySelector('#forward').disabled")
        await h.page.locator("#forward").focus()
        await h.fresh_press()
        await h.page.keyboard.up("w")
        await wait_until(h.stopped,"reload release")
        assert not h.errors
        return dict(status_sequence=seen,exhausted_counters=counters,seq_reuse_blocked=True,
                    hold_id_exhaustion_blocked=True,new_document_fresh_press=True,
                    simulator=list(h.lab.lease_trace),browser=await h.page.evaluate("window.__review()"))
    finally:
        await h.close()


async def raw_boundary(lab,api,url):
    lab.reset_world();lab.obstacles=[]
    async with api.ws_connect(url+"/ws",origin=url,max_msg_size=16384) as ws:
        g=(await ws.receive_json())["generation"]
        async def send(obj):
            await ws.send_json(obj)
            return await ws.receive_json()
        ask=dict(t="drive",fresh="ask",generation=g,hold_id=1,hold_seq=MAX_SAFE,
                 action="forward",speed=1,avoid=False)
        ch=await send(ask)
        assert ch["t"]=="fresh_challenge"
        assert not (await send(dict(ask,hold_seq=1)))["ok"]
        assert not (await send(dict(ask,hold_seq=MAX_SAFE+1)))["ok"]
        assert not (await send(dict(ask,hold_id=MAX_SAFE+1)))["ok"]
        assert (await send(dict(ch,t="drive",fresh="proof")))["ok"]
        await wait_until(lambda:lab.state()["left"]>0,"max safe proof")
        assert (await send(dict(t="neutral")))["ok"]
        assert not (await send(dict(ch,t="drive",fresh="proof")))["ok"]
        new=lab.state()["generation"]
        new_ch=await send(dict(ask,generation=new,hold_seq=1))
        assert new_ch["t"]=="fresh_challenge"
        # Old token cannot be relabelled to the new epoch even if seq matches.
        assert not (await send(dict(ch,t="drive",fresh="proof",generation=new,hold_seq=1)))["ok"]
        assert (await send(dict(new_ch,t="drive",fresh="proof")))["ok"]
        await wait_until(lambda:lab.state()["left"]>0,"new epoch proof")
        assert (await send(dict(t="stop")))["ok"]
    return dict(max_safe=MAX_SAFE,regressive_rejected=True,overflow_rejected=True,
                epoch_invalidated_token=True,sequence_reset_new_epoch=True)


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    lab=FreshLab()
    native=native_boundaries(lab)
    rp,sp=choose_ports(8866,8867)
    runner=web.AppRunner(make_fresh_app(lab));await runner.setup()
    relay_runner=None
    try:
        await web.TCPSite(runner,"127.0.0.1",sp).start()
        url=f"http://127.0.0.1:{sp}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
            relay=FreshRelay(api,url,rp)
            app=web.Application()
            app.add_routes([web.get("/dashboard",relay.dashboard),web.get("/ws",relay.ws)])
            relay_runner=web.AppRunner(app);await relay_runner.setup()
            await web.TCPSite(relay_runner,"127.0.0.1",rp).start()
            async with async_playwright() as p:
                browser=await p.chromium.launch(headless=True)
                try:
                    h=Cases(lab,relay,f"http://127.0.0.1:{rp}",browser)
                    ui=await browser_boundaries(h)
                finally:
                    await browser.close()
            raw=await raw_boundary(lab,api,url)
        result=dict(native=native,browser=ui,raw=raw,ports=[rp,sp])
        (OUT/"summary.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
        print("PASS native generation/SPI wrap, browser safe-integer exhaustion, raw epoch/seq boundary",flush=True)
    finally:
        if relay_runner:await relay_runner.cleanup()
        await runner.cleanup()


if __name__=="__main__":
    asyncio.run(main())
