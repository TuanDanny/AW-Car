"""Focused browser UI edges for the test-only epoch prototype.
Uses owned localhost listeners, real Chromium and existing native vehicle Lab.
"""
import asyncio
import json
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web
from playwright.async_api import async_playwright
from epoch_fixture import EpochLab, make_app
from epoch_browser import Harness, Relay, TRACE, now
from run_browser import choose_ports, wait_until

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build/lease_lab/epoch_browser_edges"


async def pointer_epoch(h):
    await h.open(False)
    try:
        box = await h.page.locator("#forward").bounding_box()
        await h.page.mouse.move(box["x"]+box["width"]/2,box["y"]+box["height"]/2)
        await h.page.mouse.down()
        old = (await wait_until(h.moving,"pointer moving"))["generation"]
        await h.pause()
        await h.queued("drive")
        expiry = await h.timeout(old,False)
        new = expiry["generation"]
        await h.drain()
        await h.browser_epoch(new)
        # Old pointer still physically down: a second input must not rearm.
        await h.page.keyboard.press("a")
        await asyncio.sleep(.15)
        assert h.stopped() and h.no_power(expiry["host_us"])
        client = await h.page.evaluate("window.__review()")
        assert not any(e["event"]=="send" and e["kind"]=="drive" and e["generation"]==new for e in client["events"])
        await h.page.mouse.up()
        await h.page.mouse.down()
        assert (await wait_until(h.moving,"fresh pointer"))["generation"]==new
        await h.page.mouse.up()
        await wait_until(h.stopped,"pointer release")
        data = dict(case="pointer_epoch",old=old,new=new,client=await h.page.evaluate("window.__review()"),
                    simulator=list(h.lab.lease_trace),relay=h.relay.events)
        assert not h.errors and not h.lab.trace_dropped
        return data
    finally:
        await h.close()


async def mode_ui(h):
    await h.open(False)
    try:
        await h.page.keyboard.down("w")
        old = (await wait_until(h.moving,"mode initial hold"))["generation"]
        await h.page.locator("#cockpit-settings").click()
        await h.page.locator("#cockpit-ai").click()
        ai = await wait_until(lambda:h.state() if h.state()["mode"]=="ai" else None,"UI AI mode")
        assert ai["generation"]!=old
        await h.browser_epoch(ai["generation"])
        await wait_until(h.stopped,"AI transition zero")
        await h.page.locator("#cockpit-manual").click()
        manual = await wait_until(lambda:h.state() if h.state()["mode"]=="manual" else None,"UI Manual mode")
        assert manual["generation"]!=ai["generation"]
        await h.browser_epoch(manual["generation"])
        await h.page.locator("#settings-close").click()
        mark=now()
        # A keydown repeat and steering while W is still down are not fresh.
        await h.page.keyboard.down("w")
        await h.page.keyboard.press("a")
        await asyncio.sleep(.15)
        assert h.stopped() and h.no_power(mark)
        await h.page.keyboard.up("w")
        await h.page.keyboard.down("w")
        assert (await wait_until(h.moving,"new input after mode"))["generation"]==manual["generation"]
        await h.page.keyboard.up("w")
        await wait_until(h.stopped,"mode release")
        assert not h.errors and not h.lab.trace_dropped
        return dict(case="mode_ui",old=old,ai=ai["generation"],manual=manual["generation"],
                    client=await h.page.evaluate("window.__review()"),simulator=list(h.lab.lease_trace))
    finally:
        await h.close()


async def takeover_ui(browser, lab, url):
    lab.reset_world()
    lab.obstacles=[]
    contexts=[await browser.new_context(viewport={"width":1200,"height":900}) for _ in range(2)]
    pages=[]
    errors=[]
    try:
        for ctx in contexts:
            await ctx.add_init_script(TRACE)
            page=await ctx.new_page()
            page.on("pageerror",lambda err:errors.append(str(err)))
            pages.append(page)
        a,b=pages
        async def open_page(page):
            await page.goto(url+"/dashboard")
            await page.locator("#open-cockpit").click()
            await page.wait_for_function("!document.querySelector('#forward').disabled")
        await open_page(a)
        await a.locator("#forward").focus()
        await a.keyboard.down("w")
        await wait_until(lambda:lab.state()["left"]>0,"old page drive")
        old=lab.state()["generation"]
        await open_page(b)
        new=lab.state()["generation"]
        assert new!=old
        await a.wait_for_function("document.querySelector('#cockpit-connection-note').textContent.includes('controller_replaced')")
        await wait_until(lambda:not lab.state()["driver"] and lab.state()["left"]==0,"takeover zero")
        # The old page cannot drive even if W never got a keyup until now.
        assert not await a.evaluate("(g)=>window.__epochTest.send({t:'drive',action:'forward',speed:1,generation:g})",new)
        await a.keyboard.up("w")
        await b.locator("#forward").focus()
        await b.keyboard.down("w")
        await wait_until(lambda:lab.state()["left"]>0,"new page fresh press")
        assert lab.state()["generation"]==new
        await b.keyboard.up("w")
        await wait_until(lambda:not lab.state()["driver"] and lab.state()["left"]==0,"new page release")
        assert not errors and not lab.trace_dropped
        return dict(case="takeover_ui",old=old,new=new,old_socket_closed=True,
                    old_client=await a.evaluate("window.__review()"),new_client=await b.evaluate("window.__review()"),
                    simulator=list(lab.lease_trace))
    finally:
        for ctx in contexts:
            await ctx.close()


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    relay_port, sim_port=choose_ports(8860,8861)
    lab=EpochLab()
    vehicle=web.AppRunner(make_app(lab))
    await vehicle.setup()
    runner=None
    try:
        await web.TCPSite(vehicle,"127.0.0.1",sim_port).start()
        url=f"http://127.0.0.1:{sim_port}"
        async with ClientSession(timeout=ClientTimeout(total=None,sock_connect=3)) as api:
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
                    h=Harness(lab,relay,f"http://127.0.0.1:{relay_port}",browser)
                    results=[]
                    for fn in (lambda:pointer_epoch(h),lambda:mode_ui(h),lambda:takeover_ui(browser,lab,url)):
                        r=await fn()
                        (OUT/(r["case"]+".json")).write_text(json.dumps(r,indent=2),encoding="utf-8")
                        summary={k:v for k,v in r.items() if k in ("case","old","new","ai","manual","old_socket_closed")}
                        results.append(summary)
                        print("PASS",summary,flush=True)
                    (OUT/"summary.json").write_text(json.dumps(dict(model="real Chromium UI, native host fixture; no ESP",ports=[relay_port,sim_port],cases=results),indent=2),encoding="utf-8")
                finally:
                    await browser.close()
    finally:
        if runner:
            await runner.cleanup()
        await vehicle.cleanup()


if __name__=="__main__":
    asyncio.run(main())
