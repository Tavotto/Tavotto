"""Installed NSIS application, bundled runtime, real WebView2 and the example curves.

Cold timings start at process launch. Edit timings start at Enter. A frame is an
opportunity to paint, not confirmation by the display compositor. The nightly
gate checks every edit, including the actual mounted SVG, independent of load.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import time
from pathlib import Path

import pytest

from _canvas import wait_on_disk
from _webdriver import KEY_ENTER
from support.installed_render import (
    installed_build_proof,
    installed_cold_summary,
    installed_edit_stages,
    installed_panel_edits,
    installed_render_completions,
    installed_render_stages,
    timing_distribution,
)

# The lab also tests archived distributions without a build tree. In Actions
# the NSIS job builds on the same runner, so a mismatch must fail the sample.
_CI_BUILD = os.environ.get("GITHUB_ACTIONS") == "true"


def _prove_install(desktop_app, driver, record):
    if _CI_BUILD:
        # This shell comes from the same checkout. Exercise its startup opt-out
        # after navigation, independently of whether a newer release exists.
        record["startup_check_disabled"] = driver.js(
            "return window.__TAVOTTO_NO_UPDATE_CHECK__ === true"
        )
        assert record["startup_check_disabled"], "shell ignored the startup update opt-out"
        assert not driver.js("return !!document.querySelector('[data-update-dismiss]')"), (
            "update prompt obscured this sample"
        )
        modules = driver.js("""
            const modules = Array.from(document.scripts).filter(
              node => node.type === 'module' && node.src);
            return modules.map(node => {
                const url = new URL(node.src);
                if (url.origin !== location.origin || url.search || url.hash) return null;
                return url.pathname;
            });
        """)
        record["build_proof"] = installed_build_proof(
            Path(__file__).resolve().parents[2], desktop_app.exe, modules
        )


# One observer per edit. Register before the trusted key event, so the first
# synchronous transform cannot be missed by a WebDriver round trip.
ARM = r"""
const size = arguments[0];
const one = (selector, root = document) => {
  const all = root.querySelectorAll(selector);
  if (all.length > 1) throw new Error('ambiguous ' + selector);
  return all[0];
};
const title = () => one('[data-element-svg] [id="axes_0.title"]');
const curves = () => [0, 1].map(i =>
  one('[data-element-svg] [id="axes_0.lines_' + i + '"] > path')?.getAttribute('d'));
