import { describe, expect, it } from 'vitest'
import type { EditableField } from '@/lib/api'
import { ROLE_PROFILES } from './roleProfiles'
import { controlKindOf, fieldVisible, isPercentField, presentFields } from './registry'

const f = (prop: string, type: EditableField['type'] = 'number', group?: string): EditableField =>
  ({ prop, type, value: 0, ...(group ? { group } : {}) }) as EditableField

const opts = (overridden: string[] = [], values: Record<string, unknown> = {}) => ({
  isOverridden: (p: string) => overridden.includes(p),
  read: (p: string) => values[p],
})

describe('presentFields：角色模板分桶', () => {
  it('line：颜色/线宽/线型/marker 在首屏，alpha 在更多，zorder 在高级', () => {
    const fields = [
      f('color', 'color'), f('linewidth'), f('linestyle', 'enum'),
      f('marker', 'enum'), f('markersize'), f('alpha'),
      f('zorder', 'number', '排列'), f('visible', 'bool'),
    ]
    const b = presentFields('line', fields, opts([], { marker: 'o' }))
    expect(b.primary.map((x) => x.field.prop)).toEqual([
      'color', 'linewidth', 'linestyle', 'marker', 'markersize',
    ])
    expect(b.more.map((x) => x.field.prop)).toEqual(['alpha', 'visible'])
    expect(b.advanced.map((x) => x.field.prop)).toEqual(['zorder'])
  })

  it('line：标记为无（None / none / 空串）时标记大小与填充 / 描边色收起；改过的照样在（审计 T15）', () => {
    const fields = [
      f('marker', 'enum'), f('markersize'),
      f('markerfacecolor', 'color'), f('markeredgecolor', 'color'),
    ]
    for (const none of ['None', 'none', '']) {
      const b = presentFields('line', fields, opts([], { marker: none }))
      expect(b.primary.map((x) => x.field.prop), none).toEqual(['marker'])
    }
    const on = presentFields('line', fields, opts([], { marker: 's' }))
    expect(on.primary.map((x) => x.field.prop)).toEqual([
      'marker', 'markersize', 'markerfacecolor', 'markeredgecolor',
    ])
    const orphan = presentFields('line', fields, opts(['markersize'], { marker: 'None' }))
    expect(orphan.primary.map((x) => x.field.prop)).toEqual(['marker', 'markersize'])
  })

  it('没有连线：线宽收起；颜色带不动标记（line_only）才收起；改过的照样在；图例项同一条规则', () => {
    const fields = (only: boolean, k = '') => [
      { ...f(`${k}color`, 'color'), ...(only ? { line_only: true } : {}) },
      f(`${k}linewidth`), f(`${k}linestyle`, 'enum'), f(`${k}marker`, 'enum'),
    ]
    const shown = (role: string, only: boolean, style: string, k = '', touched: string[] = []) => {
      const list = fields(only, k)
      return presentFields(role, list, {
        ...opts(touched, { [`${k}linestyle`]: style, [`${k}marker`]: 's' }),
        field: (p) => list.find((x) => x.prop === p),
      }).primary.map((x) => x.field.prop.replace(k, ''))
    }
    for (const [role, k] of [['line', ''], ['legend_text', 'handle_']]) {
      for (const none of ['None', 'none', '', ' ']) {
        expect(shown(role, true, none, k), role).toEqual(['linestyle', 'marker'])
        expect(shown(role, false, none, k), role).toEqual(['color', 'linestyle', 'marker'])
      }
      expect(shown(role, true, '-', k)).toHaveLength(4)
      expect(shown(role, true, 'None', k, [`${k}color`])).toContain('color')
    }
  })

  it('manifest 没有的属性绝不发明：模板点名而字段缺席的不出现', () => {
    const b = presentFields('line', [f('color', 'color')], opts())
    expect(b.primary.map((x) => x.field.prop)).toEqual(['color'])
    expect(b.more).toHaveLength(0)
  })

  it('模板没点名的未知字段进「更多」，不丢失', () => {
    const fields = [f('color', 'color'), f('mystery_prop'), f('grouped_mystery', 'number', '样式')]
    const b = presentFields('line', fields, opts())
    const all = [...b.primary, ...b.more, ...b.advanced].map((x) => x.field.prop)
    expect(all).toContain('mystery_prop')
    expect(all).toContain('grouped_mystery')
    expect(b.more.map((x) => x.field.prop)).toEqual(
      expect.arrayContaining(['mystery_prop', 'grouped_mystery']),
    )
  })

  it('未建档角色：无 group 平铺进首屏、有 group 进更多、「高级/排列」组进高级', () => {
    const fields = [
      f('foo'), f('bar', 'color'),
      f('styled', 'number', '样式'),
      f('deep', 'number', '高级'),
    ]
    const b = presentFields('some_future_role', fields, opts())
    expect(b.primary.map((x) => x.field.prop)).toEqual(['foo', 'bar'])
    expect(b.more.map((x) => x.field.prop)).toEqual(['styled'])
    expect(b.advanced.map((x) => x.field.prop)).toEqual(['deep'])
  })

  it('字段一进一出：三个桶的并集 == 输入（无条件显示时）', () => {
    const fields = [
      f('a'), f('b', 'color'), f('c', 'enum'), f('d', 'bool', '样式'),
      f('e', 'number', '高级'),
    ]
    const b = presentFields('another_unknown', fields, opts())
    const all = [...b.primary, ...b.more, ...b.advanced]
    expect(all).toHaveLength(fields.length)
  })

  it('ticks：major_step 只在 step 模式显示；改过的即使模式不符也显示', () => {
    // 主刻度的三条住在摘要行「刻度放在哪」（2026-10-01）：条件显示仍是同一条判据
    const fields = [f('major_mode', 'enum'), f('major_step'), f('major_values', 'number_list')]
    const placement = (b: ReturnType<typeof presentFields>) =>
      b.folds.find((x) => x.spec.id === 'placement')?.fields.map((x) => x.field.prop)
    const auto = presentFields('ticks', fields, opts([], { major_mode: 'auto' }))
    expect(placement(auto)).toEqual(['major_mode'])
    expect(auto.primary).toEqual([])

    const step = presentFields('ticks', fields, opts([], { major_mode: 'step' }))
    expect(placement(step)).toEqual(['major_mode', 'major_step'])

    // override 存在时条件让路：不能因隐藏而不可发现
    const orphan = presentFields('ticks', fields, opts(['major_values'], { major_mode: 'auto' }))
    expect(placement(orphan)).toContain('major_values')
  })

  it('ticks：次刻度关着时长度 / 线宽 / 方式 / 间距 / 格式都收起；开了才出；改过的照样在（审计 T13）', () => {
    const fields = [
      f('minor_visible', 'bool'), f('minor_length'), f('minor_width'),
      f('minor_mode', 'enum'), f('minor_step'), f('minor_format', 'enum'),
    ]
    // 方式 / 间距 / 格式住在摘要行「小刻度」，长度 / 线宽在 more（刻度卡不在场时的兜底）
    const all = (b: ReturnType<typeof presentFields>) =>
      [...b.primary, ...b.more, ...b.folds.flatMap((x) => x.fields)].map((x) => x.field.prop)
    const off = presentFields('ticks', fields, opts([], { minor_visible: false, minor_mode: 'step' }))
    expect(all(off)).toEqual(['minor_visible'])
    const on = presentFields('ticks', fields, opts([], { minor_visible: true, minor_mode: 'step' }))
    expect(all(on)).toEqual(
      expect.arrayContaining(['minor_length', 'minor_width', 'minor_mode', 'minor_step', 'minor_format']),
    )
    expect(on.folds.find((x) => x.spec.id === 'minor')?.fields.map((x) => x.field.prop)).toEqual([
      'minor_mode', 'minor_step', 'minor_format',
    ])
    // 次刻度开着但方式不是 step：间距仍收起
    const auto = presentFields('ticks', fields, opts([], { minor_visible: true, minor_mode: 'auto' }))
    expect(all(auto)).not.toContain('minor_step')
    // 改过的必须能看到
    const kept = presentFields('ticks', fields, opts(['minor_length'], { minor_visible: false }))
    expect(all(kept)).toContain('minor_length')
  })

  it('fieldVisible 与 presentFields 是同一条判据（刻度卡不走桶也问它）', () => {
    const o = opts([], { minor_visible: false, major_mode: 'auto' })
    expect(fieldVisible('ticks', 'minor_length', o)).toBe(false)
    expect(fieldVisible('ticks', 'major_step', o)).toBe(false)
    expect(fieldVisible('ticks', 'length', o)).toBe(true)
    expect(fieldVisible('ticks', 'minor_length', opts(['minor_length'], { minor_visible: false }))).toBe(true)
    expect(fieldVisible('ticks', 'minor_length', opts([], { minor_visible: true }))).toBe(true)
    // 没建档的角色 / 没条件的字段：一律显示
    expect(fieldVisible('some_role', 'anything', o)).toBe(true)
  })

  it('axes：裸 position rect 与堆叠层级收进摘要行「背景和其他」（设计稿 A6；此前在高级）', () => {
    const fields = [f('position', 'rect'), f('xlim', 'pair'), f('grid_x', 'bool'), f('zorder'), f('facecolor', 'color')]
    const b = presentFields('axes', fields, opts())
    expect(b.advanced).toEqual([])
    expect(b.primary.map((x) => x.field.prop)).toEqual(['xlim'])
    // 网格开关与网格样式一起收进「网格线」（2026-10-01 用户拍板）
    expect(b.folds.find((x) => x.spec.id === 'grid')?.fields.map((x) => x.field.prop)).toEqual(['grid_x'])
    expect(b.folds.find((x) => x.spec.id === 'background')?.fields.map((x) => x.field.prop)).toEqual([
      'facecolor', 'position', 'zorder',
    ])
  })

  it('摘要行认领的字段只在摘要行出现一次（字段进多少出多少），没有字段的行不出现', () => {
    const fields = [f('grid_color', 'color'), f('grid_alpha'), f('spine_color', 'color')]
    const b = presentFields('axes', fields, opts())
    expect(b.folds.map((x) => x.spec.id)).toEqual(['grid'])
    const everything = [...b.primary, ...b.more, ...b.advanced, ...b.folds.flatMap((x) => x.fields)]
    expect(everything.map((x) => x.field.prop).sort()).toEqual(fields.map((x) => x.prop).sort())
    // 角色没有模板摘要行 / 一条都没发：folds 是空数组，不是缺席
    expect(presentFields('line', [f('color', 'color')], opts()).folds).toEqual([])
    expect(presentFields('axes', [f('xlim', 'pair')], opts()).folds).toEqual([])
  })
})

