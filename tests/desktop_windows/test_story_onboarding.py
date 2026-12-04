"""新手引导（ADR 0229 故事线）在真壳 WebView2 里走一遍：每一站的布局判据 + 每一站的整窗截图。

`web/e2e/story-onboarding.spec.ts` 用 Playwright 起的浏览器量同样的布局；这里量的是**装好的桌面版**：
WebView2 的字体回退、Windows 的滚动条宽度、壳的最小窗口，以及舞台接上内置引擎（这条腿是「无 Python」档，
舞台副本由安装包自带的运行时出图）时的真实样子。

* 全新配置目录：引导自己出现（不点任何入口）；
* 数据路逐站走到收尾：精修站用「跳过这一步」（舞台接没接上引擎都不判红——接不上时引导自己退回快照），
  收尾站点「跳过，直接进入工作台」离开——**不按**收尾主按钮：那会当场弹系统的选文件夹对话框；
* 每一站：左栏不横向溢出；主按钮不用滚动就在视口里、在左栏以内；各站的站名线路上缘一致，内容区上缘一致
  （收尾站的内容区另排，不计）；
* 默认尺寸走一遍，再按句柄把窗口拖到最小（壳的最小窗口 = 1024×680 逻辑像素）重新走一遍；
* `TAVOTTO_DW_ARTIFACTS` 设了就把每一站截下来（文件名带语言、视口尺寸、站序与站名），助手站多一张深色。

输入照本目录的约定：点按经 WebDriver 进这个 WebView 的渲染进程，改尺寸按窗口句柄 `SetWindowPos`，
深色是 CDP `Emulation.setEmulatedMedia`（只进渲染进程），**不注入任何全局输入**。截图是 WebDriver 的
视口截图——WebView 铺满壳的客户区，不含系统标题栏。
"""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

#: 一站里能停多久（舞台接引擎时最慢的一拍是导出：真引擎导出，最多 15 s 后退回快照）
STEP_TIMEOUT_S = 45
#: 第二遍的视口：壳的最小窗口（`src-tauri/src/main.rs` 的 `min_inner_size`，逻辑像素）
MIN_VIEWPORT = (1024, 680)
#: 视口比 `MIN_VIEWPORT` 小这么多（工作区装不下）就跳过第二遍
SMALLER_BY = 24
#: 站数上限（数据路是 开始 → 数据 → 出图 → 精修 → 助手 → 导出 → 收尾）；超过就是走不到头
MAX_STATIONS = 12

STEP = "const s = document.querySelector('[data-story-step]'); return s ? s.getAttribute('data-story-step') : null"
#: 进场动画放完（`data-entered` 落在当前这一站）且主按钮在。**不要求主按钮可按**：有几站的主按钮按设计先灰着
#: （第一站没选路；精修站没动手——舞台没接上引擎、退回离线时一直灰着，那一站靠「跳过这一步」走），
#: 要按哪颗按钮时再等那一颗可按（`_press_when_clickable`）
SETTLED = """
const s = document.querySelector('[data-story-step]')
if (!s || s.getAttribute('data-story-step') !== arguments[0] || !s.hasAttribute('data-entered')) return false
return !!document.querySelector('[data-story-next]')
"""
CLICKABLE = """
const b = document.querySelector(arguments[0])
return !!b && !b.disabled && b.getAttribute('aria-disabled') !== 'true'
"""
#: 记下舞台报给外层的最新进展（`tavotto-stage-progress` 的 `live` / `copy`）：只进日志，不作判据——
#: 看 Windows 冷启动时舞台落在「接引擎」还是「离线」。页面重载后要重新装
STAGE_WATCH = """
if (!window.__dwStage) {
  window.__dwStage = { live: null, copy: false, n: 0 }
  addEventListener('message', (e) => {
    const m = e.data
    if (m && m.type === 'tavotto-stage-progress') window.__dwStage = { live: m.live, copy: !!m.copy, n: window.__dwStage.n + 1 }
  })
}
return true
"""
STAGE_STATE = """
const f = document.querySelector('[data-story-frame]')
const st = window.__dwStage || { live: null, copy: false, n: 0 }
return { hidden: !f || f.hasAttribute('data-hidden'), live: st.live, copy: st.copy, reports: st.n }
"""
#: 舞台状态 → 日志里的说法
STAGE_LABEL = {
    "ready": "接引擎",
    "opening": "接引擎中",
    "failed": "接不上（退回离线）",
    "off": "离线",
    None: "离线（还没收到舞台进展）",
}
MEASURE = """
const r = (s) => { const e = document.querySelector(s); return e ? e.getBoundingClientRect() : null }
const left = document.querySelector('[data-story-left]')
const l = left.getBoundingClientRect()
const btn = r('[data-story-next]')
return {
  route: r('[data-story-route]') ? Math.round(r('[data-story-route]').top) : -1,
  content: Math.round(r('[data-story-step]').top),
  overflowX: left.scrollWidth - left.clientWidth,
  btn: btn && [Math.round(btn.left), Math.round(btn.top), Math.round(btn.right), Math.round(btn.bottom)],
  leftRight: Math.round(l.right),
  vw: window.innerWidth,
  vh: window.innerHeight,
}
"""


