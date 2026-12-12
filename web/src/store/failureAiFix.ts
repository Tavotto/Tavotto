import { captureProjectEpoch, type ProjectEpochGuard } from '@/lib/projectEpoch'
import type { PanelObject } from '@/types/document'
import { useAiFixStore } from '@/store/aiFixStore'
import { keyOfTarget, scriptTarget, useProjectPreparationStore, type PrepEntry } from '@/store/projectPreparationStore'
import { requestRender } from '@/store/renderScheduler'
import { useUiStore } from '@/store/uiStore'

/**
 * 画布上一张图渲染失败、脚本自己报错时，失败卡上的「让 AI 修复」（用户 2026-12：修复入口要一眼够得着，不用先选图 / 开属性栏）。
 *
 * 「让 AI 修复」要有一次**失败的准备运行**（`session_id` + `attempt_id`）才起得来；画布渲染失败本身不产生它。所以：
 *  - 准备会话里已经有这个脚本的失败运行、且给出 `ai_fix` / `connect_ai`：直接走 `aiFixStore.request`（与准备卡那颗按钮同一个入口）；
 *  - 没有：用现成的「打开并运行」入口 `open(scriptTarget, { run: true })` 跑一次（按这个脚本现有的运行配置，卡会替用户停在任何
 *    要他先看的事上：运行目录 / 环境 / 数据 / 必填参数 / 沿用参数），打开准备卡；**这一次新尝试**以失败收场且给出 `ai_fix` /
 *    `connect_ai` 时，自动接着 `request`（同意 / 隐私 / 可用条件都在 `request` 里，一步不跳）；成功就重试这些失败的渲染（卡自己没了）；
 *    给出别的出路（缺包 / 运行目录 / 数据）就留在准备卡那一句上，不替用户决定。
 *
 * 接续记号 = 项目代 + 条目键 + 会话号 + 尝试号，每次点击至多接一次；用户取消、换项目、改了参数重开、另起一次尝试，都丢掉不接。
 * 打开并运行带来的「跑完自动进入编辑」在这里关掉——这次要的是修好那张已在画布上的图，不是再放一张。
 */
const AI_REMEDIES: ReadonlySet<string> = new Set(['ai_fix', 'connect_ai'])
/** 点击后这么久还没看到新尝试（卡停在了要用户先答的事上）：不再等，不替用户接 */
const NO_ATTEMPT_MS = 20_000

/** 准备条目里这个脚本的失败运行是否给出了 AI 修复的出口 */
export function aiRemedyOf(entry: PrepEntry | undefined) {
  const report = entry?.report
  if (!entry || !report || report.outcome.kind !== 'failed') return null
  const remedy = report.remedy?.kind
  if (!remedy || !AI_REMEDIES.has(remedy)) return null
  return { entryKey: entry.key, session: report.session_id, attempt: report.provider.attempt_id }
}

interface Pending {
  guard: ProjectEpochGuard
  key: string
  script: string
  targetJson: string
  /** 点击之前这个条目最后一次尝试的编号；没跑过 = null */
  baseline: string | null
  lock: string | null
  panels: PanelObject[]
  unsub: () => void
  timer: ReturnType<typeof setTimeout> | null
}
let pending: Pending | null = null

const pairOf = (e: PrepEntry) => (e.report ? `${e.report.session_id}\u0000${e.report.provider.attempt_id ?? ''}` : '')

export function dropFailureAiFix(): void {
  if (!pending) return
  pending.unsub()
  if (pending.timer) clearTimeout(pending.timer)
  pending = null
}

function evaluate(p: Pending): void {
  if (pending !== p) return
  const store = useProjectPreparationStore
  const e = store.getState().entries[p.key]
  if (!p.guard.still() || !e || JSON.stringify(e.target) !== p.targetJson) return dropFailureAiFix()
  // 「跑完自动进入编辑」在这里关掉（见上）；认领之后才会武装，这里每次变化都看一眼
  if (e.armed) store.setState((s) => ({ entries: { ...s.entries, [p.key]: { ...s.entries[p.key], armed: false } } }))
  const report = e.report
  if (!report) return
  const pair = pairOf(e)
  if (p.lock === null) {
    // `open()` 先落一份**运行前**的检查报告（有会话号、尝试号还是空的），换会话时也可能带着旧尝试号：都不是这次点击起的那一次
    const attempt = report.provider.attempt_id ?? null
    if (attempt === null || attempt === p.baseline) return
    p.lock = pair
    if (p.timer) clearTimeout(p.timer)
    p.timer = null
  } else if (pair !== p.lock) {
    return dropFailureAiFix() // 另起了一次尝试 / 换了会话
  }
  const kind = report.outcome.kind
  if (kind === 'pending' || kind === 'running') return
  const ai = aiRemedyOf(e)
  const panels = p.panels
  const script = p.script
  dropFailureAiFix()
  if (ai) {
    void useAiFixStore.getState().request(ai.entryKey, { session_id: ai.session, script, attemptId: ai.attempt })
  } else if (kind === 'succeeded') {
    for (const panel of panels) requestRender(panel, true)
  }
  // 其余出路（缺包 / 运行目录 / 数据 / 取消 / 没出图）：留在准备卡上，由那一句说
}

export function startFailureAiFix(script: string, panels: PanelObject[]): void {
  const store = useProjectPreparationStore
  const target = scriptTarget(script)
  const key = keyOfTarget(target)
  const direct = aiRemedyOf(store.getState().entries[key])
  dropFailureAiFix()
  if (direct) {
    // 与准备卡的「交给 AI 修复」同一个入口：没连 AI 去设置页连，已连就开始修复；进度与结果在准备卡里，把它打开并指到这个条目上
    store.setState({ focus: key })
    useUiStore.getState().setGuideCard('card')
    void useAiFixStore.getState().request(direct.entryKey, { session_id: direct.session, script, attemptId: direct.attempt })
    return
  }
  const prev = store.getState().entries[key]
  const p: Pending = {
    guard: captureProjectEpoch(() => store.getState().epoch),
    key,
    script,
    targetJson: JSON.stringify(target),
    baseline: prev?.report?.provider.attempt_id ?? null,
    lock: null,
    panels,
    unsub: () => {},
    timer: null,
  }
  pending = p
  p.unsub = store.subscribe(() => evaluate(p))
  void store
    .getState()
    .open(target, { show: true, run: true })
    .then(() => {
      if (pending === p && p.lock === null) {
        evaluate(p)
        if (pending === p && p.lock === null) p.timer = setTimeout(() => pending === p && dropFailureAiFix(), NO_ATTEMPT_MS)
      }
    })
}
