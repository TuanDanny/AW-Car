"""Real dashboard + native vehicle fixture: delayed ordered old DRIVE after timeout.

Only a loopback simulator. The injected FIFO is below WebSocket.send, not a
packet capture or real ESP HTTPD. Old frames are drained at a controlled pace.
"""
import argparse
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vehicle_sim"))
from check_lab import TRACE, FAULTS
from playwright.sync_api import sync_playwright

FIFO = """() => {
    const original=WebSocket.prototype.send, queue=[], events=[];
    let draining=false;
    WebSocket.prototype.send=function(payload) {
        const x=JSON.parse(payload);
        if (draining) return original.call(this,payload);
        queue.push([this,payload]);
        events.push({event:'queued', browser_ms:performance.now(), kind:x.t,
                     seq:x.hold_seq??null,generation:x.generation??null});
    };
    window.__fifo = {
      events,
      next() {
        const item=queue.shift();
        if (!item) return null;
        const x=JSON.parse(item[1]);
        original.call(item[0],item[1]);
        const event={event:'flushed',browser_ms:performance.now(),kind:x.t,
                     seq:x.hold_seq??null,generation:x.generation??null};
        events.push(event);
        return event;
      },
      pending:()=>queue.length,
      restore() { draining=true; WebSocket.prototype.send=original; }
    };
    return performance.now();
}"""


def run(url, output):
    u=urlsplit(url)
    if u.scheme!="http" or u.hostname not in ("127.0.0.1","localhost") or u.path not in ("","/") or u.username or u.password or u.query or u.fragment:
        raise ValueError("Loopback simulator only")
    url=url.rstrip("/")
    def get(path):
        with urlopen(url+path,timeout=3) as r:
            return json.load(r)
    def state():
        return get("/api/state")
    if state().get("simulator") is not True:
        raise RuntimeError("Simulator marker required")
    def reset():
        req=Request(url+"/api/settings",data=json.dumps(dict(reset=True,obstacles=[],faults=FAULTS)).encode(),
                    headers={"Content-Type":"application/json"},method="POST")
        with urlopen(req,timeout=3) as r:
            assert json.load(r)["ok"]
    def wait(page,predicate,label,seconds=3):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            if predicate(): return
            page.wait_for_timeout(15)
        raise AssertionError(label+": "+str(state()))
    def stopped():
        s=state()
        return s["pwm"]==[0,0] and not s["driver"]
    output.mkdir(parents=True,exist_ok=True)
    summary=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            for avoid in (False,True):
                page=browser.new_page(viewport={"width":1200,"height":900})
                page.add_init_script(TRACE)
                reset()
                page.goto(url+"/dashboard")
                page.locator("#open-cockpit").click()
                page.wait_for_function("!document.querySelector('#forward').disabled")
                page.locator("#cockpit-settings").click()
                toggle=page.locator("#cockpit-avoidance")
                if (toggle.get_attribute("aria-pressed")=="true")!=avoid:
                    toggle.click()
                page.locator("#cockpit-speed").evaluate("(e)=>{e.value='1';e.dispatchEvent(new Event('input',{bubbles:true}));e.blur()}")
                page.locator("#settings-close").click()
                page.locator("#forward").focus()
                page.keyboard.down("w")
                wait(page,lambda:state()["pwm"][0]>0,"initial hold moves")
                page.wait_for_timeout(180)
                assert not stopped()
                start=page.evaluate(FIFO)
                page.wait_for_timeout(650)
                wait(page,stopped,"timeout during hidden queue")
                assert page.locator("#forward").evaluate("e=>e.classList.contains('is-held')")
                before_flush=state()
                # User releases before the old queued drives are forwarded.
                page.keyboard.up("w")
                release=page.evaluate("performance.now()")
                queued=page.evaluate("window.__fifo.events.slice()")
                assert any(e["kind"]=="neutral" for e in queued),queued
                replay=False
                first_replay=None
                while page.evaluate("window.__fifo.pending()"):
                    event=page.evaluate("window.__fifo.next()")
                    page.wait_for_timeout(65)
                    if not stopped():
                        replay=True
                        if first_replay is None:
                            first_replay=event
                    assert event["browser_ms"]>=release
                page.evaluate("window.__fifo.restore()")
                wait(page,stopped,"queued neutral eventually stops")
                assert replay == (not avoid), (avoid,first_replay)
                if replay:
                    assert first_replay["kind"]=="drive",first_replay
                    assert any(e["kind"]=="drive" and e["seq"]==first_replay["seq"]
                               and e["browser_ms"]<release for e in queued)
                page.wait_for_timeout(250)
                assert stopped()
                # Positive control: a genuinely new press after neutral can run.
                page.keyboard.down("w")
                wait(page,lambda:state()["pwm"][0]>0,"fresh press must work")
                page.keyboard.up("w")
                wait(page,stopped,"fresh release stops")
                data={"avoid":avoid,"fifo_start_browser_ms":start,
                      "release_observed_browser_ms":release,"before_flush":before_flush,
                      "first_replay":first_replay,"old_drive_replayed":replay,
                      "fifo":page.evaluate("window.__fifo.events.slice()"),
                      "browser":page.evaluate("window.__leaseLabTrace()"),
                      "simulator":get("/api/trace")}
                assert not data["browser"]["dropped"] and not data["simulator"]["dropped"]
                name="manual_plain" if not avoid else "manual_avoid"
                (output/(name+".json")).write_text(json.dumps(data,indent=2),encoding="utf-8")
                summary.append(dict(case=name,old_drive_replayed=replay,
                                    fresh_press_works=True,phase_before_flush=before_flush["phase"],
                                    first_replay=first_replay))
                print("REPRODUCED" if replay else "CONTROL PASS",name,first_replay,flush=True)
                page.close()
        finally:
            browser.close()
            reset()
    (output/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url",default="http://127.0.0.1:8852")
    parser.add_argument("--output",type=Path,default=Path("build/lease-lab-manual-backlog"))
    args=parser.parse_args()
    run(args.url,args.output)
