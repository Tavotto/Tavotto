import { describe, expect, it } from 'vitest'
import { ellipsize, ellipsizeName, ellipsizePath, pathUnits } from './middleEllipsis'

/** 等宽：每个字 1 格；中文版：CJK 2 格 */
const mono = (s: string) => Array.from(s).length
const cjk = (s: string) => Array.from(s).reduce((n, c) => n + (/[\u3000-\u9fff\uff00-\uffef]/.test(c) ? 2 : 1), 0)

describe('ellipsizeName', () => {
  it('放得下原样返回', () => {
    expect(ellipsizeName('Fig1.pdf', mono, 8)).toBe('Fig1.pdf')
  })
  it('保头保尾、尾带扩展名与区分后缀，不是尾部截断', () => {
    const a = ellipsizeName('Q4-board-deck-final-v3.pdf', mono, 20)
    const b = ellipsizeName('Q4-board-deck-final-v4-notes.pdf', mono, 20)
    expect(mono(a)).toBeLessThanOrEqual(20)
    expect(mono(b)).toBeLessThanOrEqual(20)
    expect(a).toMatch(/^Q4-b.*….*v3\.pdf$/)
    expect(b).toMatch(/^Q4-b.*….*notes\.pdf$/)
    expect(a).not.toBe(b)
    expect(a.endsWith('…')).toBe(false)
  })
  it('宽度尽量用满', () => {
    const s = ellipsizeName('abcdefghijklmnopqrstuvwxyz.png', mono, 15)
    expect(mono(s)).toBe(15)
    expect(s.endsWith('.png')).toBe(true)
  })
  it('中文按字宽算，不劈开字符', () => {
    const s = ellipsizeName('第二季度销售数据汇总_最终版_v3.xlsx', cjk, 24)
    expect(cjk(s)).toBeLessThanOrEqual(24)
    expect(s).toContain('…')
    expect(s.endsWith('v3.xlsx')).toBe(true)
    expect(s.startsWith('第二')).toBe(true)
  })
  it('emoji / 组合字符不被劈开', () => {
    const s = ellipsizeName('👩‍🔬实验结果图👩‍🔬终稿.png', mono, 8)
    expect(s).not.toMatch(/\u200d…|…\u200d/)
  })
  it('极窄时退成最小形态而不是空', () => {
    expect(ellipsizeName('abcdef.pdf', mono, 1)).toBe('…')
    expect(ellipsizeName('abcdef.pdf', mono, 2)).toBe('…f')
  })
  it('minTail 抬高尾部', () => {
    const s = ellipsizeName('abcdefghijklmnopqrstuvwxyz', mono, 12, 8)
    expect(s.endsWith('stuvwxyz')).toBe(true)
  })
})

describe('pathUnits', () => {
  it('分隔符归入后一段，末尾分隔符并进最后一段', () => {
    expect(pathUnits('/Users/me/figs')).toEqual(['/Users', '/me', '/figs'])
    expect(pathUnits('C:\\Users\\me\\figs\\')).toEqual(['C:', '\\Users', '\\me', '\\figs\\'])
    expect(pathUnits('~/a/b')).toEqual(['~', '/a', '/b'])
  })
})