const input = one('[data-inspector-prop="fontsize"]');
const armed = title();
const panel = armed.closest('[data-element-svg]').dataset.elementSvg;
const width = armed.getBoundingClientRect().width;
const titleGeometry = node => node?.querySelector(':scope > g[transform]')?.getAttribute('transform');
const initialGeometry = titleGeometry(armed);
const previous = curves();
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
if (!(width > 0) || !previous.every(d => d?.includes('L'))) throw new Error('missing title or series');
input.focus();
input.select();
window.__editResult = new Promise(resolve => {
  input.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || !event.isTrusted || Number(input.value) !== size) {
      resolve({problem: 'wrong input'});
      return;
    }
    const start = event.timeStamp;
    const delivery = performance.now() - start;
    // The automatic PDF font redraw may replace the unedited SVG between
    // focus and Enter. Follow the node present when the edit actually starts.
    // A different panel, baseline or curve is a failure even before the edit.
    const before = title();
    const replacedBeforeKey = before !== armed;
    if (!before?.isConnected || !before.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}) ||
        before.closest('[data-element-svg]').dataset.elementSvg !== panel ||
        !initialGeometry || titleGeometry(before) !== initialGeometry ||
        Math.abs(before.getBoundingClientRect().width - width) > 0.25 ||
        !curves().every((p,i) => p === previous[i])) {
      resolve({problem:'changed geometry before Enter', replacedBeforeKey});
      return;
    }
    // Chrome and WebView2 can dispatch the same key promptly but present
    // very different frames. A blur happens inside the Enter handler, after
    // submit. Observe the transform there without forcing a synchronous layout.
    let blur = null, transformedAtBlur = null, mutation = null, frame = null;
    input.addEventListener('blur', () => {
      blur = performance.now() - start;
      transformedAtBlur = before.isConnected && before.hasAttribute('transform');
    }, {once:true, capture:true});
    // A transform at blur is not necessarily still present at the next paint.
    // Sample the original and replacement nodes separately, retaining the same
    // mutation-based latency metric even when the frame sample differs.
    const checkpoints = {};
    const observe = (name, node) => {
      const visible = !!node?.getClientRects().length;
      const delta = visible ? node.getBoundingClientRect().width - width : null;
      checkpoints[name] = {
        elapsed: performance.now() - start, visible, delta, same: node === before,
        transformed: !!node?.hasAttribute('transform'), mounted: before.isConnected,
      };
    };
    requestAnimationFrame(() => {
      frame = performance.now() - start;
      observe('frame', title());
      requestAnimationFrame(() => observe('nextFrame', title()));
    });
    let first = null;
    let preview = null;
    const observer = new MutationObserver(records => {
      if (mutation === null && records.some(r => r.target === before && r.attributeName === 'transform'))
        mutation = performance.now() - start;
      const current = title();
      if (mutation !== null && !checkpoints.mutation) observe('mutation', current);
      if (!current || !current.getClientRects().length) return;
      if (first === null && Math.abs(current.getBoundingClientRect().width - width) > 1)
        first = performance.now() - start;
      if (current === before) {
        if (first !== null && preview === null && current.hasAttribute('transform'))
          preview = performance.now() - start;
        return;
      }
      if (!one('[data-authority="ready"]')) return;
      observer.disconnect();
      clearTimeout(timer);
      const transform = one(':scope > g[transform]', current)?.getAttribute('transform');
      const scale = /scale\(([\d.]+)\s+(-[\d.]+)\)/.exec(transform || '');
      const paths = curves();
      if (!scale || !current.querySelector('use') || +scale[1] !== -scale[2] ||
          Math.abs(+scale[1] * 100 - size) > 1e-6 || !paths.every((p,i) => p === previous[i])) {
        resolve({problem: 'wrong glyph size or changed curve'});
        return;
      }
      const exact = performance.now() - start;
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const afterFrames = performance.now() - start;
        // Retain only relative times for the matching render. Never record the URL or
        // guess which request was ours if the buffer was full or several matched.
        const entries = performance.getEntriesByType('resource').filter(entry =>
          entry.startTime >= start && entry.responseEnd > 0 && entry.responseEnd <= start + exact &&
          new URL(entry.name, location.href).pathname === '/api/engine/render');
        const resource = entries.length === 1 ? entries[0] : null;
        resolve({
          size, delivery, first, preview, exact, afterFrames, blur, transformedAtBlur, mutation, frame, checkpoints, reducedMotion,
          replacedBeforeKey,
          requestStart: resource ? resource.startTime - start : null,
          responseEnd: resource ? resource.responseEnd - start : null,
          stable: !document.hidden && title() === current && !!one('[data-authority="ready"]')
        });
      }));
    });
    observer.observe(document.body, {subtree:true, childList:true, attributes:true,
      attributeFilter:['transform', 'data-authority']});
    const timer = setTimeout(() => {
      observer.disconnect();
      resolve({problem: 'no new authoritative SVG'});
    }, 15000);
  }, {once:true, capture:true});
});
"""


_STARTUP_TIMINGS = r"""
function startupTimings(first) {
  // Keep only timings of known startup operations. Resource names can
  // include project IDs, paths or session credentials in the query.
  const nav = performance.getEntriesByType('navigation')[0];
  const phases = {
    '/api/session/bootstrap': 'bootstrap', '/api/project': 'project',
    '/api/projects': 'opened', '/api/projects/recent': 'recent',
    '/api/engine/render': 'engine',
    '/api/layout-session/last': 'last', '/api/layout-session/candidates': 'candidates',
    '/api/panels': 'panels', '/api/registry': 'registry',
    '/api/panel-font-facts': 'fonts', '/api/engine/environment': 'environment',
    '/api/runtime/assets': 'assets', '/api/project/readiness': 'readiness',
  };
  const startup = {navigationEnd:nav?.responseEnd, interactive:nav?.domInteractive,
    contentLoaded:nav?.domContentLoadedEventEnd, requests:[], responses:[]};
  const resources = performance.getEntriesByType('resource')
    .map(r => [r, new URL(r.name)])
    .filter(([r,u]) => u.origin === location.origin && r.startTime <= first);
  // The one-shot session exchange starts after the entry module graph has
  // loaded. Count only local bundles completed before that boundary.
  const bootstrap = resources.filter(([,u]) => u.pathname === '/api/session/bootstrap');
  if (bootstrap.length === 1) {
    const until = bootstrap[0][0].startTime;
    const assets = resources.filter(([r,u]) => r.responseEnd > 0 && r.responseEnd <= until &&
      /^\/assets\/[^/]+\.(?:js|css)$/.test(u.pathname));
    startup.entryAssets = {
      count: assets.length, until,
      bytes: assets.reduce((n,[r]) => n+r.encodedBodySize, 0),
      last: assets.reduce((t,[r]) => Math.max(t,r.responseEnd), 0),
    };
  }
  for (const [r,u] of resources) {
    const key = phases[u.pathname];
    if (!key) continue;
    startup.responses.push([key, r.responseStatus ?? null]);
    if (r.responseEnd > 0 && r.responseEnd <= first)
      startup.requests.push([key, r.startTime, r.responseEnd]);
  }
  return startup;
}
"""

# Only inspect the loopback test session after a failed start, without reloading,
# retrying the open, forwarding URLs or storing any response text.
_STARTUP_FAILURE = (
    _STARTUP_TIMINGS
    + r"""