describe('controlKindOf：enum 不再无条件落成 Select', () => {
  it('线型 / marker / hatch / cmap / 字体 / 箭头样式各归各的视觉控件', () => {
    expect(controlKindOf('line', f('linestyle', 'enum'))).toBe('line-style')
    expect(controlKindOf('axes', f('grid_linestyle', 'enum'))).toBe('line-style')
    expect(controlKindOf('line', f('marker', 'enum'))).toBe('marker')
    expect(controlKindOf('patch', f('hatch', 'enum'))).toBe('hatch')
    expect(controlKindOf('image', f('cmap', 'enum'))).toBe('colormap')
    expect(controlKindOf('title', f('fontfamily', 'enum'))).toBe('font')
    expect(controlKindOf('arrow', f('arrowstyle', 'enum'))).toBe('arrow-style')
  })

  it('图例 loc 是角色专属：legend 走 3×3 网格，别的角色回落 Select', () => {
    expect(controlKindOf('legend', f('loc', 'enum'))).toBe('legend-position')
    expect(controlKindOf('some_role', f('loc', 'enum'))).toBe('select')
  })

  it('未知 enum 回落成带标签的 Select；基础类型按类型走', () => {
    expect(controlKindOf('line', f('exotic_enum', 'enum'))).toBe('select')
    expect(controlKindOf('line', f('linewidth', 'number'))).toBe('number')
    expect(controlKindOf('line', f('color', 'color'))).toBe('color')
    expect(controlKindOf('axes', f('grid_x', 'bool'))).toBe('toggle')
    expect(controlKindOf('legend', f('entry_order', 'order'))).toBe('order')
  })

  it('prop 名撞车但类型不是 enum 时不误判：数值型的 marker 仍是 number', () => {
    expect(controlKindOf('x', f('marker', 'number'))).toBe('number')
  })
})

