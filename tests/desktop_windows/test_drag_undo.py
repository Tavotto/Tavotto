"""#542 第 8 项：真 WebView2 里的拖动，与撤销 / 重做。

浏览器 Playwright 早就量过拖动（`web/e2e/drag-gesture-lifecycle.spec.ts`），这里补的是
**同一件事在真壳的 WebView2 里**：指针事件经 CDP 进渲染进程、命中层与手势状态机在
WebView2 的合成器下跑、⌃Z / ⌃⇧Z 在壳里没被菜单加速键表吞掉之前先到 keydown。

主语：对象 `[data-object-id]` 在视口里的矩形。拖动后它移开，撤销回到**逐像素**原位，
重做回到**逐像素**拖后的位置——吸附会让落点与指针位移差几像素，所以拖动那一步只判
「明显移开」，精确的判据放在撤销 / 重做上（它们回放的是记录下来的状态，没有吸附）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from _canvas import place_figure, rect
from _webdriver import KEY_CONTROL, KEY_ESCAPE, KEY_SHIFT
from support.installed_render import panel_drag_summary


def _same(a: dict, b: dict, tol: float = 1.0) -> bool:
    return all(abs(a[k] - b[k]) <= tol for k in ("x", "y", "w", "h"))


def test_drag_then_undo_and_redo_in_the_real_webview(desktop_app, project_dir):
    d = desktop_app.launch("--open", str(project_dir))
    oid = place_figure(d, "Fig2_yield.pdf")
    r0 = d.wait_js(
        "const e = document.querySelector('[data-object-id=\"' + CSS.escape(arguments[0]) + '\"]');"
        " const r = e && e.getBoundingClientRect(); return r && r.width > 20 ? {x:r.x,y:r.y,w:r.width,h:r.height} : null",
        oid,
        what="对象有了尺寸",
    )
    cx, cy = r0["x"] + r0["w"] / 2, r0["y"] + r0["h"] / 2
    d.drag(cx, cy, cx + 140, cy + 90)

    r1 = d.wait_js(
        "const e = document.querySelector('[data-object-id=\"' + CSS.escape(arguments[0]) + '\"]');"
        " const r = e.getBoundingClientRect();"
        " return (r.x - arguments[1] > 100 && r.y - arguments[2] > 60) ? {x:r.x,y:r.y,w:r.width,h:r.height} : null",
        oid,
        r0["x"],
        r0["y"],
        timeout=10,
        what="拖动之后对象向右下移开（> 100 / > 60 px）",
    )

    d.chord(KEY_CONTROL, "z")
    d.wait_js(
        "const e = document.querySelector('[data-object-id=\"' + CSS.escape(arguments[0]) + '\"]');"
        " const r = e.getBoundingClientRect(); const o = arguments[1];"
        " return Math.abs(r.x-o.x) <= 1 && Math.abs(r.y-o.y) <= 1 && Math.abs(r.width-o.w) <= 1",
        oid,
        r0,
        timeout=10,
        what=f"Ctrl+Z 之后回到原位 {r0}",
    )

    d.chord(KEY_CONTROL, KEY_SHIFT, "z")
    d.wait_js(
        "const e = document.querySelector('[data-object-id=\"' + CSS.escape(arguments[0]) + '\"]');"
        " const r = e.getBoundingClientRect(); const o = arguments[1];"
        " return Math.abs(r.x-o.x) <= 1 && Math.abs(r.y-o.y) <= 1 && Math.abs(r.width-o.w) <= 1",
        oid,
        r1,
        timeout=10,
        what=f"Ctrl+Shift+Z 之后回到拖后的位置 {r1}",
    )
    assert _same(rect(d, oid), r1)


# Keep per-frame data for drift checks on a fixed runner. CI checks selection,
# movement and undo on every repetition without imposing a shared-host time budget.
AWAIT_PANEL_FIT = r"""
// Wait for the initial fit after placement. A new viewport transform must not
// count as panel movement. This check runs before the first measured input.
const el = document.querySelector('[data-object-id]');
let last, count = 0;
window.__panelFit = false;
function check() {
  if (!el?.isConnected) return;
  const r = el.getBoundingClientRect();
  count = r.width > 20 && last && ['x','y','width','height'].every(k => r[k] === last[k]) ? count + 1 : 0;
  last = r;
  if (count >= 3) window.__panelFit = true;
  else requestAnimationFrame(check);
}
requestAnimationFrame(check);
"""

ARM_DRAG = r"""
// The single-figure editor paints an outline even when it hides resize handles.
// An outline from hovering is a different visual state and must not count here.
const panels = document.querySelectorAll('[data-object-id]');
const panel = panels[0];
if (panels.length !== 1 || panel.dataset.objectId !== arguments[0] || document.querySelector('[data-selected-panel-outline], [data-snap-line]'))
  throw new Error('expected one deselected panel');
