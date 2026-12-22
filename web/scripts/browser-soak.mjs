// Only loaded by build-browser-soak.mjs. Never ship this driver in a normal app.
// Use the real document, preview queue, network, SVG and autosave. Times are browser
// frame observations, not independent measurements of pixels on a display.
import { ONBOARDING_DEFAULTS, ONBOARDING_KEY, useOnboardingStore } from '@/store/onboardingStore'
import { useDocumentStore, saveNow } from '@/store/documentStore'
import { useProjectStore } from '@/store/projectStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useRenderStore, exactPanelRender, renderDepth } from '@/store/renderStore'
import { useMountedSvgStore } from '@/store/mountedSvgStore'
import { useMountedPngStore } from '@/store/mountedPngStore'
import { previewDepth } from '@/store/previewQueue'
import { previewPanelIds, previewSession } from '@/store/svgPreviewStore'
import { enterElementEdit, deleteSelected } from '@/store/actions'
import { openFastEdit, addPanelToCanvas } from '@/store/workspace'
import { fetchPanels } from '@/lib/api'
import { currentProjectId } from '@/lib/session'

const visited = { ...ONBOARDING_DEFAULTS, status: 'completed', completedAt: 2, welcomeSeenAt: 1, hintsOff: true }
localStorage.setItem(ONBOARDING_KEY, JSON.stringify(visited))
useOnboardingStore.setState(visited)

const clock = () => performance.now()
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
async function waitUntil(due) {
  while (clock() < due) await pause(Math.ceil(due - clock()))
}
const frame = () => new Promise(resolve => requestAnimationFrame(resolve))
const objects = () => useDocumentStore.getState().doc.objects
const panel = () => objects().find(o => o.type === 'panel' && o.fileId === 'Fig1_kinetics.pdf')
const title = () => document.querySelector('[data-element-svg] [id="axes_0.title"]')
const idle = () => !previewDepth() && !renderDepth() && !previewPanelIds().length && !previewSession()
let failure
let baseline
let pendingEdit
const record = (code) => { failure ??= code }
window.addEventListener('error', () => record('page_error'))
window.addEventListener('unhandledrejection', () => record('unhandled_rejection'))
document.addEventListener('visibilitychange', () => { if (document.hidden) record('hidden') })

function check(ok, reason) {
  if (failure || !ok) throw new Error(failure ?? reason)
}

async function wait(read, reason) {
  const end = clock() + 60_000
  while (clock() < end) {
    const value = read()
    if (value) return value
    if (failure) throw new Error(failure)
    await pause(25)
  }
  throw new Error(reason)
}

async function send(event, data = {}) {
  if (event === 'done' || (data.i >= 0 && ['interrupt', 'stable', 'cycle'].includes(event))) {
    const figure = panel()
    data.view = [useDocumentStore.getState().documentId, figure?.id, figure?.figureSnapshot?.snapshotId]
  }
  const response = await fetch('/api/mixed-soak', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ event, ...data }),
    signal: AbortSignal.timeout(60_000),
  })
  if (!response.ok) throw new Error('report_' + response.status)
  return response.json()
}

function mounted(object) {
  if (!object) return false
  const result = exactPanelRender(useRenderStore.getState(), object)
  return !!result?.svg && useMountedSvgStore.getState().byPanel[object.id] === result.svg
}

