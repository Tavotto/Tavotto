/**
 * 舞台向外层报「接引擎到哪了」的两条约定（ADR 0229 §2）：
 *
 * 1. 外层要了接引擎（`cmd.live` 有值）期间，报出去的状态不会是 `off`——舞台里那份夹具还没加载完、副本请求还没发出去时也算
 *    「正在开」。否则外层会看到 `opening → off → ready` 这种抖动（按 `off` 判成「不接引擎」，左栏那句话跟着翻一下）。
 * 2. 外层不再要接引擎（`cmd.live` 由有值变成 null）之后，外层收到的最后一条进度一定是 `live: 'off'`：不接引擎的站不一定挂着
 *    进度上报，这时补发一条空进度；不补的话外层会一直拿着上一条路最后一次的进度。
 */
import { useEffect, useRef } from 'react'
import { postToParent, STAGE_PROGRESS, type StageCommand, type StageLiveState, type StageProgress } from './protocol'

/** 报给外层的接引擎状态 */
export function reportedLive(cmdLive: StageCommand['live'], state: StageLiveState): StageLiveState {
  if (!cmdLive) return 'off'
  return state === 'off' ? 'opening' : state
}

/** 不接引擎时的空进度（外层据此清掉上一条路的进度） */
export const OFF_PROGRESS: StageProgress = {
  type: STAGE_PROGRESS,
  tool: 'select',
  texts: [],
  live: 'off',
  render: null,
  selected: [],
  issues: [],
  ylabel: null,
  legendMoved: false,
  suggest: 'idle',
  todo: null,
  short: null,
  applied: false,
  exported: false,
  demo: 'idle',
  elementEdit: false,
  checked: true,
}

/**
 * `cmd.live` 从有值变成 null 时，若这一刻之后没有进度上报挂着（`reporting` 为假），发一条空进度；还挂着的话，上报自己会因
 * `live` 变了立刻按这一刻的真实进度重报一次（带 `live: 'off'`），不再另发空进度去盖掉它。
 *
 * 用普通 effect：同一次提交里，React 先跑完所有子组件的卸载清理（进度上报卸掉、不再报旧的 `ready`），再跑这里。
 */
export function useLiveOffNotice(cmdLive: StageCommand['live'], reporting: boolean, post: (msg: StageProgress) => void = postToParent): void {
  const prev = useRef(cmdLive)
  useEffect(() => {
    const was = prev.current
    prev.current = cmdLive
    if (was && !cmdLive && !reporting) post(OFF_PROGRESS)
  }, [cmdLive, reporting, post])
}
