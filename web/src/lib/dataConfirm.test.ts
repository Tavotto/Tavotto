import { describe, expect, it } from 'vitest'
import { confirmStateOf } from './dataConfirm'

const cand = (over: Record<string, unknown>) => ({ id: 'c', title_code: 'x', why_code: 'x', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '', thumb: '', ...over }) as never

describe('confirmStateOf（数据页右栏与对话卡片共用）', () => {
  it('现成误差列没说明种类、没点选 = 待确认，当前写「还不确定」；点选过就不再待确认', () => {
    const c = cand({ error: 'unknown', error_source: 'column', error_column: 'err' })
    expect(confirmStateOf(c, {}, false, false)).toMatchObject({ pendingError: true, errorNow: 'unsure', errorLocked: false })
    expect(confirmStateOf(c, { error: 'sem' }, false, false).pendingError).toBe(false)
  })
  it('列名说明了种类 = 已知且锁定', () => {
    expect(confirmStateOf(cand({ error: 'sd', error_source: 'column', error_stated: true }), {}, false, false)).toMatchObject({ pendingError: false, errorDone: true, errorLocked: true })
  })
  it('重复测量问过没答 = 待确认；答了明确的就完成', () => {
    expect(confirmStateOf(null, {}, false, true).pendingDesign).toBe(true)
    expect(confirmStateOf(null, { design: 'repeated' }, false, true).pendingDesign).toBe(false)
    expect(confirmStateOf(null, { design: 'unsure' }, false, true).pendingDesign).toBe(true)
  })
  it('各列种类不一致且有列未知 = 待确认（mixed）', () => {
    const c = cand({ error: null, error_columns: [{ y: 'a', column: 'ea', kind: 'sd', stated: true }, { y: 'b', column: 'eb', kind: 'unknown', stated: false }] })
    expect(confirmStateOf(c, {}, false, false)).toMatchObject({ pendingError: true, errorNow: 'mixed', mixedUnsure: true })
  })
})
