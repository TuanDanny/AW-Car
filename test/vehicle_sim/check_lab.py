"""Opt-in browser + actual C++ vehicle lab regression. No hardware access."""
import argparse
import csv
import io
import json
import math
from pathlib import Path
import time
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CLEAR = []
ASYMMETRIC = [[1.4,1.45,.1,.1],[1.6,2.1,.15,.15],[1.5,.9,.1,.2]]
BLOCKED = [[1.35,.9,.1,1.2]]
TIGHT = [[1.25,.9,.1,1.2]]
FAULTS = dict(front=False,left=False,right=False,rear=False,spi=False,hold=False,gyro=False)

TRACE = """(() => {
    const events = [];
    let dropped = 0;
    function record(event, fields={}) {
        if (events.length >= 20000) { events.shift(); ++dropped; }
        events.push({event, browser_ms: performance.now(), ...fields});
    }
    window.__leaseLabTrace = () => ({events: events.slice(), dropped,
        diagnostics: window.awcarHoldDiagnostics?.() ?? null});
    window.__leaseLabClear = () => { events.length = 0; dropped = 0; };
    for (const name of ['pointerdown','pointerup','pointercancel','lostpointercapture']) {
        window.addEventListener(name, e => record(name, {
            pointer: e.pointerId, action: e.target.closest?.('[data-action]')?.dataset.action ?? null
        }), true);
    }
    for (const name of ['keydown','keyup']) {
        window.addEventListener(name, e => {
            if (['KeyW','KeyA','KeyS','KeyD','Space'].includes(e.code))
                record(name, {code: e.code, repeat: e.repeat});
        }, true);
    }
    for (const name of ['blur','pagehide','pageshow'])
        window.addEventListener(name, () => record(name));
    document.addEventListener('visibilitychange', () => record('visibilitychange',{hidden:document.hidden}));
    const original = WebSocket.prototype.send;
    WebSocket.prototype.send = function(payload) {
        const result = original.call(this,payload);
        try {
            const x = JSON.parse(payload);
            if (['drive','neutral','stop','status','mode','clearance'].includes(x.t))
                record('ws_send_returned',{kind:x.t, seq:x.hold_seq ?? null,
                    generation:x.generation ?? null, client_ms:x.hold_ms ?? null,
                    action:x.action ?? null, buffered:this.bufferedAmount});
        } catch {}
        return result;
    };
})();"""

