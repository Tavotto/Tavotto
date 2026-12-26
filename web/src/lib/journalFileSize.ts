/**
 * 投稿核对的单个图文件大小行（ADR 0218 第 4 期 `file_size_max`）。上限与两条字节线在后端
 * `journalfacts_fold.file_size_cap` 一处，这里只拿它和这次写出的文件的真实字节数对。已保存页与核对报告读的是
 * 同一份判过的行。
 *
 * * 这次要写的文件全部写成、且都不超过 `pass_max` → 这一条通过；
 * * 有超过 `over_above` 的 → 留在「需要你确认」，按图点名；
 * * 其余（两条线之间、没拿到字节数、有图没导出）→ 不下结论。
 *
 * 保存之前、以及一次保存没走完时，这一行回到「需要你确认」（`files = null`）。
 */
import type { SubmissionCheckRequirement } from './api'
import type { SubmitSavedFile } from './submitReport'

export function judgeFileSizeRows(
  reqs: SubmissionCheckRequirement[],
  files: readonly SubmitSavedFile[] | null,
): SubmissionCheckRequirement[] {
  let changed = false
  const out = reqs.map((r) => {
    const cap = r.file_size
    if (!cap) return r
    const per = (files ?? []).map((f) => {
      const bytes = f.status === 'done' ? f.bytes : undefined
      const over = bytes !== undefined && bytes > cap.over_above
      const fits = bytes !== undefined && bytes <= cap.pass_max
      return { canvas: f.canvasId, state: fits ? ('pass' as const) : ('confirm' as const), ...(over ? { over } : {}) }
    })
    const pass = per.length > 0 && per.every((p) => p.state === 'pass')
    const state = pass ? ('pass' as const) : ('confirm' as const)
    if (!files && r.state === 'confirm' && !r.per_canvas.length) return r
    changed = true
    return { ...r, source_state: pass ? ('preflight' as const) : ('confirm' as const), state, per_canvas: per }
  })
  return changed ? out : reqs
}