const box = panel.getBoundingClientRect();
const stats = {moves: [], frames: [], tasks: null};
const listeners = new AbortController();
const capture = {capture:true, signal:listeners.signal};
let id, down, firstMove, up, frameId, tasks;
if (PerformanceObserver.supportedEntryTypes.includes('longtask')) {
  stats.tasks = [];
  const record = entries => {
    for (const e of entries) stats.tasks.push([e.startTime, e.duration]);
  };
  tasks = new PerformanceObserver(list => record(list.getEntries()));
  tasks.observe({type:'longtask'});
}
window.__dragSample = null;
function finish(problem) {
  cancelAnimationFrame(frameId);
  clearTimeout(timer);
  listeners.abort();
  if (tasks) {
    for (const e of tasks.takeRecords()) stats.tasks.push([e.startTime, e.duration]);
    tasks.disconnect();
  }
  window.__dragSample = {...stats, down, firstMove, up, problem};
}
function selected() {
  const outlines = document.querySelectorAll('[data-selected-panel-outline]');
  if (outlines.length !== 1) return false;
  const mark = outlines[0];
  if (mark.dataset.selectedPanelOutline !== panel.dataset.objectId) return false;
  if (mark.localName !== 'rect' || !mark.checkVisibility({opacityProperty:true,visibilityProperty:true}))
    return false;
  const r = mark.getBoundingClientRect();
  const color = getComputedStyle(mark);
  return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 &&
    r.x < innerWidth && r.y < innerHeight && color.stroke !== 'none' &&
    parseFloat(color.strokeWidth) > 0 && parseFloat(color.strokeOpacity) > 0;
}
// At the page centre a short first move can legitimately keep the panel
// snapped in place. Record a newly visible guide separately from displacement.
function visibleGuide() {
  for (const line of document.querySelectorAll('[data-snap-line] > line')) {
    const r = line.getBoundingClientRect();
    if (Math.max(r.width, r.height) <= 1 || r.right <= 0 || r.bottom <= 0 ||
        r.x >= innerWidth || r.y >= innerHeight) continue;
    const s = getComputedStyle(line);
    if (s.stroke !== 'none' && parseFloat(s.strokeWidth) > 0 && parseFloat(s.strokeOpacity) > 0 &&
        line.checkVisibility({opacityProperty:true,visibilityProperty:true})) return true;
  }
  return false;
}
function frame(ts) {
  if (document.visibilityState !== 'visible' || !panel.isConnected)
    return finish('panel or document disappeared');
  // Record callback timestamp *and* the time geometry became observable. The
  // animation timestamp can precede input delivery. Neither proves physical scanout.
  if (stats.selectionMs == null && selected()) stats.selectionMs = performance.now() - down;
  const r = panel.getBoundingClientRect();
  const dx = r.x - box.x, dy = r.y - box.y;
  if (Math.abs(r.width-box.width) > 1 || Math.abs(r.height-box.height) > 1 ||
      (firstMove == null && (Math.abs(dx) > 1 || Math.abs(dy) > 1)))
    return finish('viewport changed during drag');
  const observed = performance.now();
  if (firstMove != null && stats.dragMs == null && dx > 1 && dy > 1)
    stats.dragMs = observed - firstMove;
  if (firstMove != null && stats.feedbackMs == null) {
    if (stats.dragMs != null) {
      stats.feedbackMs = stats.dragMs;
      stats.feedback = 'motion';
    } else if (visibleGuide()) {
      stats.feedbackMs = performance.now() - firstMove;
      stats.feedback = 'guide';
    }
  }
  stats.frames.push([ts, observed, dx, dy]);
  if (up != null) {
    frameId = requestAnimationFrame(() => finish(null));
  } else {
    frameId = requestAnimationFrame(frame);
  }
}
window.addEventListener('pointerdown', e => {
  if (!e.isTrusted || !panel.contains(e.target) || e.button !== 0 || down != null)
    return finish('unexpected press');
  id = e.pointerId;
  down = e.timeStamp;
  stats.pressDeliveryMs = performance.now() - down;
  frameId = requestAnimationFrame(frame);
}, capture);
window.addEventListener('pointermove', e => {
  if (!e.isTrusted || e.pointerId !== id || !(e.buttons & 1) || up != null) return;
  firstMove ??= e.timeStamp;
  stats.moves.push([e.timeStamp, performance.now(), e.clientX, e.clientY]);
}, capture);
window.addEventListener('pointerup', e => {
  if (e.isTrusted && e.pointerId === id) up = e.timeStamp;
}, capture);
window.addEventListener('pointercancel', () => finish('cancelled'), capture);
const timer = setTimeout(() => finish('incomplete drag'), 10000);
return {x:box.x + box.width/2, y:box.y + box.height/2};
"""


def test_select_and_move_a_panel_in_webview(desktop_app, project_dir):
    d = desktop_app.launch("--open", str(project_dir))
    oid = place_figure(d, "Fig2_yield.pdf")
    d.wait_js(
        "const el = document.querySelector('[data-object-id]');"
        "return el?.getBoundingClientRect().width > 20 && !!document.querySelector('[data-selected-panel-outline]')",
        what="placed panel and selection outline",
    )
    d.js(AWAIT_PANEL_FIT)
    d.wait_js("return window.__panelFit", what="initial panel fit")
    target = os.environ.get("TAVOTTO_DW_ARTIFACTS")
    count = 60 if os.environ.get("TAVOTTO_DW_GESTURES") == "1" else 3
    samples = []
    result = {
        "sha": os.environ.get("GITHUB_SHA"),
        "environment": d.js(
            "return {ua:navigator.userAgent, width:innerWidth, height:innerHeight,"
            "dpr:devicePixelRatio, cores:navigator.hardwareConcurrency,"
            "reduced:matchMedia('(prefers-reduced-motion: reduce)').matches}"
        ),
        "clock": "trusted down / first move to visible guide or geometry at rAF, ms, excludes display",
        "frames": ["animation_ms", "observed_ms", "panel_dx_px", "panel_dy_px"],
        "moves": ["event_ms", "delivery_ms", "x_px", "y_px"],
        "expected": count,
        "samples": samples,
    }
    try:
        for _ in range(count):
            d.chord(KEY_ESCAPE)
            d.wait_js(
                "return !document.querySelector('[data-selected-panel-outline]')",
                what="cleared selection",
            )
            start = rect(d, oid)
            point = d.js(ARM_DRAG, oid)
            x, y = point["x"], point["y"]
            d.drag(x, y, x + 120, y + 84, steps=24, ms=384)
            row = d.wait_js("return window.__dragSample", what="trusted drag sample")
            samples.append(row)
            assert not row["problem"], row
            assert row["moves"] and row.get("firstMove") is not None, "no trusted pointer movement"
            assert row["down"] <= row["firstMove"] <= row["up"]
            assert row.get("selectionMs") is not None and row.get("dragMs") is not None, row
            assert row.get("feedbackMs") is not None and row["feedback"] in ("motion", "guide")
            end = rect(d, oid)
            assert end["x"] - start["x"] > 90 and end["y"] - start["y"] > 55, end
            d.chord(KEY_CONTROL, "z")
            d.wait_js(
                "const r = document.querySelector('[data-object-id]').getBoundingClientRect();"
                "return Math.abs(r.x-arguments[0].x)<=1 && Math.abs(r.y-arguments[0].y)<=1",
                start,
                what="undo before the next drag",
            )
            assert _same(rect(d, oid), start)
            row["undo"] = True
        result["summary"] = panel_drag_summary(samples)
        result["complete"] = True
        print("Panel selection and drag", result["summary"])
    finally:
        if target:
            out = Path(target)
            out.mkdir(parents=True, exist_ok=True)
            (out / "panel-drag.json").write_text(json.dumps(result), encoding="utf-8")