const done = arguments[arguments.length - 1];
if (location.protocol !== 'http:' || location.hostname !== '127.0.0.1') {
  done({loopback:false});
  return;
}
const result = {loopback:true, hidden:document.hidden,
  home:!!document.querySelector('[data-home-variant]'),
  workspace:!!document.querySelector('[data-project-switcher]'),
  startup:startupTimings(performance.now())};
fetch('/api/project', {cache:'no-store', mode:'same-origin', redirect:'error',
    signal:AbortSignal.timeout(2000)})
  .then(async response => {
    result.status = response.status;
    if (response.ok) {
      const info = await response.json();
      result.open = info.open === true;
      result.hasScripts = Number.isInteger(info.scripts) && info.scripts > 0;
    }
  })
  .catch(() => {result.unavailable = true;})
  .finally(() => done(result));
"""
)


def _startup_failure(app) -> dict:
    """Failure diagnostics must never replace the original error."""
    state = {}
    if app.driver is not None:
        try:
            state["page"] = app.driver.js_async(_STARTUP_FAILURE)
        except Exception:  # noqa: BLE001 - the window may already be gone
            state["driver_unavailable"] = True
    try:
        log = (app.data_dir / "cache" / "app.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        state["log_unavailable"] = True
    else:
        # Includes the script-free isolation launch in this test's fresh data dir.
        state["both_launches"] = {
            "opens": log.count("项目已打开: "),
            "open_errors": log.count("启动时打开项目失败"),
            "tracebacks": log.count("Traceback (most recent call last)"),
            "denied": log.count("PermissionError:"),
            "sharing_violation": log.count("[WinError 32]"),
        }
    return state


# Record the first ready frame observed after driver attachment. Keep the time
# to receive the observation separately. No reload in this measured process.
COLD_DOM = (
    _STARTUP_TIMINGS
    + r"""
