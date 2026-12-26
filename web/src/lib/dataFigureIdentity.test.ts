import { describe, expect, it } from 'vitest'

import { candidateIdentity } from '@/lib/dataFigureAdapter'

describe('candidateIdentity', () => {
  it('几个指标分开画时标题码相同，按指标名分开', () => {
    const c = { title_code: 'points_mean' }
    expect(candidateIdentity({ ...c, quantity: 'Length (mm)' })).not.toBe(candidateIdentity({ ...c, quantity: 'Mass (g)' }))
  })

  it('没有 quantity 时身份串与此前一致（文档里存过的照样认得出）', () => {
    expect(candidateIdentity({ title_code: 'points_mean' })).toBe('["points_mean",null,null]')
  })
})
