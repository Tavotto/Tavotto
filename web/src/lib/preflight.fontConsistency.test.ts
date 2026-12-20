import { describe, expect, it } from 'vitest'
import { familyKey } from './preflight'

describe('各图字体不一致：族名折叠键与 Python 同值', () => {
  it.each([
    ['Times New Roman', 'timesnewroman'],
    ['TimesNewRomanPSMT', 'timesnewroman'],
    ['times-new_roman', 'timesnewroman'],
    ['Helvetica', 'helvetica'],
    ['psmt', 'psmt'],
    ['宋体', '宋体'],
  ])('%s → %s', (name, key) => {
    expect(familyKey(name)).toBe(key)
  })
})