describe('ellipsizePath', () => {
  const p = '/Users/jiaqi/Library/Scratchpad/e2e/tmpcpvzgpvb/figures'
  it('放得下原样', () => {
    expect(ellipsizePath(p, mono, 80)).toBe(p)
  })
  it('开头与结尾都保住，中间 /…（不是左截断）', () => {
    const s = ellipsizePath(p, mono, 36)
    expect(mono(s)).toBeLessThanOrEqual(36)
    expect(s.startsWith('/Users')).toBe(true)
    expect(s.endsWith('/figures')).toBe(true)
    expect(s).toContain('/…/')
    expect(s.startsWith('…')).toBe(false)
  })
  it('有余量时头尾各多留几级，且宽度用得满', () => {
    const wide = ellipsizePath(p, mono, 45)
    const narrow = ellipsizePath(p, mono, 30)
    expect(mono(wide)).toBeGreaterThan(mono(narrow))
    expect(wide.endsWith('/tmpcpvzgpvb/figures')).toBe(true)
  })
  it('Windows 盘符与反斜杠', () => {
    const s = ellipsizePath('C:\\Users\\wang\\Documents\\论文\\图表\\Figure_final.pdf', cjk, 34)
    expect(cjk(s)).toBeLessThanOrEqual(34)
    expect(s.startsWith('C:')).toBe(true)
    expect(s).toContain('\\…\\')
    expect(s.endsWith('Figure_final.pdf')).toBe(true)
  })
  it('最后一段太长：对它做头尾保留，仍保住开头', () => {
    const s = ellipsizePath('/Users/me/a-very-long-figure-name-for-the-journal-final-v3.pdf', mono, 34)
    expect(mono(s)).toBeLessThanOrEqual(34)
    expect(s.startsWith('/Users/…/')).toBe(true)
    expect(s.endsWith('v3.pdf')).toBe(true)
  })
  it('窄到放不下开头一级：只留 …/ + 最后一段的头尾', () => {
    const s = ellipsizePath('/Users/me/a-very-long-figure-name-for-the-journal-final-v3.pdf', mono, 16)
    expect(mono(s)).toBeLessThanOrEqual(16)
    expect(s.startsWith('…/')).toBe(true)
    expect(s.endsWith('v3.pdf')).toBe(true)
  })
  it('只有一两级的路径当文件名处理', () => {
    expect(ellipsizePath('/abcdefghijklmnop.pdf', mono, 10)).toMatch(/^\/.*….*\.pdf$/)
  })
  it('ellipsize 按 kind 分派', () => {
    expect(ellipsize(p, 'path', mono, 36)).toBe(ellipsizePath(p, mono, 36))
    expect(ellipsize('abcdefghijklmno.png', 'name', mono, 10)).toBe(ellipsizeName('abcdefghijklmno.png', mono, 10))
  })
})

describe('ellipsizePath：末尾的上级目录优先、宽度用满', () => {
  const a = '/private/tmp/claude-501/scratch/home/Library/科研数据/第三章-等离子体放电实验/figures'
  const b = '/private/tmp/claude-501/scratch/home/Documents/Nature/Extended-Data-Figure-5/figures'
  it('只有上级目录不同的两条路径：省略结果不相同', () => {
    for (const w of [24, 28, 32, 36, 40, 50]) {
      const x = ellipsizePath(a, cjk, w)
      const y = ellipsizePath(b, cjk, w)
      expect(x, `w=${w}`).not.toBe(y)
      expect(cjk(x)).toBeLessThanOrEqual(w)
      expect(cjk(y)).toBeLessThanOrEqual(w)
    }
  })
  it('上级整段放不下时对它头尾保留，填满剩余宽度', () => {
    const s = ellipsizePath(a, cjk, 34)
    expect(s.startsWith('/private/…/')).toBe(true)
    expect(s.endsWith('/figures')).toBe(true)
    expect(s).toMatch(/第.*….*验\/figures$/)
    expect(cjk(s)).toBeGreaterThanOrEqual(34 - 2)
  })
  it('紧挨着的上级整段放不下时对它头尾保留，宽度用满（不留大段空白）', () => {
    for (const w of [20, 24, 28, 32]) {
      const s = ellipsizePath(b, mono, w)
      expect(mono(s)).toBeLessThanOrEqual(w)
      expect(mono(s)).toBeGreaterThanOrEqual(w - 4)
    }
  })
  it('紧挨着的上级已完整时：更上面的级别只加整段，不出现残片', () => {
    const p = '/private/tmp/ui-preview-long-name-xyz/示例图/figures'
    for (let w = 14; w < mono(p); w++) {
      const s = ellipsizePath(p, cjk, w)
      expect(cjk(s)).toBeLessThanOrEqual(w)
      // 已含「/示例图/figures」整段时，中间只能是整段或单个 `/…`，不能有 `ui-…ew` 这种半段
      if (s.includes('/示例图/figures')) expect(s).not.toMatch(/\/[^/…]+…[^/…]*\/示例图/)
    }
    expect(ellipsizePath(p, cjk, 30)).toBe('/private/tmp/…/示例图/figures') // 右边留一点空，不加半段 `ui-…yz`
  })
  it('剩余宽度不到 4 个有意义的字时不显示那一段', () => {
    const s = ellipsizePath('/Users/me/abcdefghijkl/figures', mono, 19)
    expect(s).toBe('/Users/me/…/figures') // 没有残缺的上级片段；多出来的空给开头第二级
  })
  it('用户目录开头：末尾的上级优先于开头第二级', () => {
    const s = ellipsizePath('/Users/jiaqi/Library/Mobile/论文数据/图/figures', mono, 24)
    expect(s.startsWith('/Users/…')).toBe(true)
    expect(s.endsWith('/figures')).toBe(true)
    expect(s).toContain('/图/figures')
  })
})