def _artifacts() -> Path | None:
    out = os.environ.get("TAVOTTO_DW_ARTIFACTS")
    if not out:
        return None
    d = Path(out) / "story-onboarding"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _shot(d, out: Path | None, name: str) -> None:
    if out is None:
        return
    png = d._call("GET", "/screenshot")
    (out / f"{name}.png").write_bytes(base64.b64decode(png))


def _press(d, css: str) -> None:
    d.click(d.find(css))


def _press_when_clickable(d, css: str, what: str) -> None:
    d.wait_js(CLICKABLE, css, timeout=STEP_TIMEOUT_S, what=what)
    _press(d, css)


def _stage_state(d) -> str:
    st = d.js(STAGE_STATE)
    if st["hidden"]:
        return "关（这一站舞台淡出）"
    label = STAGE_LABEL.get(st["live"], str(st["live"]))
    return f"{label}{'·有副本' if st['copy'] else ''}"


def _wait_step_change(d, before: str | None) -> str:
    return d.wait_js(
        "const s = document.querySelector('[data-story-step]');"
        " const id = s && s.getAttribute('data-story-step'); return id && id !== arguments[0] ? id : null",
        before,
        timeout=STEP_TIMEOUT_S,
        what=f"引导从「{before}」换到下一站",
    )


