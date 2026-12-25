/**
 * 投稿核对的字体嵌入行（ADR 0218 第 4 期 `font_embedding`）。取哪一条、是判据还是建议在后端
 * `journalfacts_fold.font_embedding_requirement` 一处，这里只拿它和这次写出的 PDF 的产物核验结果
 * （`manifest.checks.fonts_embedded`）对。已保存页与核对报告读的是同一份判过的行。
 *
 * * 存成位图 → 这一条不适用（没有字体对象）；
 * * 这次要写的 PDF 全部写成、且都是 `verified` / `not_applicable` → 通过（只作建议的不下「符合」）；
 * * 有 `failed` 的 → 留在「需要你确认」，按图点名；
 * * 其余（`unknown`，如 Type 3；没有 manifest；有图没导出）→ 不下结论。
 *
 * 保存之前、以及一次保存没走完时，PDF 这一行回到「需要你确认」（`files = null`）。
 */
import type { SubmissionCheckRequirement } from './api'
import type { SubmitFormat, SubmitSavedFile } from './submitReport'

export function judgeFontRows(
  reqs: SubmissionCheckRequirement[],
  format: SubmitFormat,
  files: readonly SubmitSavedFile[] | null,
): SubmissionCheckRequirement[] {
  let changed = false
  const out = reqs.map((r) => {
    if (r.check !== 'font_embedding') return r
    const advised = r.source_state === 'advice'
    const open = advised ? ('advice' as const) : ('confirm' as const)
    if (format !== 'pdf') {
      if (r.state === 'not_applicable') return r
      changed = true
      return { ...r, source_state: open, state: 'not_applicable' as const, per_canvas: [] }
    }
    if (!files && r.state === 'confirm' && !r.per_canvas.length) return r
    const per = (files ?? []).map((f) => {
      const embedded = f.status === 'done' ? f.manifest?.checks?.fonts_embedded : undefined
      const ok = !advised && (embedded === 'verified' || embedded === 'not_applicable')
      return {
        canvas: f.canvasId,
        state: ok ? ('pass' as const) : ('confirm' as const),
        ...(embedded === 'failed' ? { unembedded: true } : {}),
      }
    })
    const pass = per.length > 0 && per.every((p) => p.state === 'pass')
    changed = true
    return {
      ...r,
      source_state: pass ? ('preflight' as const) : open,
      state: pass ? ('pass' as const) : ('confirm' as const),
      per_canvas: per,
    }
  })
  return changed ? out : reqs
}