describe('图内文字的背景 / 描边：开关 + 从属字段（审计 T14）', () => {
  const textFields = () => [
    f('text', 'text'),
    f('fontsize'),
    f('bbox_visible', 'bool', '背景'),
    f('bbox_facecolor', 'color', '背景'),
    f('bbox_alpha', 'number', '背景'),
    f('bbox_edgecolor', 'color', '背景'),
    f('bbox_linewidth', 'number', '背景'),
    f('bbox_pad', 'number', '背景'),
    f('bbox_rounded', 'bool', '背景'),
    f('stroke_enabled', 'bool', '描边'),
    f('stroke_color', 'color', '描边'),
    f('stroke_width', 'number', '描边'),
  ]
  const present = (role: string, values: Record<string, unknown>, overridden: string[] = []) =>
    presentFields(role, textFields(), opts(overridden, values))
  const primaryProps = (role: string, values: Record<string, unknown>, overridden: string[] = []) =>
    present(role, values, overridden).primary.map((x) => x.field.prop)
  const moreProps = (role: string, values: Record<string, unknown>, overridden: string[] = []) =>
    present(role, values, overridden).more.map((x) => x.field.prop)

  // 背景在首屏（紧跟字体行，2026-09-11），描边仍在「更多」
  it.each(['title', 'text', 'axis_label', 'legend_text'])(
    '%s：开关关着时从属字段收起，首屏只剩背景开关、「更多」只剩描边开关',
    (role) => {
      expect(primaryProps(role, { bbox_visible: false, stroke_enabled: false })).toEqual([
        'text',
        'fontsize',
        'bbox_visible',
      ])
      expect(moreProps(role, { bbox_visible: false, stroke_enabled: false })).toEqual([
        'stroke_enabled',
      ])
    },
  )

  it('背景开了铺背景的常用参数，细项（线宽 / 内边距 / 圆角）收进摘要行；描边仍收着；反之亦然', () => {
    expect(primaryProps('title', { bbox_visible: true, stroke_enabled: false })).toEqual([
      'text', 'fontsize', 'bbox_visible', 'bbox_facecolor', 'bbox_alpha', 'bbox_edgecolor',
    ])
    const folds = present('title', { bbox_visible: true, stroke_enabled: false }).folds
    expect(folds.map((x) => x.spec.id)).toEqual(['bboxDetail'])
    expect(folds[0].fields.map((x) => x.field.prop)).toEqual(['bbox_linewidth', 'bbox_pad', 'bbox_rounded'])
    expect(moreProps('title', { bbox_visible: true, stroke_enabled: false })).toEqual(['stroke_enabled'])
    expect(moreProps('title', { bbox_visible: false, stroke_enabled: true })).toEqual([
      'stroke_enabled', 'stroke_color', 'stroke_width',
    ])
  })

  it('背景关着时没有「背景细项」这一行；用户改过的从属字段照旧显示（进摘要行，不被丢掉）', () => {
    expect(present('title', { bbox_visible: false, stroke_enabled: false }).folds).toEqual([])
    const r = present('title', { bbox_visible: false, stroke_enabled: false }, ['bbox_pad'])
    expect(r.primary.map((x) => x.field.prop)).toEqual(['text', 'fontsize', 'bbox_visible'])
    expect(r.folds.map((x) => [x.spec.id, x.fields.map((y) => y.field.prop)])).toEqual([
      ['bboxDetail', ['bbox_pad']],
    ])
  })

  it('图例条目：「链接」(binding) 紧跟文字样式、排在背景之前；字段集合不变', () => {
    const fields = [
      ...textFields(),
      f('binding', 'enum', 'custom'),
      f('handle_color', 'color'),
      f('handle_linestyle'),
    ]
    const r = presentFields('legend_text', fields, opts([], { bbox_visible: true, binding: 'custom' }))
    expect(r.primary.map((x) => x.field.prop)).toEqual([
      'text', 'fontsize', 'binding', 'bbox_visible', 'bbox_facecolor', 'bbox_alpha', 'bbox_edgecolor',
      'handle_color', 'handle_linestyle',
    ])
    expect(r.folds[0].fields.map((x) => x.field.prop)).toEqual(['bbox_linewidth', 'bbox_pad', 'bbox_rounded'])
  })

  it.each(['title', 'text', 'axis_label', 'legend_text'])('%s 都有「背景细项」摘要行', (role) => {
    expect(ROLE_PROFILES[role].folds?.map((x) => x.id)).toEqual(['bboxDetail'])
  })

  it('开关的控件形态是 effect（关着画「＋添加」），别的 bool 仍是开关', () => {
    expect(controlKindOf('title', f('bbox_visible', 'bool'))).toBe('effect')
    expect(controlKindOf('legend_text', f('stroke_enabled', 'bool'))).toBe('effect')
    expect(controlKindOf('title', f('bbox_rounded', 'bool'))).toBe('toggle')
    expect(controlKindOf('title', f('visible', 'bool'))).toBe('toggle')
  })
})