if (!window.__dwColdOpen) {
  const state = window.__dwColdOpen = {attached: performance.now()};
  const inspect = (frameTime) => {
    const roots = document.querySelectorAll('[data-element-svg] > svg');
    if (document.hidden || roots.length !== 1 ||
        document.querySelectorAll('[data-authority="ready"]').length !== 1) {
      requestAnimationFrame(inspect);
      return;
    }
    const svg = roots[0];
    const title = svg.querySelector('[id="axes_0.title"]');
    if (!title?.getBoundingClientRect().width ||
        !title.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) {
      requestAnimationFrame(inspect);
      return;
    }
    const first = performance.now();
    const glyphs = [...title.querySelectorAll('use')];
    const resolved = glyphs.length > 0 && glyphs.every(g => {
      const id = g.getAttribute('xlink:href') || g.getAttribute('href');
      return id?.startsWith('#') && svg.querySelector('#' + CSS.escape(id.slice(1)));
    });
    const paths = [0, 1].map(i => {
      const matches = svg.querySelectorAll('[id="axes_0.lines_' + i + '"] > path');
      if (matches.length !== 1 || !matches[0].getBoundingClientRect().width) return '';
      return matches[0].getAttribute('d') || '';
    });
    const requests = performance.getEntriesByType('resource').filter(r =>
      new URL(r.name).pathname === '/api/engine/render' && r.responseEnd > 0 &&
      r.responseEnd <= first);
    const startup = startupTimings(first);
    state.seen = {
      startup, first, readyOnAttach:frameTime === undefined, glyphs:glyphs.length, resolved,
      modalAtFirst:[...document.querySelectorAll('dialog[open],[aria-modal="true"],[data-update-dismiss]')]
        .some(node => node.getClientRects().length > 0),
      distinct:paths[0] !== paths[1], vertices:paths.map(d => d.split('L').length),
      renders:requests.map(r => [r.startTime, r.responseEnd]),
    };
  };
  inspect();
}
const {attached, seen} = window.__dwColdOpen;
return seen ? {attached, ...seen, age:performance.now() - seen.first} : null;
"""
)


def _copy_scripts(project_dir):
    source = Path(__file__).resolve().parents[2] / "examples" / "figures"
    for name in (
        "fig1_kinetics.py",
        "fig2_comparison.py",
        "paper_style.py",
        "tavotto_registry.json",
    ):
        shutil.copy2(source / name, project_dir / name)


def _check_locked_service(desktop_app, project_dir, win32, *, component=None):
    # The only fault is a read handle with sharing denied. It outlasts all retries.
    # Keep the original rescue window intact until the exclusive handle is gone.
    with win32.exclusive_service_file(desktop_app.exe, component=component):
        driver = desktop_app.launch_to_window("--open", str(project_dir))
        driver.wait_js(
            """
            return ['http://tauri.localhost', 'https://tauri.localhost'].includes(location.origin)
              && location.pathname === '/error.html'
              && document.getElementById('retryRow')?.checkVisibility()
        """,
            what="trusted rescue page with startup actions",
        )
        desktop_app._capture_tree()
        observed = driver.js_async("""
            const done = arguments[arguments.length-1];
            const call = name => window.__TAURI_INTERNALS__.invoke(name);
            Promise.all([call('rescue_status'), call('rescue_diag_preview')])
              .then(([status, preview]) => {
                const {stage, code, spawn_error, install_check, startup_error} =
                  JSON.parse(preview.report).failure;
                const retry = document.getElementById('retry');
                const body = document.getElementById('body');
                done({stage, code, spawn_error, install_check, startup_error,
                  eligible:status.eligible, hint:status.hint,
                  reinstall:status.reinstall, reason:status.reinstall_reason,
                  restart: retry.checkVisibility() && !retry.disabled
                    && retry.classList.contains('primary'),
                  reinstallVisible: document.getElementById('reinstall').checkVisibility(),
                  busy: body.checkVisibility() && /占用|still in use/.test(body.textContent)});
              }).catch(() => done({unavailable:true}));
        """)
        if component == "_socket.pyd":
            # The executable started. The component stayed locked during import and
            # the subsequent read-only install check.
            assert observed["stage"] == "handshake" and observed["code"] == "sidecar_exited"
            assert observed.get("spawn_error") is None
            assert observed["install_check"] == "unreadable"
            assert observed["startup_error"] == "dll_load"
        else:
            assert observed["stage"] == "launch" and observed["code"] == "sidecar_spawn_failed"
            assert observed["spawn_error"] == "file_in_use"
        assert observed["eligible"]
        # The independent lab can run older, unmodified distributions.
        if _CI_BUILD:
            assert observed["hint"] == "busy" and observed["busy"]
            assert not observed["reinstall"] and observed["reason"] is None
            assert observed["restart"] and not observed["reinstallVisible"]
    if _CI_BUILD:
        desktop_app.check_rescue_restart(project_dir)
    else:
        # The lab may run an older distribution with a different recovery action.
        assert desktop_app.close_window() == 0
        assert not desktop_app.leftovers()


def test_installed_shell_ignores_inherited_debug_credentials(desktop_app, project_dir, monkeypatch):
    """Only the new shell's stdin may authenticate the installed editor."""
    base_env = desktop_app.env

    def stale_env():
        return {
            **base_env(),
            "TAVOTTO_DESKTOP_NONCE": "stale-debug-value",
            "TAVOTTO_DESKTOP_PARENT_PID": "1",
        }

    monkeypatch.setattr(desktop_app, "env", stale_env)
    driver = desktop_app.launch("--open", str(project_dir))
    driver.wait_js(
        """return !!document.querySelector('[data-card="Fig1_kinetics.pdf"]')""",
        timeout=60,
        what="project loaded after authenticating with the new shell",
    )
    _prove_install(desktop_app, driver, {})
    assert desktop_app.close_window() == 0
    assert not desktop_app.leftovers()