def _walk(d, out: Path | None, size_label: str) -> list[dict]:
    """从第一站走数据路到收尾站（停在收尾站，不离开）。返回每一站的量值。"""
    d.wait_js(
        "return document.querySelector('[data-story-step]')?.getAttribute('data-story-step') === 'start'",
        timeout=60,
        what="引导第一站（start）",
    )
    d.js(STAGE_WATCH)
    _log_reduced_motion(d)
    lang = d.js("return document.documentElement.lang || 'und'")
    seen: list[dict] = []
    shot = 0

    def settle_and_measure(sid: str) -> dict:
        nonlocal shot
        d.wait_js(SETTLED, sid, timeout=STEP_TIMEOUT_S, what=f"「{sid}」站进场完毕、主按钮在")
        if sid == "assistant":
            _wait_connect_rows(d)
        if sid == "refine":
            # 进站即刻一张（对照：接引擎那一拍画布上是什么），再等副本的图真画出来后取正式那张
            _shot(d, out, f"{lang}-{size_label}-{d.js(VIEWPORT)}-{shot:02d}-refine-enter")
            _wait_refine_figure(d)
        time.sleep(0.3)  # 右边镜头的过渡（不影响左栏的量值，只为截图）
        m = d.js(MEASURE)
        m["id"] = sid
        m["stage"] = _stage_state(d)
        print(f"[story-onboarding] {size_label} {m['vw']}x{m['vh']} {sid}: 舞台 {m['stage']}")
        seen.append(m)
        _shot(d, out, f"{lang}-{size_label}-{m['vw']}x{m['vh']}-{shot:02d}-{sid}")
        shot += 1
        # 每一站当场判，失败信息带上站名与尺寸
        where = f"{size_label} {m['vw']}×{m['vh']}「{sid}」站"
        assert m["overflowX"] <= 1, f"{where}：左栏横向溢出 {m['overflowX']} px"
        bx0, by0, bx1, by1 = m["btn"]
        assert by0 >= 0 and by1 <= m["vh"], (
            f"{where}：主按钮 {m['btn']} 不在视口 0..{m['vh']} 以内（要滚动才看得见）"
        )
        assert bx0 >= 0 and bx1 <= m["leftRight"] + 1, (
            f"{where}：主按钮 {m['btn']} 超出左栏右缘 {m['leftRight']}"
        )
        return m

    settle_and_measure("start")
    _press(d, '[data-story-option="data"]')  # 选路只是选中；主按钮「继续」才换站
    _press_when_clickable(d, "[data-story-next]", "第一站选了数据路、主按钮可按")
    sid = _wait_step_change(d, "start")
    for _ in range(MAX_STATIONS):
        settle_and_measure(sid)
        if sid == "finish":
            break
        if sid == "assistant":
            _log_connect_rows(d, out, f"{lang}-{size_label}")
        if sid == "assistant" and out is not None and size_label == "default":
            _dark_shot(
                d, out, f"{lang}-{size_label}-{seen[-1]['vw']}x{seen[-1]['vh']}-assistant-dark"
            )
        if sid == "refine":
            # 不等主按钮：没接上引擎（离线）时它按设计一直灰着
            _press_when_clickable(d, "[data-story-skip-step]", "精修站：「跳过这一步」可点")
        elif sid == "export":
            # 「导出」：按下后主按钮换成「继续」
            _press_when_clickable(d, "[data-story-next]", "导出站：「导出」可按")
            d.wait_js(
                "const b = document.querySelector('[data-story-next]');"
                " return !!b && !b.disabled && /继续|Continue/.test(b.innerText)",
                timeout=STEP_TIMEOUT_S,
                what="导出站：主按钮换成「继续」",
            )
            _press(d, "[data-story-next]")
        else:
            if sid == "figure":
                # 精修站的取景轨迹从按下出图站的主按钮之前开始记（页面里自己逐帧记，外层淡入那一瞬也抓得到）
                d.js(TRACE_RECORDER, REFINE_TRACE)
            _press_when_clickable(d, "[data-story-next]", f"「{sid}」站主按钮可按")
        sid = _wait_step_change(d, sid)
    else:
        raise AssertionError(f"{MAX_STATIONS} 站内没走到收尾：{[m['id'] for m in seen]}")

    # 各站量值与舞台状态一并留档（先写再判）
    if out is not None:
        (out / f"{lang}-{size_label}-stations.json").write_text(
            json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    # 同一窗口、同一语言下各站的站名线路排法一致；内容区上缘一致（收尾站另排）
    routes = {m["id"]: m["route"] for m in seen}
    assert len(set(routes.values())) == 1, f"{size_label}：各站站名线路上缘不一致 {routes}"
    contents = {m["id"]: m["content"] for m in seen if m["id"] != "finish"}
    assert len(set(contents.values())) == 1, f"{size_label}：各站内容区上缘不一致 {contents}"
    return seen


#: 助手站连接区第一层的行（`data-connect-starter` / `data-connect-row` 之类的锚点）与能力表里的厂商：只进日志，不作判据
#: （Lab 打包版里第一层只出现「其他接口」一行，查是能力表里没有厂商还是界面没画出来）
CONNECT_PROBE = """
const done = arguments[arguments.length - 1]
const body = document.querySelector('[data-story-connect] [data-connect-layer-body]')
const rows = body ? [...body.children].map((li) => {
  const a = [...li.attributes].filter((x) => x.name.startsWith('data-')).map((x) => x.name + '=' + x.value).join(' ')
  const b = li.querySelector('[data-connect-anchor], [data-anchor]')
  return (a || li.tagName) + (b ? ' / ' + [...b.attributes].filter((x) => x.name.startsWith('data-')).map((x) => x.name + '=' + x.value).join(' ') : '') + ' :: ' + li.innerText.trim().slice(0, 40)
}) : null
fetch('/api/ai/capabilities').then((r) => r.json().then((j) => ({ status: r.status, j }))).then(({ status, j }) => done({
  rows,
  status,
  vendors: (j.vendors || []).map((v) => v.id + '[' + v.region + ':' + (v.methods || []).map((m) => m.kind).join('+') + (v.available ? '' : ':unavailable') + ']'),
  locale_region: j.locale_region,
  keys: Object.keys(j),
}), (e) => done({ rows, error: String(e) }))
"""


VIEWPORT = "return window.innerWidth + 'x' + window.innerHeight"
#: 精修站正式截图前等舞台的图真画出来（接引擎时是副本的图）的上限：超时不判红，只记日志
REFINE_FIGURE_WAIT_S = 25.0
#: 舞台已经定了接不接引擎（不在 opening），画布上有画好的图（svg / 位图、没有占位、不在「收起旧图」那一拍），也没有
#: 换图源时钉住的那一帧（`figureHold.ts`）→ 回舞台状态；否则 null
REFINE_FIGURE = """
const st = window.__dwStage || {}
if (st.live == null || st.live === 'opening') return null
const f = document.querySelector('iframe[src*="stage=1"]')
const doc = f && f.contentDocument
if (!doc || doc.querySelector('[data-stage-figure-hold]')) return null
const ok = [...doc.querySelectorAll('[data-object-id] [data-display]')].some((d) =>
  !!d.querySelector('[data-element-svg], img') && !d.querySelector('[data-runtime-placeholder]')
  && (!d.firstElementChild || d.firstElementChild.style.opacity !== '0'))
return ok ? st.live : null
"""


#: 精修站的取景轨迹（只进日志，用来分清取景为什么拖到图画出来才落定）：舞台缩放胶囊、舞台状态、外层舞台窗口是否已淡入、
#: 画布上图的屏幕宽度、右栏左缘、有没有钉住的那一帧
REFINE_TRACE = """
const f = document.querySelector('iframe[src*="stage=1"]')
const doc = f && f.contentDocument
const win = document.querySelector('[data-story-window]')
const st = window.__dwStage || {}
const step = document.querySelector('[data-story-step]')
const zoom = doc && ((doc.querySelector('[data-zoom-menu]') || {}).textContent || '').match(/(\\d+)%/)
const objs = doc ? [...doc.querySelectorAll('[data-canvas-stage] [data-object-id]')].map((e) => Math.round(e.getBoundingClientRect().width)).join('/') : ''
const ins = doc && doc.querySelector('[data-inspector-panel]')
const held = doc && doc.querySelector('[data-stage-figure-hold]')
const widths = doc ? [...doc.querySelectorAll('[data-canvas-stage] [data-object-id]')].map((e) => e.getBoundingClientRect().width) : []
// 用户看到的那张图的宽：钉住那一帧在时是它（盖在原图的位置与外框上），否则是画布上最大的那个对象
const seen = held ? held.getBoundingClientRect().width : (widths.length ? Math.max(...widths) : 0)
return [
  'step=' + (step ? step.getAttribute('data-story-step') + (step.hasAttribute('data-entered') ? '*' : '') : '-'),
  'z=' + (zoom ? zoom[1] : '-'),
  'live=' + st.live,
  'shown=' + (win ? win.style.opacity !== '0' : '-'),
  'figW=' + objs,
  'seenW=' + Math.round(seen),
  'insL=' + (ins ? Math.round(ins.getBoundingClientRect().left) : '-'),
  'hold=' + !!(doc && doc.querySelector('[data-stage-figure-hold]')),
].join(' ')
"""


#: 页面里自己逐帧（16 ms）记取景轨迹的每一次变化，带毫秒时刻（从按下出图站主按钮之前起）；30 s 后自停。
#: `arguments[0]` 是一帧的取样脚本（`REFINE_TRACE`）
TRACE_RECORDER = """
const sample = new Function(arguments[0])
if (window.__dwTrace) clearInterval(window.__dwTrace.id)
const t0 = performance.now()
const tr = { lines: [], last: '' }
tr.id = setInterval(() => {
  let line
  try { line = sample() } catch (e) { line = 'err ' + e }
  if (line !== tr.last) { tr.lines.push(Math.round(performance.now() - t0) + 'ms ' + line); tr.last = line }
  if (performance.now() - t0 > 30000) clearInterval(tr.id)
}, 16)
window.__dwTrace = tr
return true
"""
TRACE_DUMP = (
    "const tr = window.__dwTrace; if (!tr) return null; clearInterval(tr.id); return tr.lines"
)


def _wait_refine_figure(d) -> None:
    """等精修站舞台的图画出来（最多 `REFINE_FIGURE_WAIT_S` 秒，超时只记日志），再看 1.5 s，然后把页面里记下的取景轨迹打进日志。"""
    started = time.monotonic()
    live = None
    while time.monotonic() - started < REFINE_FIGURE_WAIT_S:
        try:
            live = d.js(REFINE_FIGURE)
        except Exception:  # noqa: BLE001 - 只是取证
            live = None
        if live:
            break
        time.sleep(0.1)
    if live:
        print(
            f"[story-onboarding] 精修站舞台的图 {time.monotonic() - started:.1f} s 后画出来（舞台 {STAGE_LABEL.get(live, live)}）"
        )
    else:
        print(
            f"[story-onboarding] 精修站等了 {REFINE_FIGURE_WAIT_S:.0f} s 舞台的图仍没画出来（不判红）"
        )
    # 画出来之后再看 1.5 s：取景若还在落定后变，轨迹里会多出几行
    time.sleep(1.5)
    lines = d.js(TRACE_DUMP) or ["（没有记到：轨迹记录器没装上）"]
    print(
        "[story-onboarding] 精修站取景轨迹（从按下出图站主按钮之前起）：\n  " + "\n  ".join(lines)
    )
    _assert_refine_framing(d, live, lines)


#: 精修站取景的硬判据（Lab 2026-12-04：取景修法的一版在真窗口里逐帧振荡发散，缩放到 0% / 85916%、画布空了，用例却是绿的）
#: 轨迹里任何时刻的缩放都在这个区间（百分比）
TRACE_ZOOM_RANGE = (50, 400)
#: 图画出来之后：缩放读数（百分比）与画布上图的宽（舞台页 CSS 像素）
FINAL_ZOOM_RANGE = (100, 200)
FINAL_FIG_W_RANGE = (200, 700)
#: 图画出来之后画布上那张图的几何（舞台页坐标）：缩放读数、图的外框、画布可视区的外框
FIGURE_GEOMETRY = """
const f = document.querySelector('iframe[src*="stage=1"]')
const doc = f && f.contentDocument
if (!doc) return null
const stage = doc.querySelector('[data-canvas-stage]')
const objs = [...doc.querySelectorAll('[data-canvas-stage] [data-object-id]')].map((e) => e.getBoundingClientRect())
  .filter((r) => r.width > 0 && r.height > 0).sort((a, b) => b.width * b.height - a.width * a.height)
const zoom = ((doc.querySelector('[data-zoom-menu]') || {}).textContent || '').match(/(\\d+)%/)
if (!stage || !objs.length) return { zoom: zoom ? Number(zoom[1]) : null, fig: null }
const r = objs[0]
const s = stage.getBoundingClientRect()
return {
  zoom: zoom ? Number(zoom[1]) : null,
  fig: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
  stage: [Math.round(s.left), Math.round(s.top), Math.round(s.right), Math.round(s.bottom)],
}
"""


#: 外层露出舞台（shown=true）、精修站进场完毕（step=refine*）之后，缩放读数与图宽偏离最终值的容差（比例）
SHOWN_DRIFT = 0.05


def _assert_no_change_after_shown(lines: list[str]) -> None:
    """露出之后不再变：从第一行「step=refine* … shown=true」起，缩放读数、图宽与轨迹最后一行相差超过 5% 的行数为 0
    （Lab：main 的包露出时 177%、几百毫秒后 142%；取景修法的一版露出后 237 → 316 → 142 → 64 → 142）。"""
    import re

    def zoom(ln: str) -> int | None:
        m = re.search(r"\bz=(\d+)", ln)
        return int(m.group(1)) if m else None

    def fig_w(ln: str) -> int | None:
        # 用户看到的那张图的宽（钉住那一帧在时是它）；旧轨迹没有这一项时退回画布上最大的那个对象
        m = re.search(r"\bseenW=(\d+)", ln)
        if m:
            return int(m.group(1)) or None
        m = re.search(r"\bfigW=([\d/]+)", ln)
        return max(int(x) for x in m.group(1).split("/") if x) if m else None

    start = next(
        (i for i, ln in enumerate(lines) if "step=refine*" in ln and "shown=true" in ln), None
    )
    if start is None:
        return  # 轨迹里没有露出之后的那一段（记录器没装上 / 没走到）：上面已打出轨迹
    after = lines[start:]
    zs = [z for ln in after if (z := zoom(ln)) is not None]
    ws = [w for ln in after if (w := fig_w(ln)) is not None]
    if not zs:
        return
    bad = [
        ln
        for ln in after
        if ((z := zoom(ln)) is not None and abs(z - zs[-1]) > zs[-1] * SHOWN_DRIFT)
        or (ws and (w := fig_w(ln)) is not None and abs(w - ws[-1]) > ws[-1] * SHOWN_DRIFT)
    ]
    assert not bad, (
        f"精修站露出之后取景还在变（缩放 / 图宽偏离最终值 {zs[-1]}% / {ws[-1] if ws else '-'}px 超过 5%）：\n  "
        + "\n  ".join(bad[:12])
    )


def _assert_refine_framing(d, live, lines: list[str]) -> None:
    """轨迹里缩放不出 50%–400%；图画出来之后缩放在 100%–200%、图宽 200–700px、图的中心在画布可视区里、宽不超过可视区。"""
    import re

    lo, hi = TRACE_ZOOM_RANGE
    wild = [
        ln for ln in lines if (m := re.search(r"\bz=(\d+)", ln)) and not lo <= int(m.group(1)) <= hi
    ]
    assert not wild, f"精修站取景轨迹里缩放出了 {lo}%–{hi}%（振荡 / 发散）：\n  " + "\n  ".join(
        wild[:12]
    )
    _assert_no_change_after_shown(lines)
    if not live:
        return  # 图没画出来（等满了）：上面已记日志，不在这里判几何
    g = d.js(FIGURE_GEOMETRY)
    print(f"[story-onboarding] 精修站图画出来之后的取景：{g}")
    assert g and g.get("fig"), f"精修站图画出来之后画布上没有图：{g}"
    zl, zh = FINAL_ZOOM_RANGE
    assert g["zoom"] is not None and zl <= g["zoom"] <= zh, (
        f"精修站缩放读数 {g['zoom']}% 不在 {zl}%–{zh}%"
    )
    x0, y0, x1, y1 = g["fig"]
    sx0, sy0, sx1, sy1 = g["stage"]
    wl, wh = FINAL_FIG_W_RANGE
    assert wl <= x1 - x0 <= wh, f"精修站图宽 {x1 - x0}px 不在 {wl}–{wh}px：{g}"
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    assert sx0 <= cx <= sx1 and sy0 <= cy <= sy1, f"精修站图的中心不在画布可视区里：{g}"
    assert x1 - x0 <= sx1 - sx0, f"精修站图比画布可视区还宽：{g}"


#: 助手站截图前等连接区第一层出现至少两行（能力表到了）的上限：超时不判红，只记日志
CONNECT_WAIT_S = 6.0
CONNECT_ROWS = (
    "return document.querySelectorAll('[data-story-connect] [data-connect-starter]').length"
)


def _wait_connect_rows(d) -> None:
    """能力表要探测本机的编码助手，慢机器上进站时可能还没到：截图前等第一层至少两行，最多 `CONNECT_WAIT_S` 秒。"""
    try:
        d.wait_js(f"{CONNECT_ROWS} >= 2", timeout=CONNECT_WAIT_S, what="助手站连接区第一层至少两行")
    except TimeoutError:
        n = d.js(CONNECT_ROWS)
        print(f"[story-onboarding] 助手站连接区等了 {CONNECT_WAIT_S:.0f} s 仍只有 {n} 行（不判红）")


#: 外层页面与舞台 iframe 各自的「减少动态效果」（prefers-reduced-motion: reduce）：只进日志。舞台换站时的遮挡（淡出 → 等落定 → 淡入）
#: 在它为真时整个跳过，换站的每一帧都看得见——Lab 上 shown 一直为 true 的推断，用这一行坐实
REDUCED_MOTION = """
const q = '(prefers-reduced-motion: reduce)'
const f = document.querySelector('iframe[src*="stage=1"]')
const w = f && f.contentWindow
return { outer: matchMedia(q).matches, stage: w ? w.matchMedia(q).matches : null }
"""


def _log_reduced_motion(d) -> None:
    try:
        d.wait_js(
            "return !!document.querySelector('iframe[src*=\"stage=1\"]')",
            timeout=10,
            what="舞台 iframe 挂上",
        )
    except TimeoutError:
        pass
    rm = d.js(REDUCED_MOTION)
    print(
        f"[story-onboarding] prefers-reduced-motion: reduce —— 外层 {rm['outer']}，舞台 {rm['stage']}"
    )


def _log_connect_rows(d, out: Path | None, tag: str) -> None:
    try:
        probe = d.js_async(CONNECT_PROBE)
    except Exception as e:  # noqa: BLE001 - 只是取证，不盖住真正的判据
        probe = {"error": repr(e)}
    print(f"[story-onboarding] {tag} 助手站连接区：{json.dumps(probe, ensure_ascii=False)}")
    if out is not None:
        (out / f"{tag}-assistant-connect.json").write_text(
            json.dumps(probe, ensure_ascii=False, indent=1), encoding="utf-8"
        )


def _dark_shot(d, out: Path, name: str) -> None:
    """助手站的深色截图（跟系统走的深色：只在渲染进程里模拟 prefers-color-scheme）。拍完还原。"""
    d.cdp(
        "Emulation.setEmulatedMedia",
        {"features": [{"name": "prefers-color-scheme", "value": "dark"}]},
    )
    try:
        dark = d.wait_js(
            "return getComputedStyle(document.documentElement).colorScheme.includes('dark') || null",
            timeout=5,
            what="深色生效",
        )
        if dark:
            time.sleep(0.3)
            _shot(d, out, name)
    except TimeoutError:
        pass  # 界面设成了固定浅色：没有深色可拍，不判红（这张图是取证，不是判据）
    finally:
        d.cdp("Emulation.setEmulatedMedia", {"features": []})


def _leave(d) -> None:
    """收尾站点「跳过，直接进入工作台」：引导收起、主页露出来（不做收尾的真实第一步，不弹系统对话框）。"""
    _press(d, "[data-story-leave]")
    d.wait_js("return !document.querySelector('[data-story-host]')", timeout=30, what="引导收起")
    d.wait_js(
        "return !!document.querySelector('[data-home-variant]')", timeout=30, what="主页露出来"
    )


def test_story_onboarding_walks_station_by_station_and_fits_at_default_and_minimum_size(
    window_state, desktop_app, win32
):
    win32.make_dpi_aware()
    window_state(None)  # 没有保存的状态：走建窗时的默认尺寸（1280×860，工作区放不下时按工作区夹）
    out = _artifacts()

    d = desktop_app.launch(expect="home")  # 主页在引导底下（#root inert），照样挂着
    d.wait_js(
        "return !!document.querySelector('[data-story-host]')",
        timeout=60,
        what="全新配置目录：新手引导自己出现（没点任何入口）",
    )
    _walk(d, out, "default")
    _leave(d)

    # 按句柄把窗口设到壳的最小尺寸 1024×680（视口，逻辑像素），再按工作区夹。不靠「拖到很小让系统夹住」：
    # 小屏幕的 Lab 上壳没夹住，窗口被拖成 184×191（另报，见遗留清单）
    hwnd = desktop_app.hwnd()
    vw, vh, dpr = d.js(
        "return [window.innerWidth, window.innerHeight, window.devicePixelRatio || 1]"
    )
    left, top, right, bottom = win32.window_rect(hwnd)
    wl, wt, wr, wb = win32.work_area_of(hwnd)
    # 外框 = 视口 + 边框（含系统不可见的缩放边框），按物理像素算
    outer_w = round((right - left) + (MIN_VIEWPORT[0] - vw) * dpr)
    outer_h = round((bottom - top) + (MIN_VIEWPORT[1] - vh) * dpr)
    win32.resize_window(hwnd, min(outer_w, wr - wl), min(outer_h, wb - wt))
    time.sleep(1.0)  # 系统按最小尺寸 / 工作区夹取之后的那一下重排
    got = d.js("return [window.innerWidth, window.innerHeight]")
    print(
        f"[story-onboarding] 第二遍：视口 {got[0]}×{got[1]}（目标 {MIN_VIEWPORT[0]}×{MIN_VIEWPORT[1]}）"
    )
    if got[0] < MIN_VIEWPORT[0] - SMALLER_BY or got[1] < MIN_VIEWPORT[1] - SMALLER_BY:
        # 工作区装不下壳的最小尺寸：这台机器量不了这一档，跳过第二遍（不判红），日志里写明
        print(
            f"[story-onboarding] 跳过第二遍：工作区 {wr - wl}×{wb - wt} 装不下 "
            f"{MIN_VIEWPORT[0]}×{MIN_VIEWPORT[1]}，视口只有 {got[0]}×{got[1]}"
        )
        return
    # 重新当一次新手：清掉引导状态再载入（与全新安装同一个起点）；pagehide 上再清一次，
    # 免得应用自己的 beforeunload 冲刷把内存里的「已看过」写回去
    d.js(
        "localStorage.removeItem('tavotto.onboarding');"
        " addEventListener('pagehide', () => localStorage.removeItem('tavotto.onboarding'), { once: true });"
        " location.reload()"
    )
    desktop_app.ready("home", timeout=60)
    d.wait_js(
        "return !!document.querySelector('[data-story-host]')",
        timeout=60,
        what="清掉引导状态后重新载入：新手引导再次自己出现",
    )
    _walk(d, out, "min")
    _leave(d)
