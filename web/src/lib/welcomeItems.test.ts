import { describe, expect, it } from 'vitest'
import type { PanelInfo, ProjectScan } from '@/lib/api'
import { pendingCount, pendingScripts, welcomeItems, welcomeItemKey } from '@/lib/welcomeItems'

const panel = (id: string, script?: string, over: Partial<PanelInfo> = {}): PanelInfo => ({
  id,
  name: id,
  folder: '.',
  kind: 'pdf',
  native_w_mm: 80,
  native_h_mm: 60,
  mtime: 1,
  ...(script ? { source_script: script } : {}),
  ...over,
})

/** 真实夹具的形状：后端按静态推断把还没跑过的脚本也登记了（`registered: true`） */
const scanOf = (scripts: Array<[string, { registered?: boolean; role?: 'plot' | 'auxiliary' | 'unknown' }?]>): ProjectScan =>
  ({
    targets: scripts.map(([script, o]) => ({
      script,
      role: o?.role ?? 'plot',
      evidence: '',
      registered: o?.registered ?? true,
      entry: null,
      scope: null,
      checked: true,
      session_target: { script },
    })),
  }) as unknown as ProjectScan

const ALL = { mode: 'folder', scripts: [] } as never

describe('欢迎状态的清单：同名配对只在界面上去重', () => {
  it('同一文件夹、去扩展名后同名、且那张图没有来源脚本：只算图，脚本不再另列（根目录与子文件夹各一例）', () => {
    const scan = scanOf([['argv_plot.py', { registered: false }], ['tools/fig2.py'], ['other.py']])
    const panels = [panel('argv_plot.pdf', undefined, { folder: '.' }), panel('tools/fig2.pdf', undefined, { folder: 'tools' })]
    expect(pendingScripts(panels, scan)).toEqual(['other.py'])
    const items = welcomeItems(panels, ALL, scan)
    expect(items.filter((i) => i.kind === 'figure')).toHaveLength(2)
    expect(pendingCount(items)).toBe(1)
  })

  it('图已有别的来源脚本、或不在同一文件夹：不合并，脚本仍是待生成', () => {
    const scan = scanOf([['plot.py'], ['tools/fig2.py']])
    const panels = [
      panel('plot.pdf', 'other_script.py', { folder: '.' }), // 已有别的来源脚本
      panel('fig2.pdf', undefined, { folder: '.' }), // 同名但不在 tools/
    ]
    expect(pendingScripts(panels, scan)).toEqual(['plot.py', 'tools/fig2.py'])
  })
})

describe('欢迎状态的清单：已有的图 ∪ 尚未生成的脚本', () => {
  it('registered=true 但素材清单里没有它的图（没有输出）：仍算待生成；registered 取值不影响判据', () => {
    for (const registered of [true, false]) {
      expect(pendingScripts([], scanOf([['never_run.py', { registered }]]))).toEqual(['never_run.py'])
    }
    // 反过来：registered=false 但已有图指向它，不算待生成
    expect(pendingScripts([panel('a.pdf', 'a.py')], scanOf([['a.py', { registered: false }]]))).toEqual([])
  })


  it('9 个脚本、3 张已有的图（脚本都是 registered:true）：3 张图 + 6 个待生成，共 9 项', () => {
    const names = Array.from({ length: 9 }, (_, i) => `fig${i + 1}.py`)
    const panels = names.slice(0, 3).map((s, i) => panel(`fig${i + 1}.pdf`, s))
    const items = welcomeItems(panels, ALL, scanOf(names.map((n) => [n])))
    expect(items).toHaveLength(9)
    expect(items.filter((i) => i.kind === 'figure')).toHaveLength(3)
    expect(pendingCount(items)).toBe(6)
    // 已有的图排在前面，待生成的按脚本顺序
    expect(items.slice(3).map((i) => (i.kind === 'script' ? i.script : ''))).toEqual(names.slice(3))
    expect(new Set(items.map(welcomeItemKey)).size).toBe(9)
  })

  it('不重复：有图的脚本不再算待生成；同一脚本的多张图只出现图', () => {
    const panels = [panel('a1.pdf', 'a.py'), panel('a2.pdf', 'a.py')]
    const items = welcomeItems(panels, ALL, scanOf([['a.py'], ['b.py']]))
    expect(items.map(welcomeItemKey)).toEqual(['figure:a1.pdf', 'figure:a2.pdf', 'script:b.py'])
  })

  it('辅助脚本与无法判定的脚本不算图；扫描还没回来时只有已有的图', () => {
    const scan = scanOf([['plot.py'], ['util.py', { role: 'auxiliary' }], ['x.py', { role: 'unknown' }]])
    expect(pendingScripts([], scan)).toEqual(['plot.py'])
    expect(pendingScripts([], null)).toEqual([])
    expect(welcomeItems([panel('a.pdf')], ALL, null)).toHaveLength(1)
  })

  it('范围之外被藏起来的图：脚本不再重复算一项待生成，图本身也不列出（计数 = 列出的项数）', () => {
    const scope = { mode: 'scripts', scripts: ['other.py'] } as never
    const items = welcomeItems([panel('a.pdf', 'a.py')], scope, scanOf([['a.py']]))
    expect(items).toHaveLength(0)
  })

  it('没有待生成项时 pendingCount 为 0（说明只留第一句）', () => {
    expect(pendingCount(welcomeItems([panel('a.pdf', 'a.py')], ALL, scanOf([['a.py']])))).toBe(0)
  })
})
