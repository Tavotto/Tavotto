import { describe, expect, it } from 'vitest'
import { effectiveStatus, samePatches, type PlanStatusInput } from '@/lib/changePlanApply'
import { REDRAW_FRAME_OVERRIDE } from '@/lib/scriptedBitmaps'

/**
 * 慢机器上的误判（合并组 posix-e2e：change-plan.spec 卡在「图已改过」）：PDF 原件进单图编辑后，后台会自动落一条
 * `figure.frame = "savefig"`（「用脚本重画」记号，不改任何东西，`redrawPdfOriginalsWithScript`）。它落在「发出指令」之后、
 * 方案回来之前，方案的 `base_patches` 是 []，文档里却已是 [记号]——只比 override 就判成「图已改过」。
 * 记号不是谁的修改（与项目默认的文字居中同类），比较时不算；真改了的内容、换了素材仍然对不上。
 */
const source = { fileId: 'Fig1.pdf', script: 'fig1.py' }
const width = { gid: 'axes_0.lines_0', prop: 'linewidth', value: 4 }
const plan = (base: unknown[]): PlanStatusInput => ({
  status: 'ready',
  plan: { base_patches: base, base: { target: 'Fig1.pdf' } },
  source,
})
const frame = { ...REDRAW_FRAME_OVERRIDE }

describe('方案卡待确认判据：「用脚本重画」记号不算修改', () => {
  it('方案生成期间自动落了重画记号：仍是待确认', () => {
    expect(effectiveStatus(plan([]), [frame], source)).toBe('ready')
  })

  it('samePatches：带不带重画记号是同一件事', () => {
    expect(samePatches([frame, width], [width])).toBe(true)
  })

  it('该过期的仍过期：记号之外用户又改了东西', () => {
    expect(effectiveStatus(plan([]), [frame, width], source)).toBe('stale')
  })

  it('该过期的仍过期：记号之外的 override 值变了', () => {
    expect(effectiveStatus(plan([width]), [frame, { ...width, value: 2 }], source)).toBe('stale')
  })

  it('该过期的仍过期：换了素材，即使 override 只剩记号', () => {
    expect(effectiveStatus(plan([]), [frame], { fileId: 'Other.pdf', script: 'fig1.py' })).toBe('stale')
  })

  it('该过期的仍过期：脚本换了', () => {
    expect(effectiveStatus(plan([]), [frame], { fileId: 'Fig1.pdf', script: 'other.py' })).toBe('stale')
  })

  it('该过期的仍过期：另一个值的 frame 不是记号', () => {
    expect(effectiveStatus(plan([]), [{ gid: 'figure', prop: 'frame', value: 'tight' }], source)).toBe('stale')
  })
})
