"""Focused UI regression for the rolling stream only; real Chromium, local native Lab.

No physical device; no rerun of the earlier epoch/challenge/priority suites.
"""
import asyncio
import json
from pathlib import Path

from aiohttp import web
from playwright.async_api import async_playwright
from rolling_fixture import RollingLab, make_rolling_app
from replay_review import TRACE, now
from run_browser import choose_ports, wait_until

OUT=Path(__file__).resolve().parents[2]/"build/lease_lab/rolling_ui"


def powered(s):
    return s["driver"] and bool(s["left"] or s["right"])


class UI:
    def __init__(self, browser, lab, url):
        self.browser,self.lab,self.url=browser,lab,url
        self.errors=[]
        self.contexts=[]

    async def page(self, avoid):
        ctx=await self.browser.new_context(viewport={"width":1200,"height":900})
        self.contexts.append(ctx)
        await ctx.add_init_script(TRACE)
        page=await ctx.new_page()
        page.on("pageerror",lambda e:self.errors.append(str(e)))
        await page.goto(self.url+"/dashboard")
        await self.cockpit(page,avoid)
        return page,ctx

    async def ready(self,page):
        async def current():
            s=self.lab.state()
            b=await page.evaluate("()=>({g:window.__epochTest.status()?.generation,grant:window.__rollingGrant()?.generation})")
            return s["mode"]=="manual" and s["generation"]==b["g"]==b["grant"]
        await wait_until(current,"current status + grant",timeout=5)
        await page.wait_for_function("!document.querySelector('#forward').disabled")

    async def cockpit(self,page,avoid):
        await page.locator("#open-cockpit").click()
        await self.ready(page)
        await page.locator("#cockpit-settings").click()
        t=page.locator("#cockpit-avoidance")
        if (await t.get_attribute("aria-pressed")=="true")!=avoid:
            await t.click()
        await page.locator("#settings-close").click()
        await page.locator("#forward").focus()
        await self.ready(page)

    async def moving(self,action="forward"):
        def check():
            s=self.lab.state()
            return s if powered(s) and s["action"]==action and any(self.lab.output[5:7]) else None
        return await wait_until(check,"powered+ACK "+action,timeout=4)

    async def zero(self):
        return await wait_until(lambda:not self.lab.state()["driver"] and self.lab.state()["left"]==self.lab.state()["right"]==0
                                and list(self.lab.output[5:7])==[0,0],"zero+ACK",timeout=4)

    def assert_no_power(self,mark):
        assert not any(e["event"]=="consume_decide" and e["host_us"]>=mark and
                       e["driver"] and any(e["pwm"]) for e in self.lab.lease_trace)

    async def touch(self,avoid):
        page,ctx=await self.page(avoid)
        cdp=await ctx.new_cdp_session(page)
        await cdp.send("Emulation.setTouchEmulationEnabled",{"enabled":True,"maxTouchPoints":5})
        points=[]
        for i,selector in enumerate(("#forward","#left","#right"),1):
            b=await page.locator(selector).bounding_box()
            points.append(dict(x=b["x"]+b["width"]/2,y=b["y"]+b["height"]/2,id=i))
        f,l,r=points
        async def send(kind,pts):
            await cdp.send("Input.dispatchTouchEvent",{"type":kind,"touchPoints":pts})
        await send("touchStart",[f])
        await self.moving()
        g=self.lab.state()["generation"]
        await send("touchStart",[f,l])
        await self.moving("forward_left")
        await send("touchStart",[f,l,r])
        await self.moving("forward_right")
        # CDP's touchEnd points identify remaining/ending contacts as in
        # existing repo test. Verify native return to straight before release.
        await send("touchEnd",[l])
        await send("touchEnd",[r])
        await self.moving()
        assert self.lab.state()["generation"]==g
        mark=now()
        await send("touchEnd",[])
        await self.zero()
        await cdp.detach()
        return dict(generation=g,release_to_zero_ack_poll_ms=(now()-mark)/1000,
                    browser=await page.evaluate("window.__review()"))

    async def mode_reload(self,avoid):
        page,_=await self.page(avoid)
        await page.keyboard.down("w")
        await self.moving()
        g=self.lab.state()["generation"]
        await page.locator("#cockpit-settings").click()
        await page.locator("#cockpit-ai").click()
        await wait_until(lambda:self.lab.state()["mode"]=="ai","AI mode")
        ai=self.lab.state()["generation"]
        assert ai!=g
        await self.zero()
        await page.locator("#cockpit-manual").click()
        await wait_until(lambda:self.lab.state()["mode"]=="manual","Manual mode")
        await page.locator("#settings-close").click()
        await page.locator("#forward").focus()
        await self.ready(page)
        manual=self.lab.state()["generation"]
        mark=now()
        await page.keyboard.down("w")
        await page.keyboard.press("a")
        await asyncio.sleep(.22)
        await self.zero()
        self.assert_no_power(mark)
        await page.keyboard.up("w")
        await page.keyboard.down("w")
        await self.moving()
        before_reload=await page.evaluate("window.__review()")
        await page.reload()
        await self.cockpit(page,avoid)
        assert self.lab.state()["generation"]!=manual
        await self.zero()
        mark=now()
        await page.keyboard.down("w")
        await asyncio.sleep(.22)
        self.assert_no_power(mark)
        await page.keyboard.up("w")
        await page.keyboard.down("w")
        await self.moving()
        await page.keyboard.up("w")
        await self.zero()
        return dict(old=g,ai=ai,manual=manual,reload=self.lab.state()["generation"],
                    before_reload=before_reload,browser=await page.evaluate("window.__review()"))

    async def disconnect_takeover(self,avoid):
        a,_=await self.page(avoid)
        await a.keyboard.down("w")
        await self.moving()
        g=self.lab.state()["generation"]
        oldcap=self.lab.state()["priority_cap"]
        # Explicit fixture socket close, not a physical network or device.
        await self.lab.owner.close(code=1001,message=b"test_disconnect")
        await self.zero()
        await wait_until(lambda:self.lab.state()["generation"]!=g,"disconnect epoch")
        await self.ready(a)
        mark=now()
        await a.keyboard.down("w")
        await asyncio.sleep(.22)
        self.assert_no_power(mark)
        await a.keyboard.up("w")
        await a.keyboard.down("w")
        await self.moving()
        old=self.lab.state()["generation"]
        b,_=await self.page(avoid)
        await a.wait_for_function("document.querySelector('#cockpit-connection-note').textContent.includes('controller_replaced')")
        await self.zero()
        new=self.lab.state()["generation"]
        assert new!=old
        await b.keyboard.down("w")
        await self.moving()
        assert not self.lab.priority(dict(t="stop",cap=oldcap,zero_id=9001))["ok"]
        assert powered(self.lab.state())
        await a.keyboard.up("w")
        await b.keyboard.up("w")
        await self.zero()
        return dict(old=g,pre_takeover=old,new=new,stale_cap_rejected=True,
                    old_browser=await a.evaluate("window.__review()"),new_browser=await b.evaluate("window.__review()"))

    async def close(self):
        for c in self.contexts:
            await c.close()
        self.contexts.clear()


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    lab=RollingLab(200000,stream_ms=35,coherent=True)
    runner=web.AppRunner(make_rolling_app(lab,100,40))
    await runner.setup()
    _,port=choose_ports(8872,8873)
    results=[]
    try:
        await web.TCPSite(runner,"127.0.0.1",port).start()
        async with async_playwright() as p:
            browser=await p.chromium.launch(headless=True)
            try:
                for avoid in (False,True):
                    for case in ("touch","mode_reload","disconnect_takeover"):
                        lab.reset_world()
                        lab.obstacles=[]
                        ui=UI(browser,lab,f"http://127.0.0.1:{port}")
                        name=f"{case}_{'avoid' if avoid else 'plain'}"
                        try:
                            fields=await getattr(ui,case)(avoid)
                            assert not ui.errors and not lab.trace_dropped,ui.errors
                            record=dict(case=name,avoid=avoid,**fields,
                                        native_source_sha256=lab.source_hash,
                                        simulator=list(lab.lease_trace))
                            (OUT/(name+".json")).write_text(json.dumps(record,indent=2),encoding="utf-8")
                            results.append(dict(case=name,status="PASS"))
                            print("PASS",name,flush=True)
                        except Exception as e:
                            (OUT/(name+".failure.json")).write_text(json.dumps(dict(error=repr(e),
                                simulator=list(lab.lease_trace)),indent=2),encoding="utf-8")
                            raise
                        finally:
                            await ui.close()
                (OUT/"summary.json").write_text(json.dumps(dict(cases=results,port=port,
                    model="rolling stream 35ms/drive40ms; native host + actual Chromium; clean localhost"),indent=2),encoding="utf-8")
            finally:
                await browser.close()
    finally:
        await runner.cleanup()


if __name__=="__main__":
    asyncio.run(main())