function fontSize() {
  if (!mounted(panel()) || !document.querySelector('[data-authority="ready"]')) return null
  const scale = title()?.querySelector('g[transform]')?.getAttribute('transform')?.match(/scale\(([.0-9]+)/)
  return scale ? Math.round(Number(scale[1]) * 1e4) / 100 : null
}

function science() {
  const curves = [0, 1].map(index => {
    const paths = document.querySelectorAll('[data-element-svg] [id="axes_0.lines_' + index + '"] > path')
    check(paths.length === 1, 'curve_count')
    return ['d', 'style', 'transform'].map(field => paths[0].getAttribute(field))
  })
  baseline ??= JSON.stringify(curves)
  check(JSON.stringify(curves) === baseline, 'curve_changed')
  const glyphs = [...title().querySelectorAll('use')]
  check(glyphs.length && glyphs.every(node => {
    const ref = node.getAttribute('xlink:href') || node.getAttribute('href')
    return ref?.startsWith('#') && node.ownerSVGElement.querySelector('[id="' + CSS.escape(ref.slice(1)) + '"]')
  }), 'broken_glyph')
  return { glyphs: glyphs.length, vertices: curves.map(([d]) => d.split('L').length) }
}

// A newer exact drawing must never be replaced by a response for an earlier edit.
const fetchRequest = window.fetch
window.fetch = async function (input) {
  const url = input instanceof Request ? input.url : String(input)
  const request = pendingEdit && new URL(url, location.href).pathname === '/api/engine/render' ? pendingEdit : null
  if (request) request.requests++
  const start = clock()
  const response = await fetchRequest.apply(this, arguments)
  if (request) {
    request.http = clock() - start
    request.status = response.status
  }
  return response
}

async function edit(target) {
  const field = await wait(() => document.querySelector('[data-inspector-prop="fontsize"]'), 'inspector')
  field.focus()
  await frame()
  await frame()
  const prior = fontSize()
  const before = title()
  const bounds = before.getBoundingClientRect()
  check(prior && prior !== target && bounds.width > 1 && idle(), 'prior_edit')
  const sample = { target, prior, requests: 0, gap: 0 }
  pendingEdit = sample
  const start = clock()
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field, String(target))
  field.dispatchEvent(new InputEvent('input', { bubbles: true, data: String(target), inputType: 'insertText' }))
  field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true, cancelable: true }))
  const change = panel().overrides.find(p => p.gid === 'axes_0.title' && p.prop === 'fontsize')
  check(change?.value === target, 'lost_edit')
  let previous = start
  while (!sample.exact) {
    await frame()
    const now = clock()
    sample.gap = Math.max(sample.gap, now - previous)
    previous = now
    const current = title()
    const rect = current?.getBoundingClientRect()
    if (!sample.ink && rect?.width > 1 && rect.height > 0 && rect.bottom > 0 && rect.right > 0 &&
        rect.top < innerHeight && rect.left < innerWidth && Math.abs(rect.width - bounds.width) > 1 &&
        current.checkVisibility({ opacityProperty: true, visibilityProperty: true })) sample.ink = clock() - start
    const size = fontSize()
    if (size && current !== before) {
      check(size === target, 'stale_result')
      sample.exact = clock() - start
    }
    check(now - start < 40_000, 'render_timeout')
  }
  await frame()
  sample.nextFrame = clock() - start
  sample.gap = Math.max(sample.gap, sample.nextFrame - sample.exact)
  check(fontSize() === target && title().checkVisibility({ opacityProperty: true, visibilityProperty: true }), 'lost_frame')
  await wait(idle, 'pending_request')
  pendingEdit = null
  check(fontSize() === target && sample.ink && sample.status === 200 && sample.requests === 1, 'render_evidence')
  return { ...sample, ...science() }
}

async function save() {
  check(['saved', 'clean'].includes(await saveNow()), 'save_failed')
}

async function open(path, expected) {
  const old = currentProjectId()
  await useProjectStore.getState().open(path)
  await wait(() => currentProjectId() && currentProjectId() !== old && useProjectStore.getState().phase === 'open' && idle(), 'project_switch')
  await frame()
  openFastEdit('Fig1_kinetics.pdf')
  await wait(() => fontSize() && idle(), 'reopen')
  check(fontSize() === expected, 'lost_on_reopen')
}

