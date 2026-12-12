// 版面建议待办（ADR 0235）：卡上只是一行提示，不是勾选框，也不进「改这 N 项」的计数。
import { describe, expect, it } from 'vitest'
import { todoChecked } from '@/store/changePlanStore'
import type { ChangePlanTodo } from '@/lib/api'

describe('layout todo', () => {
  it('is never checked, so it is never counted or executed', () => {
    const t: ChangePlanTodo = { key: 't1', label: '三张图的图例保持一致', kind: 'layout' }
    expect(todoChecked({ unchecked: {}, todoOff: {} }, t)).toBe(false)
    const fig: ChangePlanTodo = { key: 't2', label: 'x', kind: 'figure', group_key: 'g1' }
    expect(todoChecked({ unchecked: {}, todoOff: {} }, fig)).toBe(true)
  })
})