def run(url, output):
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1','localhost') or parsed.path not in ('','/') or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Vehicle lab tests require a loopback simulator URL')
    url = url.rstrip('/')
    output.mkdir(parents=True,exist_ok=True)
    def get(path):
        with urlopen(url+path,timeout=3) as response:
            return response.read()
    def settings(**kwargs):
        req = Request(url+'/api/settings',data=json.dumps(kwargs).encode(),
                      headers={'Content-Type':'application/json'},method='POST')
        with urlopen(req,timeout=3) as response:
            assert json.load(response)['ok']
    def state():
        return json.loads(get('/api/state'))
    if state().get('simulator') is not True:
        raise RuntimeError('Refusing control tests without explicit simulator marker')
    def rows():
        return list(csv.DictReader(io.StringIO(get('/api/log.csv').decode())))
    def wait(predicate, label, timeout=5):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if predicate(): return
            time.sleep(.015)
        raise AssertionError(f'{label}: {state()}')
    def stopped():
        s=state()
        return s['pwm']==[0,0] and not s['driver']
    def phase(name):
        return state()['phase']==name
    def seen(name):
        return any(r['phase']==name for r in rows())
    passed=[]
    hazards=[]
    def save(name, browser_trace=None):
        (output/(name+'.csv')).write_bytes(get('/api/log.csv'))
        client = browser_trace if browser_trace is not None else page.evaluate('window.__leaseLabTrace()')
        board = json.loads(get('/api/trace'))
        assert not client['dropped'] and not board['dropped'], 'Trace overflow: evidence incomplete'
        (output/(name+'.trace.json')).write_text(json.dumps({'browser':client,'simulator':board},
            indent=2),encoding='utf-8')
        passed.append(name)
        print('PASS',name,flush=True)

    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':1200,'height':900})
        page.add_init_script(TRACE)
        try:
            page.goto(url+'/dashboard')
            page.locator('#open-cockpit').wait_for()
            def reset(obstacles=CLEAR, faults=None, avoid=True, throttle=30):
                page.keyboard.up('w')
                page.keyboard.up('a')
                page.keyboard.up('s')
                page.keyboard.up('d')
                settings(reset=True,obstacles=obstacles,faults={**FAULTS,**(faults or {})})
                page.wait_for_timeout(650)
                if page.locator('#cockpit').is_hidden(): page.locator('#open-cockpit').click()
                page.wait_for_function("!document.querySelector('#forward').disabled")
                page.locator('#cockpit-settings').click()
                toggle=page.locator('#cockpit-avoidance')
                if (toggle.get_attribute('aria-pressed')=='true')!=avoid:
                    toggle.click()
                page.locator('#cockpit-speed').evaluate("(el, value) => {el.value=String(value);el.dispatchEvent(new Event('input',{bubbles:true}));el.blur()}",throttle)
                page.locator('#settings-close').click()
                page.locator('#forward').focus()
                page.evaluate('window.__leaseLabClear()')
            def press(keys):
                for key in keys: page.keyboard.down(key)
            def release(keys):
                for key in reversed(keys): page.keyboard.up(key)
                wait(stopped,'release stops')
            reset()
            press('w')
            wait(lambda:state()['action']=='forward' and state()['pwm'][0]>0,'long hold begins')
            page.wait_for_timeout(6000)
            s=state()
            assert s['action']=='forward' and s['pwm'][0]>0 and not seen('lease_expired'), s
            assert s['max_drive_gap_us']<250000 and not s['collision_seen'],s
            release('w')
            save('long_hold_6s')
            reset(avoid=False,throttle=1)
            press('w')
            wait(lambda:state()['action']=='forward' and state()['pwm'][0]>0,'plain Manual long hold begins')
            page.wait_for_timeout(6000)
            s=state()
            assert s['action']=='forward' and s['pwm'][0]>0 and not seen('lease_expired'),s
            release('w')
            save('long_hold_manual_off_6s')
            # Same physical touch across a parked search, in desktop and mobile landscape cockpit.
            # Removing the obstacle is the only stimulus that resumes driving.
            for mobile in (False,True):
                page.set_viewport_size({"width":844,"height":390} if mobile else {"width":1200,"height":900})
                reset(TIGHT,{'rear':True},throttle=1)
                selector='#forward'
                button=page.locator(selector)
                button.scroll_into_view_if_needed()
                cdp=page.context.new_cdp_session(page)
                cdp.send('Emulation.setTouchEmulationEnabled',{'enabled':True,'maxTouchPoints':5})
                def point(sel,identifier):
                    box=page.locator(sel).bounding_box()
                    assert box,sel
                    return {'x':box['x']+box['width']/2,'y':box['y']+box['height']/2,'id':identifier}
                forward=point(selector,1)
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[forward]})
                wait(lambda:phase('search_timeout'),'parked while physical touch held',6)
                assert stopped() and button.evaluate("e=>e.classList.contains('is-held')")
                log=rows()
                steps=lambda log:sum(r['phase'] in ('search_step','search_probe','search_reverse') and
                    (i==0 or log[i-1]['phase']!=r['phase']) for i,r in enumerate(log))
                count=steps(log)
                page.wait_for_timeout(1600)
                assert stopped() and steps(rows())==count,'No repeated recovery in an unchanged scene'
                settings(obstacles=CLEAR)
                wait(lambda:state()['action']=='forward' and state()['pwm'][0]>0,'resume without new touch')
                assert button.evaluate("e=>e.classList.contains('is-held')") and not seen('lease_expired')
                cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
                wait(stopped,'touch release after resume')
                save('park_resume_touch_'+('mobile_landscape' if mobile else 'desktop'))
                cdp.detach()

            # Test combined/overlapping steering in desktop and mobile landscape cockpit using real
            # browser touch events and the native Control/reflex fixture.
            for mobile in (False,True):
                page.set_viewport_size({"width":844,"height":390} if mobile else {"width":1200,"height":900})
                reset(throttle=1)
                cdp=page.context.new_cdp_session(page)
                cdp.send('Emulation.setTouchEmulationEnabled',{'enabled':True,'maxTouchPoints':5})
                def selector(a): return '#'+a
                forward,left,right=[point(selector(a),i) for i,a in enumerate(('forward','left','right'),1)]
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[forward]})
                wait(lambda:state()['action']=='forward' and any(state()['pwm']),'touch forward')
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[forward,left]})
                wait(lambda:state()['action']=='forward_left' and any(state()['pwm']),'touch forward left')
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[forward,left,right]})
                wait(lambda:state()['action']=='forward_right' and any(state()['pwm']),'touch forward right')
                cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[left]})
                assert state()['action']=='forward_right'
                cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[right]})
                wait(lambda:state()['action']=='forward' and any(state()['pwm']),'release steering restores forward')
                cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
                wait(stopped,'touch release stops')
                assert not seen('lease_expired')
                save('combined_touch_'+('mobile_landscape' if mobile else 'desktop'))
                cdp.detach()

            page.set_viewport_size({'width':1200,'height':900})
            # Manual spin ignores the opposite side but remains blocked by
            # its own side; when that obstacle clears the same hold resumes.
            for side, opposite, key, wall in (('left','right','a',[[1.22,1.72,.10,.10]]),
                                               ('right','left','d',[[1.22,1.18,.10,.10]])):
                reset(wall,throttle=1)
                i=1 if side=='left' else 2
                j=3-i
                s=state();assert 0<s['sensors'][i]<=500 and s['sensors'][j]>500,s
                other='d' if key=='a' else 'a'
                press(other)
                wait(lambda:state()['action']==opposite and any(state()['pwm']),'manual spin opposite near')
                release(other)
                save('manual_spin_'+opposite+'_opposite_near')
                reset(wall,throttle=1)
                press(key)
                wait(lambda:phase('guard_blocked'),'manual spin own side blocked')
                assert stopped()
                settings(obstacles=CLEAR)
                wait(lambda:state()['action']==side and any(state()['pwm']),'manual spin resumes on clear')
                release(key)
                save('manual_spin_'+side+'_guard_resume')

            reset(TIGHT,{'gyro':True,'rear':True},throttle=1)
            press('w')
            wait(lambda:phase('search_timeout'),'MPU missing parked',6)
            assert stopped() and not seen('search_step') and not seen('search_reverse')
            settings(faults={'gyro':False},obstacles=CLEAR)
            wait(lambda:state()['action']=='forward' and any(state()['pwm']),'MPU recovers, stopped survey resumes')
            release('w')
            save('mpu_recovery_same_hold')
            reset(ASYMMETRIC)
            s=state()
            assert s['sensors'][1]>s['sensors'][2]>500 and s['sensors'][0]<=500,s
            press('w')
            wait(lambda:phase('search_settle'),'asymmetric stop')
            wait(lambda:phase('search_step') and state()['action']=='left','farther left first')
            release('w')
            save('farther_left_release_during_step')
            # Mirror around y=1.5 to verify right selection, not screen labels.
            reset([[x,3-y-h,w,h] for x,y,w,h in ASYMMETRIC])
            press('w')
            wait(lambda:phase('search_step') and state()['action']=='right','farther right first')
            page.keyboard.press('Space')
            wait(stopped,'STOP during search')
            page.keyboard.up('w')
            save('farther_right_stop_during_step')
            spin_results=[]
            for direction, obstacles in (('left',ASYMMETRIC),('right',[[x,3-y-h,w,h] for x,y,w,h in ASYMMETRIC])):
                for throttle, target, peak in ((1,864,1210),(50,1107,1350),(100,1350,1350)):
                    reset(obstacles,throttle=throttle)
                    press('w')
                    wait(lambda:seen('search_step'),'spin entry '+direction)
                    wait(lambda:seen('search_step') and any(r['phase']=='search_step' and int(r['left'])*int(r['right'])<0 for r in rows()),'spin PWM')
                    wait(lambda:phase('search_settle') and stopped(),'spin zero')
                    release('w')
                    log=rows(); start=next(i for i,r in enumerate(log) if r['phase']=='search_step')
                    end=next(i for i,r in enumerate(log[start+1:],start+1) if r['phase']!='search_step')
                    step=log[start:end]; powered=[r for r in step if int(r['left'])*int(r['right'])<0]
                    assert step[0]['action']==direction and int(step[0]['driver'])==1,step[0]
                    assert powered and abs(int(powered[0]['left']))==peak,powered
                    assert all(int(r['left'])==-int(r['right']) and target<=abs(int(r['left']))<=peak and (int(r['left'])<0)==(direction=='left') for r in powered)
                    ack=next(r for r in log[start:] if int(r['ack_left'])*int(r['ack_right'])<0)
                    zero=log[end]; assert (int(zero['left']),int(zero['right']),int(zero['driver']))==(0,0,0),zero
                    delta=math.degrees(float(zero['heading'])-float(step[0]['heading']))
                    assert delta!=0 and (delta>0)==(direction=='left'),(direction,delta)
                    spin_results.append(dict(direction=direction,throttle=throttle,entry_ms=int(step[0]['elapsed_ms']),
                        pwm_ms=int(powered[0]['elapsed_ms']),ack_ms=int(ack['elapsed_ms']),zero_ms=int(zero['elapsed_ms']),
                        first_duty=[int(powered[0]['left']),int(powered[0]['right'])],angle_at_zero_deg=delta))
                    save(f'spin_startup_{direction}_{throttle}')
            # Each auto-turn direction is independent, including a missing
            # intended side with a measured obstacle on the opposite side.
            for side, other in [('left','right'),('right','left')]:
                # Front obstacle intersects only the opposite diagonal ray.
                wall=[[1.30,1.06,.10,.49]] if side=='left' else [[1.30,1.45,.10,.49]]
                reset(wall,throttle=1)
                s=state(); i=1 if side=='left' else 2
                assert 200<s['sensors'][0]<=500 and s['sensors'][i]>500 and s['sensors'][3-i]<=500,s
                press('w')
                wait(lambda:seen('search_step'),'measured side opens despite opposite obstacle')
                assert next(r['action'] for r in rows() if r['phase']=='search_step')==side
                release('w')
                save('auto_'+side+'_opposite_near')
                for fault, status in ((True,'no_echo'),('weak','weak_signal'),('unavailable','unavailable')):
                    reset(TIGHT,{side:fault},throttle=1)
                    s=state()
                    assert 200<s['sensors'][0]<=500 and s['sensors'][3-i]<=500,s
                    assert s['sensor_status']['ultrasonic'][side]['status']==status and s['sensors'][i] is None,s
                    press('w')
                    wait(lambda:seen('search_probe'),'opposite near permits intended probe')
                    assert next(r['action'] for r in rows() if r['phase']=='search_probe')==side
                    release('w')
                    save(status+'_'+side+'_opposite_near_probe')
                reset(ASYMMETRIC, {side:True})
                wait(lambda:state()['sensor_status']['ultrasonic'][side]['status']=='no_echo', 'side no echo')
                assert state()['sensors'][2 if other=='right' else 1]>500
                press('w')
                wait(lambda:seen('search_step'),'opposite clear permits spin')
                assert next(row['action'] for row in rows() if row['phase']=='search_step')==other
                release('w')
                save('missing_'+side+'_opposite_clear_turn')
                # Test-only fresh sample publication during a powered turn.
                # The other cases above use the regular ray/sonar acquisition.
                scene=ASYMMETRIC if side=='left' else [[x,3-y-h,w,h] for x,y,w,h in ASYMMETRIC]
                for injected_side, mm in [(side,500),(other,500),('front',199),('front',200),('front',201)]:
                    reset(scene,throttle=1)
                    settings(turn_injection=injected_side,turn_injection_mm=mm)
                    press('w')
                    wait(lambda:seen('search_step'),'auto step for injected sample')
                    wait(lambda:any(int(r['turn_injected_us']) for r in rows()),'sample published during powered turn')
                    wait(lambda:phase('search_settle') and stopped(),'bounded step stops')
                    release('w')
                    log=rows(); start=next(i for i,r in enumerate(log) if r['phase']=='search_step')
                    entry=log[start]; assert entry['action']==side,entry
                    injected=next(r for r in log[start:] if int(r['turn_injected_us']))
                    end=next(r for r in log[start+1:] if r['phase']!='search_step')
                    assert int(injected[injected_side+'_raw_mm'])==mm and injected[injected_side+'_control_valid']=='True',injected
                    dt=int(end['elapsed_ms'])-int(entry['elapsed_ms'])
                    assert all(int(end[k])==0 for k in ('left','right','driver')),end
                    if injected_side==side:
                        assert injected['phase']=='search_settle' and end==injected and dt<200,(entry,injected,end)
                    else:
                        assert injected['phase']=='search_step' and int(injected['left'])*int(injected['right'])<0 and 200<=dt<=240,(entry,injected,end)
                    save('auto_'+side+'_injected_'+injected_side+('_'+str(mm) if injected_side=='front' else ''))
                # Geometry: a wall <=200 mm in front intersects the opposite
                # diagonal only. Check measured selection and fail-open probe.
                for mm in (199,200,201):
                    wall=[[1+mm/1000,1.06,.10,.49]] if side=='left' else [[1+mm/1000,1.45,.10,.49]]
                    for probe in (False,True):
                        reset(wall,{side:True} if probe else {},throttle=1)
                        s=state()
                        assert s['sensors'][0]==mm and 0<s['sensors'][3-i]<=500,s
                        assert (s['sensors'][i] is None if probe else s['sensors'][i]>500),s
                        press('w')
                        expected='search_probe' if probe else 'search_step'
                        wait(lambda:seen(expected),'front boundary permits intended turn')
                        first=next(r for r in rows() if r['phase']==expected)
                        assert first['action']==side and int(first['front_raw_mm'])==mm,first
                        release('w')
                        save(f'auto_{side}_front_{mm}_'+('probe' if probe else 'measured'))
            reset(BLOCKED,{'rear':True})
            press('w')
            wait(lambda:phase('search_settle'),'blocked search')
            settings(faults={'front':True})
            wait(lambda:state()['action']=='forward' and state()['sensor_status']['ultrasonic']['front']['status']=='no_echo','fresh no echo resume')
            release('w')
            save('front_no_echo_after_stop')
            reset(TIGHT,{'rear':True})
            press('w')
            wait(lambda:seen('search_reverse'),'unavailable rear permits a bounded reverse')
            wait(lambda:phase('search_timeout'),'three-second timeout',5)
            log=rows()
            assert stopped() and sum(row['phase']=='search_reverse' and (i==0 or log[i-1]['phase']!='search_reverse')
                                     for i,row in enumerate(log))==1
            release('w')
            save('bounded_search_timeout_no_rear')
            reset(TIGHT)
            press('w')
            wait(lambda:phase('search_reverse'),'fresh valid rear permits reverse',4)
            settings(faults={'rear':True})
            # Fault publication may finish after the bounded 150 ms step. The
            # native test checks a fault actually arriving during the step.
            wait(lambda:state()['sensor_status']['tof_status']!=0,'rear fault sampled')
            wait(lambda:phase('search_timeout'),'bounded recovery despite rear fault',5)
            assert stopped() and not seen('search_blocked')
            release('w')
            save('automatic_reverse_with_rear_fault')
            # Real dashboard mapping 1/50/100 -> duty 64/82/100. Capture the
            # signed reverse output, not a claim that a loaded motor moved.
            for throttle,duty,peak in [(1,864,1210),(50,1107,1350),(100,1350,1350)]:
                reset(TIGHT,{'rear':True},throttle=throttle)
                press('w')
                wait(lambda:phase('search_reverse') and state()['pwm'][0]<0,'boosted reverse starts')
                wait(lambda:phase('search_timeout'),'bounded reverse ends',5)
                reverse=[r for r in rows() if r['phase']=='search_reverse' and int(r['left'])<0]
                assert reverse and all(-peak<=int(r['left'])<=-duty and r['left']==r['right'] for r in reverse),reverse
                # CSV is sampled; at full throttle peak equals base. At other
                # settings at least one sampled command must exceed base.
                if throttle<100: assert min(int(r['left']) for r in reverse)<-duty,reverse
                assert stopped()
                release('w')
                save('reverse_throttle_'+str(throttle))
            for event in ('release','stop','ack'):
                reset(TIGHT,{'rear':True})
                press('w')
                wait(lambda:phase('search_reverse') and state()['pwm'][0]<0,'reverse interrupt starts')
                if event=='release': release('w')
                elif event=='stop': page.keyboard.press('Space')
                else:
                    settings(faults={'spi':True})
                    wait(lambda:seen('ack_lost'),'reverse ACK lost')
                    settings(faults={'spi':False})
                wait(stopped,'reverse interrupt zero')
                page.wait_for_timeout(350)
                assert stopped()
                page.keyboard.up('w')
                save('reverse_interrupt_'+event)
            # Each simulated quality remains distinct in the real dashboard,
            # but all unusable measurements permit the related manual action.
            for sensor,key,action in [('front','w','forward'),('left','a','left'),
                                      ('right','d','right'),('rear','s','backward')]:
                for fault,quality,code in [(True,'no_echo',-3),('weak','weak_signal',2),
                                           ('unavailable','unavailable',-5),('stale','stale',-6)]:
                    reset()
                    settings(faults={sensor:fault})
                    if sensor=='rear':
                        wait(lambda:state()['sensor_status']['tof_status']==code,'VL quality '+str(fault))
                        wait(lambda:page.locator('#sensor-range').inner_text()=='—','VL hides invalid mm')
                        label={-3:'Chưa thấy cảm biến',2:'Tín hiệu yếu',-5:'Lỗi đọc',-6:'Dữ liệu quá hạn'}[code]
                        wait(lambda:page.locator('#sensor-range-state').inner_text()==label,'VL diagnostic '+label)
                    else:
                        wait(lambda:state()['sensor_status']['ultrasonic'][sensor]['status']==quality,'sonar quality '+quality)
                        wait(lambda:page.locator('#sonar-'+sensor).inner_text()=='—','sonar hides invalid mm')
                        label={'no_echo':'Không có phản hồi ECHO','weak_signal':'Tín hiệu yếu',
                               'unavailable':'Không có mẫu hợp lệ','stale':'Mẫu quá hạn'}[quality]
                        wait(lambda:page.locator('#sonar-'+sensor+'-state').inner_text()==label,'sonar diagnostic '+label)
                    press(key)
                    wait(lambda:state()['action']==action and any(state()['pwm']),sensor+' fault permits '+action)
                    release(key)
                    save('manual_'+sensor+'_'+quality)
            # Physical obstacle remains in place: fail-open is NOT collision protection.
            reset(BLOCKED)
            press('w')
            wait(lambda:phase('search_settle'),'hazard case stopped first')
            settings(faults={'front':'unavailable'})
            wait(lambda:state()['action']=='forward' and any(state()['pwm']),'unavailable front resumes')
            wait(lambda:state()['collision_seen'],'expected fail-open collision',8)
            release('w')
            hazard='expected_hazard_front_fault_collision'
            (output/(hazard+'.csv')).write_bytes(get('/api/log.csv'))
            hazards.append(hazard)
            print('EXPECTED HAZARD',hazard,flush=True)
            reset()
            press('w')
            wait(lambda:state()['pwm'][0]>0,'ack case starts')
            settings(faults={'spi':True})
            wait(lambda:seen('ack_lost'),'ACK loss recorded')
            wait(stopped,'ACK loss cuts duty')
            settings(faults={'spi':False})
            page.wait_for_timeout(350)
            assert stopped()
            page.keyboard.up('w')
            save('ack_loss_no_replay')
            reset()
            press('w')
            wait(lambda:state()['pwm'][0]>0,'lease case starts')
            errors=state()['spi_errors']
            settings(faults={'hold':True})
            wait(lambda:seen('lease_expired'),'lease expiry recorded')
            wait(stopped,'lease expiry cuts duty')
            expired=next(r for r in rows() if r['phase']=='lease_expired')
            lease_cut_us=max(1000,int(expired['elapsed_ms'])*1000)-int(expired['receive_us'])
            assert 250000<=lease_cut_us<=300000 and all(int(expired[k])==0 for k in ('left','right','driver')),expired
            print('SIM last receive to zero command/driver:',lease_cut_us,'us',flush=True)
            s=state()
            assert s['spi_errors']==errors and s['dropped_holds']>0,s
            settings(faults={'hold':False})
            page.wait_for_timeout(350)
            assert stopped()
            page.keyboard.up('w')
            save('hold_loss_with_healthy_spi')
            # Model a hidden FIFO below WebSocket.send: the browser sees no
            # bufferedAmount and keeps its 50 ms timer, but no frame reaches
            # the simulated server until the FIFO is released. Preserve order
            # for ALL frames, including STATUS/neutral; not an RF/HTTPD test.
            reset()
            press('w')
            wait(lambda:state()['pwm'][0]>0,'queued receive case starts')
            errors=state()['spi_errors']
            start=page.evaluate('''() => {
              const original=WebSocket.prototype.send, queued=[];
              WebSocket.prototype.send=function(payload) { queued.push([this,payload]); };
              window.__flushHoldTest=()=>{
                WebSocket.prototype.send=original;
                const drives=queued.map(([,p])=>JSON.parse(p)).filter(p=>p.t==='drive');
                for(const [ws,payload] of queued) original.call(ws,payload);
                return {frames:queued.length, driveSeq:drives.map(p=>p.hold_seq)};
              };
              return performance.now();
            }''')
            page.wait_for_timeout(340)
            wait(lambda:seen('lease_expired'),'hidden FIFO causes receiver timeout')
            assert stopped() and state()['spi_errors']==errors
            local=page.evaluate('window.awcarHoldDiagnostics()')
            sends=[e for e in local['events'] if e['event']=='send' and e['ms']>=start]
            assert len(sends)>=4 and all(e['gapMs'] is not None and e['gapMs']<250 for e in sends),sends
            assert page.locator('#forward').evaluate("e=>e.classList.contains('is-held')"),local
            flushed=page.evaluate('window.__flushHoldTest()')
            assert len(flushed['driveSeq'])>=4,flushed
            page.wait_for_function("window.awcarHoldDiagnostics().lastEnd?.reason==='lease_expired'")
            page.wait_for_timeout(350)
            assert stopped(),'delayed FIFO must not revive expired reflex hold'
            page.keyboard.up('w')
            expired=next(r for r in rows() if r['phase']=='lease_expired')
            queue_cut=int(expired['elapsed_ms'])*1000-int(expired['receive_us'])
            assert 250000<=queue_cut<=300000,expired
            print('SIM hidden FIFO:',flushed,'browser max gap ms',max(e['gapMs'] for e in sends),
                  'receive-to-zero us',queue_cut,flush=True)
            save('hidden_fifo_lease_no_replay')
            for avoid in (False,True):
                reset(avoid=avoid)
                for keys,action in [('w','forward'),('s','backward'),('a','left'),('d','right'),
                                    ('wa','forward_left'),('wd','forward_right'),
                                    ('sa','backward_left'),('sd','backward_right')]:
                    press(keys)
                    wait(lambda:state()['action']==action and any(state()['pwm']),action)
                    release(keys)
                save('all_directions_'+('avoid_on' if avoid else 'avoid_off'))
            reset()
            press('w')
            wait(lambda:state()['pwm'][0]>0,'disconnect case starts')
            before_close=page.evaluate('window.__leaseLabTrace()')
            before_close['capture_boundary']='before deliberate page.close(); server trace records disconnect'
            page.close()
            wait(stopped,'WS disconnect stops')
            save('websocket_disconnect', before_close)
        finally:
            browser.close()
            settings(faults=FAULTS,reset=True)
    (output/'summary.json').write_text(json.dumps({'passed':passed,'expected_hazards':hazards,'spin_startup':spin_results},indent=2),encoding='utf-8')
    print(f'PASS {len(passed)} browser vehicle scenes; {len(hazards)} expected hazards reproduced')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:8788')
    parser.add_argument('--output',type=Path,default=ROOT/'build/vehicle-sim-test')
    args=parser.parse_args()
    run(args.url,args.output)