def test_installed_service_busy_then_reopen(desktop_app, project_dir, win32):
    """Distinguish a persistent sharing violation from a slow fresh installation."""
    _check_locked_service(desktop_app, project_dir, win32)
    if _CI_BUILD:
        _check_locked_service(desktop_app, project_dir, win32, component="_socket.pyd")
        # The windowed bootloader cannot report a Python error before it has
        # read this archive. Expect a launch-stage busy hint, not a timeout.
        _check_locked_service(desktop_app, project_dir, win32, component="base_library.zip")

    # Reopen the same project with the same profile after releasing the file.
    # Isolate web storage on a PDF-only launch, then request the actual scientific figure.
    desktop_app.launch("--open", str(project_dir))
    assert desktop_app.close_window() == 0
    assert not desktop_app.leftovers()
    figures = project_dir.parent / "fresh"
    figures.mkdir()
    shutil.copy2(project_dir / "Fig1_kinetics.pdf", figures)
    _copy_scripts(figures)
    args = ("--open", str(figures), "--stem", "Fig1_kinetics")
    if _CI_BUILD:
        # Only the freshly installed CI build. Exercise the old 30 s cliff
        # independently of the runner's unzip speed. Never time this as a cold open.
        with win32.exclusive_service_file(desktop_app.exe, installing=True):
            driver = desktop_app.launch_to_window(*args)
            waiting = """
                const label = document.getElementById('booting');
                return ['http://tauri.localhost', 'https://tauri.localhost'].includes(location.origin)
                  && location.pathname === '/splash.html' && label?.checkVisibility()
                  && /正在安装文件|Installing files/.test(label.textContent)
            """
            driver.wait_js(waiting, what="splash explains the active file copy")
            time.sleep(31)
            assert driver.js(waiting), "shell gave up before the installer released its files"
            assert desktop_app.proc.poll() is None
        desktop_app.ready()
    else:
        driver = desktop_app.launch(*args)
    dom = driver.wait_js(COLD_DOM, timeout=90, what="editable curves after unlocking")
    assert dom["resolved"] and dom["distinct"] and dom["renders"]
    assert dom["vertices"] == [36, 32] and dom["glyphs"] == 17
    if _CI_BUILD:
        assert not dom["modalAtFirst"]
        _prove_install(desktop_app, driver, {})
    assert desktop_app.close_window(save_if_prompted=True) == 0
    assert not desktop_app.leftovers()


# A dialog can appear after the first SVG is mounted. First check the pointer
# target. A trusted WebDriver click must then reveal this exact title's field.
# The in-page clock excludes the dispatch and polling time of the driver.
_ARM_FIRST_SELECTION = r"""
const blocked = () => document.hidden || [...document.querySelectorAll(
  'dialog[open],[aria-modal="true"],[data-update-dismiss]'
)].some(node => node.getClientRects().length > 0);
const prop = '[data-inspector-gid="axes_0.title"] [data-inspector-prop="fontsize"]';
const title = document.querySelector('[data-element-svg] [id="axes_0.title"]');
const r = title?.getBoundingClientRect();
if (!r?.width || !r.height || blocked() || document.querySelector(prop)) return null;
const point = [r.x + r.width/2, r.y + r.height/2];
const hit = node => !!node?.closest('[data-authority="ready"]');
if (!hit(document.elementFromPoint(...point))) return null;
const state = window.__dwFirstSelection = {};
document.addEventListener('pointerdown', e => {
  const now = performance.now();
  state.hit = e.isTrusted && hit(e.target) && !blocked() && 0 < e.timeStamp && e.timeStamp <= now;
  if (!state.hit) return;
  // Keep the full event-to-field clock. The split distinguishes a delayed
  // input, a busy first frame and an inspector that mounts several frames later.
  state.deliveryMs = now - e.timeStamp;
  state.frames = 0;
  document.addEventListener('pointerup', up => {
    if (up.isTrusted && up.pointerId === e.pointerId) state.upMs = performance.now() - e.timeStamp;
  }, {capture:true, once:true});
  const sample = () => {
    state.frames++;
    if (state.frames === 1) state.firstFrameMs = performance.now() - e.timeStamp;
    const field = document.querySelector(prop);
    if (blocked()) {
      state.hit = false;
    } else if (field?.getBoundingClientRect().width && field.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) {
      state.at = performance.now();
      state.responseMs = state.at - e.timeStamp;
      requestAnimationFrame(() => { state.nextFrameMs = performance.now() - e.timeStamp; });
    } else if (performance.now() - now < 5000) {
      requestAnimationFrame(sample);
    } else {
      state.hit = false;
    }
  };
  requestAnimationFrame(sample);
}, {capture:true, once:true});
return point;
"""

_COLD_COUNT = 60 if os.environ.get("TAVOTTO_DW_COLD_SERIES") == "1" else 1