describe('controlKindOf：透明度按百分比（审计 T16 / T20）', () => {
  it('alpha / framealpha / grid_alpha / bbox_alpha 的数值字段分派到 percent', () => {
    for (const prop of ['alpha', 'framealpha', 'grid_alpha', 'bbox_alpha']) {
      expect(controlKindOf('line', f(prop))).toBe('percent')
      expect(isPercentField(f(prop))).toBe(true)
    }
  })

  it('不按取值范围猜：别的 0–1 数值字段仍是普通数字，非数值的 alpha 也不是', () => {
    expect(controlKindOf('line', f('linewidth'))).toBe('number')
    expect(controlKindOf('legend', { ...f('handlelength'), min: 0, max: 1 })).toBe('number')
    expect(controlKindOf('line', f('alpha', 'text'))).toBe('text')
  })
})

describe('各角色面上留几项、收进摘要行几项（设计稿 A 章）', () => {
  /** 每个角色的字段表取模板点名的全部字段 + 兜底的一条，证明字段进多少出多少 */
  const all = (b: ReturnType<typeof presentFields>) =>
    [...b.primary, ...b.more, ...b.advanced, ...b.folds.flatMap((x) => x.fields)].map((x) => x.field.prop)

  it('标题 / 文字：面上是内容与字体，旋转 / 行距 / 描边等收进「更多」', () => {
    const fields = [
      f('text', 'text'), f('fontfamily', 'enum'), f('fontsize'), f('color', 'color'),
      f('va', 'enum'), f('rotation'), f('linespacing'), f('alpha'), f('visible', 'bool'),
    ]
    const b = presentFields('title', fields, opts())
    expect(b.primary.map((x) => x.field.prop)).toEqual(['text', 'fontfamily', 'fontsize', 'color'])
    expect(b.more.map((x) => x.field.prop)).toEqual(['va', 'rotation', 'linespacing', 'alpha', 'visible'])
    expect(b.folds).toEqual([])
    expect(all(b).sort()).toEqual(fields.map((x) => x.prop).sort())
  })

  it('图例：位置 / 列数 / 边框在面上；标题、标题字号、边框不透明度、显示收进「更多」', () => {
    const fields = [
      f('loc', 'enum'), f('ncol'), f('frameon', 'bool'),
      f('title', 'text'), f('title_fontsize'), f('framealpha'), f('visible', 'bool'),
    ]
    const b = presentFields('legend', fields, opts([], { frameon: true }))
    expect(b.primary.map((x) => x.field.prop)).toEqual(['loc', 'ncol', 'frameon'])
    expect(b.more.map((x) => x.field.prop)).toEqual(['title', 'title_fontsize', 'framealpha', 'visible'])
  })

  it('刻度：四条摘要行按「刻度放在哪 / 小刻度 / 数字格式 / 字体和颜色」排序，各认领自己的字段', () => {
    const fields = [
      f('fontsize'), f('rotation'), f('visible', 'bool'),
      f('major_mode', 'enum'), f('format', 'enum'), f('fontfamily', 'enum'), f('color', 'color'),
    ]
    const b = presentFields('ticks', fields, opts([], { major_mode: 'auto' }))
    expect(b.folds.map((x) => x.spec.id)).toEqual(['placement', 'numformat', 'fontcolor'])
    expect(b.folds.find((x) => x.spec.id === 'fontcolor')!.fields.map((x) => x.field.prop)).toEqual([
      'fontfamily', 'color',
    ])
    expect(b.primary.map((x) => x.field.prop)).toEqual(['fontsize'])
    expect(b.more.map((x) => x.field.prop).sort()).toEqual(['rotation', 'visible'])
    expect(all(b).sort()).toEqual(fields.map((x) => x.prop).sort())
  })

  it('摘要行的名字 key 都是 `inspector:element.*` 下真有的文案（i18n 键一致性另有门禁）', async () => {
    const { ROLE_PROFILES } = await import('./roleProfiles')
    const zh = (await import('@/i18n/locales/zh-CN/inspector.json')).default as unknown as { element: Record<string, string> }
    for (const [role, profile] of Object.entries(ROLE_PROFILES)) {
      for (const fold of profile.folds ?? []) {
        expect(zh.element[fold.labelKey], `${role}.${fold.id}`).toBeTruthy()
      }
    }
  })
})