function checkpoint(expected) {
  check(idle() && fontSize() === expected && !document.hidden, 'not_settled')
  const count = map => Object.keys(map).length
  const state = useRenderStore.getState()
  const doc = useDocumentStore.getState()
  return {
    size: fontSize(), objects: objects().length, history: doc.past.length + doc.future.length,
    svg: count(useMountedSvgStore.getState().byPanel), png: count(useMountedPngStore.getState().byPanel),
    byKey: count(state.byKey), latest: count(state.latest), elements: document.querySelectorAll('*').length,
    ...science(),
  }
}

async function exercise() {
  check(PerformanceObserver.supportedEntryTypes.includes('longtask'), 'missing_observer')
  let tasks = []
  const observer = new PerformanceObserver(list => {
    for (const entry of list.getEntries()) tasks.push([entry.startTime, entry.duration])
  })
  observer.observe({ type: 'longtask' })
  await wait(() => fontSize() && idle(), 'first_figure')
  const { cycles, warmup, period, lead, projects } = await send('start', science())
  const sizes = [9, 9]
  // On first add, fast edit intentionally creates one undoable action. Save
  // both projects through the app so every measured switch is a true reopen.
  await save()
  await open(projects[1], sizes[1])
  await save()
  await open(projects[0], sizes[0])
  tasks = []
  let start
  for (let i = -warmup; i < cycles; i++) {
    if (i === 0) start = clock()
    const sequence = i + warmup
    const current = sequence % 2
    check(fontSize() === sizes[current], 'before_cycle')
    const item = await wait(() => document.querySelector('[data-tree="elements"] [data-el="axes_0.title"]'), 'element_tree')
    const rect = item.getBoundingClientRect()
    for (const type of ['pointerdown', 'pointerup']) {
      item.dispatchEvent(new PointerEvent(type, {
        bubbles: true, cancelable: true, composed: true, pointerType: 'mouse', pointerId: 1, isPrimary: true,
        clientX: rect.x + rect.width / 2, clientY: rect.y + rect.height / 2, buttons: type === 'pointerdown' ? 1 : 0,
      }))
    }
    const edits = []
    for (let j = 0; j < 10; j++) {
      const target = (95 + (sequence * 7 + Math.floor(j / 2) * 3) % 19 + (j % 2 ? 30 : 0)) / 10
      edits.push(await edit(target))
      sizes[current] = target
      await pause(45)
    }
    await send('edits', { i, edits })
    await save()
    const extra = (await fetchPanels()).panels.find(p => p.id === 'Fig2_yield.pdf')
    const id = addPanelToCanvas(extra).id
    enterElementEdit(id)
    await wait(() => mounted(objects().find(o => o.id === id)) && idle(), 'second_render')
    useSelectionStore.getState().set([id])
    deleteSelected()
    await wait(() => !objects().some(o => o.id === id), 'close')
    enterElementEdit(panel().id)
    await wait(() => fontSize() && idle(), 'after_close')
    await save()
    check(fontSize() === sizes[current], 'after_save')
    const response = await send('interrupt', { i })
    check(response.recovered && fontSize() === sizes[current], 'recovery')
    await open(projects[1 - current], sizes[1 - current])
    await pause(550)
    const state = checkpoint(sizes[1 - current])
    await send('stable', { i, current, state })
    if (i >= 0) {
      const due = start + (i + 1) * period
      await waitUntil(due - lead)
      await send('cycle', { i, elapsed: clock() - start, state: checkpoint(sizes[1 - current]), tasks })
      await waitUntil(due)
    }
    tasks = []
  }
  // The last switch has checked only the other project. Reopen the last edited one too.
  const last = (cycles + warmup - 1) % 2
  await open(projects[last], sizes[last])
  observer.disconnect()
  await send('done', { elapsed: clock() - start, sizes, state: checkpoint(sizes[last]) })
}

exercise().catch(async e => {
  // Only send the fixed check label. Do not include exception text or project paths.
  const reason = /^[a-z_]{2,40}$/.test(e.message) ? e.message : 'exception'
  await send('failed', { reason }).catch(() => {})
})