@pytest.fixture(scope="module")
def cold_launches():
    rows = []
    yield rows
    target = os.environ.get("TAVOTTO_DW_ARTIFACTS")
    if target and rows:
        summary = installed_cold_summary(rows, _COLD_COUNT, require_selection=True)
        out = Path(target) / f"cold-open-summary-{_COLD_COUNT}.json"
        out.write_text(json.dumps(summary, allow_nan=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("ordinal", range(_COLD_COUNT))
def test_installed_cold_open(cold_launches, desktop_app, project_dir, ordinal):
    """Process launch to mounted, editable example. Includes script and WebDriver overhead."""
    target = os.environ.get("TAVOTTO_DW_ARTIFACTS")
    row = {
        "sha": os.environ.get("GITHUB_SHA"),
        "os": platform.platform(),
        "ordinal": ordinal,
        "requested": _COLD_COUNT,
        "clock": "process to observed WebView2 DOM, ms, includes script, excludes display",
        "ok": False,
    }
    try:
        # The harness resets WebView2 storage on the first launch by reloading.
        # Do this on a different, script-free project before starting the clock.
        row["stage"] = "isolate"
        setup = project_dir.parent / "setup"
        setup.mkdir()
        shutil.copy2(project_dir / "Fig1_kinetics.pdf", setup)
        desktop_app.launch("--open", str(setup))
        assert desktop_app.close_window() == 0
        assert not desktop_app.leftovers()
        _copy_scripts(project_dir)
        row["stage"] = "start"
        d = desktop_app.launch("--open", str(project_dir), "--stem", "Fig1_kinetics")
        start = desktop_app.started_ns
        row["window_observed_ms"] = (desktop_app.window_seen_ns - start) / 1e6
        row["driver_ready_ms"] = (time.perf_counter_ns() - start) / 1e6
        row["stage"] = "canvas"
        observed = d.wait_js(COLD_DOM, timeout=90, what="editable title and two curves")
        total = (time.perf_counter_ns() - start) / 1e6
        row.update(dom=observed, received_ms=total, observed_ms=total - observed["age"])
        assert not observed["modalAtFirst"], "a modal obscured the first rendered canvas"
        assert observed["resolved"] and observed["distinct"]
        assert len(observed["vertices"]) == 2 and min(observed["vertices"]) > 2
        assert observed["renders"], "no engine response for the newly opened project"
        assert 0 <= observed["attached"] <= observed["first"]
        assert 0 < row["window_observed_ms"] <= row["observed_ms"] <= total
        row["stage"] = "first selection"
        point = d.js(_ARM_FIRST_SELECTION)
        assert point, "title is obscured or its inspector was already open"
        d.click_at(*point)
        selection = d.wait_js(
            """const s = window.__dwFirstSelection;
            return s?.hit === false || s?.nextFrameMs != null ? s : null""",
            timeout=10,
            what="first pointer down to visible title inspector",
        )
        row["selection"] = selection
        assert selection["hit"] and selection["at"] >= observed["first"]
        assert selection["frames"] >= 1
        assert (
            0
            <= selection["deliveryMs"]
            <= selection["firstFrameMs"]
            <= selection["responseMs"]
            <= selection["nextFrameMs"]
        )
        row["stage"] = "verify build"
        _prove_install(desktop_app, d, row)
        row["stage"] = "autosave"
        # Reuse the existing panel lookup after both event clocks. Capture only
        # same-origin transport times. A response end is not a DOM commit.
        snapshot = d.js("""
            const s = window.__dwFirstSelection;
            // Reuse the save click's own driver call. Only include responses that
            // had ended before the click, even if the click handler takes time.
            const renders = at => performance.getEntriesByType('resource').filter(r => {
                const u = new URL(r.name);
                return u.origin === location.origin && u.pathname === '/api/engine/render'
                    && r.responseEnd > window.__dwColdOpen.seen.first && r.responseEnd <= at;
            }).map(r => [r.startTime, r.responseEnd]);
            window.__dwColdOpen.atSave = at => ({at, renders: renders(at)});
            const observed = performance.now();
            return {
                panel: document.querySelector('[data-element-svg]')?.dataset.elementSvg,
                down: s.at - s.responseMs,
                up: Number.isFinite(s.upMs) ? s.at - s.responseMs + s.upMs : null,
                observed, renders: renders(observed),
            };
        """)
        panel = snapshot.pop("panel", None)
        row["after_first"] = snapshot
        assert panel
        slot = wait_on_disk(desktop_app.data_dir, panel)
        row["stage"] = "close"
        try:
            assert desktop_app.close_window(save_if_prompted=True) == 0
        finally:
            row["save_clicked"] = desktop_app.close_save_clicked
            row["at_save"] = desktop_app.close_save_snapshot
        assert not desktop_app.leftovers()
        # Read only this test's isolated app log, after the process and children exit.
        # The script-free setup launch cannot supply a render for this stem.
        row["stage"] = "timings"
        stages = installed_render_stages(
            desktop_app.data_dir, "Fig1_kinetics", row["observed_ms"], require_phases=_CI_BUILD
        )
        row.update(stages=stages, excluding_script_ms=row["observed_ms"] - stages["script_exec_ms"])
        row["server_renders"] = installed_render_completions(desktop_app.data_dir, "Fig1_kinetics")
        # Persist valid clocks even when the separate disk check below fails.
        row["stage"] = "saved_panel"
        row["saved_redraw"] = {}
        saved = installed_panel_edits(
            slot, panel, require_new_redraw=_CI_BUILD, facts=row["saved_redraw"]
        )
        row["saved_override_count"] = len(saved)
        row.update(stage="complete", ok=True)
    finally:
        if target and row["stage"] in {"isolate", "start", "canvas"}:
            row["failure"] = _startup_failure(desktop_app)
        if target:
            out = Path(target)
            out.mkdir(exist_ok=True, parents=True)
            cold_launches.append(row)
            name = f"cold-open-{_COLD_COUNT}-{ordinal:02}.json"
            (out / name).write_text(json.dumps(row), encoding="utf-8")


# The restore check compares the same panel, title glyphs and both complete
# curve paths. Do not export paths, DOM identifiers or any text to CI artifacts.
READY_TITLE = r"""
const panels = document.querySelectorAll('[data-element-svg]');
if (panels.length !== 1 || document.hidden ||
    document.querySelectorAll('[data-authority="ready"]').length !== 1) return null;
const panel = panels[0], svg = panel.querySelector(':scope > svg');
const title = svg?.querySelector('[id="axes_0.title"]');
if (!title?.getBoundingClientRect().width ||
    !title.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) return null;
const transform = title.querySelector(':scope > g[transform]')?.getAttribute('transform');
const scale = /scale\(([\d.]+)\s+(-[\d.]+)\)/.exec(transform || '');
const glyphs = [...title.querySelectorAll('use')].map(g => {
  const id = g.getAttribute('xlink:href') || g.getAttribute('href');
  if (!id?.startsWith('#')) return null;
  const path = svg.querySelector('#' + CSS.escape(id.slice(1)));
  // The space in the title resolves to a glyph with no outline.
  if (!path) return null;
  return {d:path.getAttribute('d'), x:g.getAttribute('x'), y:g.getAttribute('y'),
    transform:g.getAttribute('transform')};
});
const curves = [0, 1].map(i => {
  const matches = svg.querySelectorAll('[id="axes_0.lines_' + i + '"] > path');
  return matches.length === 1 && matches[0].getBoundingClientRect().width
    ? matches[0].getAttribute('d') : null;
});
if (!scale || +scale[1] !== -scale[2] || glyphs.length !== 17 ||
    !glyphs.every((g, i) => g && (i === 8 || g.d)) ||
    !curves.every(d => d?.includes('L'))) return null;
return {panel:panel.dataset.elementSvg, size:+scale[1]*100, glyphs, curves};
"""


def _check_title_replay(desktop_app, project_dir, d, size, replay):
    replay["stage"] = "verify build"
    _prove_install(desktop_app, d, replay)
    replay["stage"] = "edited"
    edited = d.js(READY_TITLE)
    assert edited and edited["panel"] and abs(edited["size"] - size) <= 1e-6
    assert edited["curves"][0] != edited["curves"][1]
    slot = wait_on_disk(desktop_app.data_dir, edited["panel"])
    replay["stage"] = "close"
    assert desktop_app.close_window(save_if_prompted=True) == 0
    assert not desktop_app.leftovers()
    replay["save_clicked"] = desktop_app.close_save_clicked
    replay["stage"] = "disk"
    installed_panel_edits(slot, edited["panel"], title_size=size)
    replay["saved_size"] = size
    replay["stage"] = "reopen"
    reopened = desktop_app.launch("--open", str(project_dir), "--stem", "Fig1_kinetics")
    current = reopened.wait_js(READY_TITLE, timeout=90, what="restored title and curves")
    for field in ("panel", "size", "glyphs", "curves"):
        replay[f"{field}_matches"] = current[field] == edited[field]
    assert all(replay[f"{field}_matches"] for field in ("panel", "size", "glyphs", "curves"))
    reopened_proof = {}
    _prove_install(desktop_app, reopened, reopened_proof)
    if _CI_BUILD:
        assert reopened_proof["build_proof"] == replay["build_proof"]
    replay["stage"] = "complete"


def test_installed_title_edits_preserve_both_curves(desktop_app, project_dir):
    _copy_scripts(project_dir)
    d = desktop_app.launch("--open", str(project_dir))
    d.wait_js(
        """const card = document.querySelector('[data-card="Fig1_kinetics.pdf"]');
        if (card) card.focus(); return !!card && document.activeElement === card""",
        timeout=60,
        what="focus example card",
    )
    d.chord(KEY_ENTER)
    pos = d.wait_js(
        """const title = document.querySelector('[data-element-svg] [id="axes_0.title"]');
        const r = title?.getBoundingClientRect();
        return r?.width && document.querySelector('[data-authority="ready"]')
            ? [r.x+r.width/2,r.y+r.height/2] : null""",
        timeout=90,
        what="ready title",
    )
    d.click_at(*pos)
    d.wait_js(
        """return !!document.querySelector('[data-inspector-prop="fontsize"]')""",
        what="title inspector",
    )
    rows = []
    summary = {}
    replay = {}
    target = os.environ.get("TAVOTTO_DW_ARTIFACTS")
    # Snapshot outside each measured gesture. Keep the first interval separate
    # in case automatic PDF repair is still in flight. Never export the log.
    before = after_first = None
    stages = {"status": "interrupted"}
    if target:
        try:
            before = (desktop_app.data_dir / "cache" / "app.log").read_bytes()
        except OSError:
            pass
    try:
        for i in range(60):
            size = (81 + 30 * (i % 2) + i // 2) / 10
            d.js(ARM, size)
            d.cdp("Input.insertText", {"text": str(size)})
            d.chord(KEY_ENTER)
            row = d.js_async("window.__editResult.then(arguments[arguments.length - 1])")
            rows.append(row)
            if i == 0 and before is not None:
                try:
                    after_first = (desktop_app.data_dir / "cache" / "app.log").read_bytes()
                except OSError:
                    before = None
            assert row.get("size") == size and row.get("stable"), (i, row)
            assert (
                row["first"] is not None
                and 0 <= row["delivery"] <= row["first"] <= row["exact"] <= row["afterFrames"]
            )
        summary = {
            k: timing_distribution(row[k] for row in rows)
            for k in ("delivery", "first", "exact", "afterFrames")
        }
        if target:
            stages = installed_edit_stages(
                desktop_app.data_dir, "Fig1_kinetics", before, len(rows), after_first=after_first
            )
        _check_title_replay(desktop_app, project_dir, d, rows[-1]["size"], replay)
    finally:
        if target:
            out = Path(target)
            out.mkdir(exist_ok=True, parents=True)
            report = {
                "sha": os.environ.get("GITHUB_SHA"),
                "os": platform.platform(),
                "clock": "trusted Enter to SVG DOM and two animation frames, excludes display",
                "requested": 60,
                "rows": rows,
                "summary": summary,
                "replay": replay,
                "engine": stages,
            }
            (out / "render-edit.json").write_text(json.dumps(report), encoding="utf-8")
    # A transform attribute alone can leave geometry unchanged for several
    # frames under reduced motion. Require a visible change on the original
    # SVG at the mutation itself, before a successful replacement can mask it.
    # Check after saving the entire run so failures retain all 60 samples.
    missed = []
    for i, row in enumerate(rows):
        checkpoint = row["checkpoints"].get("mutation", {})
        if not (
            row["preview"] is not None
            and all(checkpoint.get(k) for k in ("visible", "mounted", "same", "transformed"))
            and abs(checkpoint["delta"]) > 1
        ):
            missed.append(i)
    print("SVG replaced before Enter", sum(row["replacedBeforeKey"] for row in rows))
    print("SVG transform before replacement", sum(row["preview"] is not None for row in rows))
    print(
        "Title already transformed at blur", sum(row["transformedAtBlur"] is True for row in rows)
    )
    for key, timings in summary.items():
        print(key, timings)
    assert not missed, f"No immediate geometry feedback at rows {missed}"
