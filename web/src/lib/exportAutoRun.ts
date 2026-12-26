import { currentProjectId } from '@/lib/session'
import { captureProjectEpoch, type ProjectEpochGuard } from '@/lib/projectEpoch'
import { useProjectPreparationStore, keyOfTarget, scriptTarget, finishedWithFigures } from '@/store/projectPreparationStore'
import { isBusyPhase, scriptRunEpoch, useScriptRunStore, whenScriptIdle } from '@/store/scriptRunStore'

/**
 * 导出 SVG 前的「自动运行脚本」（维护者 2026-12-17 批准）。EPS 不走这里（见 `ExportDialog.autoRunNeeds`）。
 *
 * SVG 要核**同一次运行**的快照（后端不替用户重跑脚本，那是有意的）：
 * 本会话没跑过脚本的图，后端只能说「请先运行这张图的脚本」。这里在导出开始时替用户跑一次——
 * 动作就是素材库「运行」按钮在后端落到的那一条（`/api/registry/probe`，经 `scriptRunStore.run`），
 * 后端的前提（本次运行写下快照 / 建好活 Figure）由 `tests/test_export_svg.py` 里的 `run_script` 用例看护。
 *
 * 只在导出时、每个脚本每个会话最多一次；跑不通的图不挡其余格式，由对话框说一句话。
 * 落在「要用户回答」的门上（运行目录 / 准备依赖 / 找不到数据）的脚本同样算跑不通：
 * 那几个框由 `scriptRunStore` 照旧弹出，导出不替用户答。
 */
export interface AutoRunTarget {
  /** 图 id（素材 id 或 `runtime:…`），对话框据它把失败对回格式 */
  id: string
  script: string
  /** 带参数运行产出的图：用原运行配置重跑，不拿无参数重跑去整条替换旧图；缺席 = 沿用草稿 */
  runConfig?: string
}

/** 一次自动运行最长等多久（毫秒）：超时按失败算，不无限转圈 */
export const AUTO_RUN_TIMEOUT_MS = 180_000

const ranOnce = new Map<string, number>()
const memoKey = (t: Pick<AutoRunTarget, 'script' | 'runConfig'>) =>
  `${currentProjectId() ?? ''}\u0000${t.script}\u0000${t.runConfig ?? ''}`

/** 捕获行的运行配置与请求的是否同一种（判据同 `sameRun`：缺席 / null 都按空串） */
const sameConfig = (a: string | null | undefined, b: string | null | undefined) => (a ?? '') === (b ?? '')

/** 这个脚本本会话已经成功跑过（导出自动跑过 / 试运行捕获过 / 准备会话跑出过图）：不重跑 */
export function ranThisSession(t: Pick<AutoRunTarget, 'script' | 'runConfig'>): boolean {
  if (ranOnce.get(memoKey(t)) === scriptRunEpoch()) return true
  const row = useScriptRunStore.getState().byScript[t.script]
  if ((row?.phase === 'captured_one' || row?.phase === 'captured_many') && sameConfig(row.runConfig, t.runConfig)) return true
  const entry = useProjectPreparationStore.getState().entries[keyOfTarget(scriptTarget(t.script))]
  return !!entry && entry.pj === currentProjectId() && finishedWithFigures(entry.report)
}

export interface AutoRunOutcome {
  ok: AutoRunTarget[]
  failed: AutoRunTarget[]
}

const sameRun = (a: AutoRunTarget, b: AutoRunTarget) => a.script === b.script && (a.runConfig ?? '') === (b.runConfig ?? '')

/**
 * 依次运行 `targets`（同一脚本同一配置只跑一次，别人正在跑的先等它跑完）。
 * `signal` 中止 = 不再起新的运行，也不取消不是我们发起的那一次。
 */
export async function runScriptsForExport(
  targets: readonly AutoRunTarget[],
  opts: { signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<AutoRunOutcome> {
  const timeoutMs = opts.timeoutMs ?? AUTO_RUN_TIMEOUT_MS
  const ok: AutoRunTarget[] = []
  const failed: AutoRunTarget[] = []
  const done: Array<{ t: AutoRunTarget; good: boolean }> = []
  // 发起那一刻的项目代际：每次等待返回、每次起新运行之前都核对，变了立即停手（按「已中止」返回）
  const owner = captureProjectEpoch(scriptRunEpoch)
  for (const t of targets) {
    if (opts.signal?.aborted || !owner.still()) break
    const prior = done.find((d) => sameRun(d.t, t))
    if (prior) {
      ;(prior.good ? ok : failed).push(t)
      continue
    }
    const good = await runOne(t, timeoutMs, opts.signal, owner)
    if (!owner.still()) break
    done.push({ t, good })
    ;(good ? ok : failed).push(t)
  }
  return { ok, failed }
}

async function runOne(t: AutoRunTarget, timeoutMs: number, signal: AbortSignal | undefined, owner: ProjectEpochGuard): Promise<boolean> {
  if (ranThisSession(t)) return true
  let timedOut = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const deadline = new Promise<'timeout'>((resolve) => { timer = setTimeout(() => { timedOut = true; resolve('timeout') }, timeoutMs) })
  try {
    return await runBeforeDeadline(t, deadline, () => timedOut, signal, owner)
  } finally {
    clearTimeout(timer)
  }
}

async function runBeforeDeadline(
  t: AutoRunTarget,
  deadline: Promise<'timeout'>,
  isTimedOut: () => boolean,
  signal: AbortSignal | undefined,
  owner: ProjectEpochGuard,
): Promise<boolean> {
  if (!owner.still()) return false
  // 别的入口正在跑同一个脚本：等它跑完（同脚本后端只许一个在跑），之后按结果判
  if ((await Promise.race([whenScriptIdle(t.script).then(() => 'idle' as const), deadline])) === 'timeout') return false
  if (signal?.aborted || !owner.still()) return false
  if (ranThisSession(t)) return true
  const store = useScriptRunStore.getState()
  const epoch = scriptRunEpoch()
  const started = store.run(t.script, t.runConfig, 'passive').then(() => 'settled' as const)
  const res = await Promise.race([started, deadline])
  if (res === 'timeout' || isTimedOut()) {
    // 是我们发起的这一次：超时就取消它
    const row = useScriptRunStore.getState().byScript[t.script]
    if (row && isBusyPhase(row.phase)) useScriptRunStore.getState().cancel(t.script)
    return false
  }
  if (scriptRunEpoch() !== epoch) return false
  if (!owner.still()) return false
  const row = useScriptRunStore.getState().byScript[t.script]
  const good = (row?.phase === 'captured_one' || row?.phase === 'captured_many') && sameConfig(row.runConfig, t.runConfig)
  if (good) ranOnce.set(memoKey(t), epoch)
  return good
}

/** 测试用：清空本会话的「已自动运行」记忆 */
export function __resetAutoRunMemoForTests(): void {
  ranOnce.clear()
}
