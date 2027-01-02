"""Exercise real PanelView, ElementTree, LegendCard and ElementInspector in Chromium."""
import json, sys, time, traceback, os, hashlib
from pathlib import Path
from playwright.sync_api import sync_playwright
base=Path(__file__).resolve().parent
def log(*args):
    print(*args,flush=True)
def state(page):
    return page.evaluate("""()=>{
      const entries=[...document.querySelectorAll('[data-el]')].map(n=>[n.dataset.el,n.getAttribute('aria-expanded')])
      return {entries,display:document.querySelector('[data-display]')?.dataset.display,selected:proof.selected(),
        legend:[...document.querySelectorAll('[data-legend-entry]')].map(n=>n.dataset.legendEntry),
        role:proof.previewTargets(),fields:[...document.querySelectorAll('#inspector [data-prop]')].map(n=>n.dataset.prop),
        color:[...document.querySelectorAll('#inspector [data-color-hex]')].map(n=>n.outerHTML.slice(0,200)) }
    }""")
def snapshot(page):
    return page.evaluate("""()=>{
      const svg=document.querySelector('[data-element-svg] svg')
      const all=[...svg.querySelectorAll('[id]')].filter(n=>n.id.includes('.bar_'))
      function bounds(node){
        const r=node.getBoundingClientRect()
        return [r.x,r.y,r.width,r.height]
      }
      const [sx,sy,sw,sh]=bounds(svg)
      const mark=n=>{const path=n.querySelector('path,rect'),[x,y,w,h]=bounds(path)
         const fx=(x+w/2-sx)/sw,fy=(y+h/2-sy)/sh
         return {id:n.id,fill:getComputedStyle(path).fill,box:[x,y,w,h],stack:proof.stack(fx,fy)}
      }
      const boxes=[...document.querySelectorAll('[data-element-outline=selected],[data-element-box=selected]')].map(n=>({
        box:bounds(n), attr:n.getAttribute('d'), path:n.tagName
      }))
      return {select:proof.selected(),series:proof.snap.series,bars:all.map(mark),outline:boxes,
        viewport:[sx,sy,sw,sh],live:proof.previewTargets(),actions:proof.overrides(),renders:proof.renders}
    }""")
def shot(page,key):
    page.screenshot(path=out/f'{key}.png',animations='disabled',timeout=25000)
def render_wait(page):
    page.evaluate('()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok())))')
def open_case(page,name):
    errors=[]
    page.on('pageerror',lambda e:(errors.append(str(e)),log("ERROR",str(e)[:350])))
    page.on('console',lambda msg:log('console',msg.type,msg.text[:300]) if msg.type in ('error','warning') else None)
    page.on('response',lambda r:log("HTTP",r.status,r.url[:125]) if r.status>=400 else None)
    page.set_default_timeout(10000)
    page.goto('http://127.0.0.1:52733/probe.html?variant='+name,wait_until='domcontentloaded',timeout=150000)
    page.wait_for_function("()=>window.proof!=null",timeout=120000)
    page.wait_for_selector('[data-element-svg] svg',timeout=30000)
    render_wait(page)
    assert not errors,errors
    log("mounted",name,state(page)["display"])
    log("initial",snapshot(page)["live"])
    if name=="vertical-full": shot(page,name+"-initial")
    return errors
def run(pw,variants):
    browser=pw.chromium.launch(headless=True,args=['--disable-dev-shm-usage','--disable-background-networking'])
    log("chromium",browser.version)
    try:
        for name in variants:
            page=browser.new_page(viewport={"width":1510,"height":910},device_scale_factor=1,locale='en-US')
            try:
                errors=open_case(page,name)
                run_case(page,name)
                assert not errors,errors
            except Exception as exc:
                log("case failed",name,repr(exc)[:380])
                shot(page,name+"-failure")
                raise
            finally: page.close(run_before_unload=False)
    finally:
        browser.close()
exec((base/"ui_case.py").read_text())
if __name__=="__main__":
    out=base/sys.argv[1];out.mkdir(exist_ok=True)
    with sync_playwright() as pw: run(pw,sys.argv[2:] or ['vertical-full'])
