import { LEGEND_ENTRY_STYLE_PROPS } from '@/lib/legendModel'
import { TEXT_EFFECTS } from '@/lib/textEffects'
import { hasStroke } from '../GlyphMark'
import type { RoleProfile } from './types'

/**
 * 背景 / 描边的从属字段只在对应开关开着时渲染（关着的时候它们写了也不生效）。
 * 从 `lib/textEffects` 那张表算出来，不手抄——手抄的那份会在引擎多发一条
 * `bbox_*` 时忘记更新，症状是开关关着却多出一行孤零零的参数。
 */
const TEXT_EFFECT_VISIBILITY: NonNullable<RoleProfile['visibleWhen']> = Object.fromEntries(
  Object.entries(TEXT_EFFECTS).flatMap(([sw, deps]) =>
    deps.map((dep) => [dep, (read: (prop: string) => unknown) => read(sw) === true] as const),
  ),
)

/**
 * 曲线选了标记（`marker` 不是 None）才有意义的从属字段共用这一条。
 * matplotlib 的「无标记」有三种写法（'None' / 'none' / ''），三种都算没有
 */
const HAS_MARKER = (read: (prop: string) => unknown): boolean => {
  const m = String(read('marker') ?? 'None')
  return m !== 'None' && m !== 'none' && m !== ''
}

/** 画了连线：没有连线时线宽没有东西可加粗 */
const HAS_LINE = (read: (prop: string) => unknown, prop = 'linestyle'): boolean => {
  const style = read(prop)
  return style === undefined || hasStroke(style)
}

/** 填充开着（`fill`）才有意义的从属字段共用这一条 */
const FILLED = (read: (prop: string) => unknown): boolean => read('fill') !== false

/**
 * 有花纹（`hatch` 非空）才有意义的从属字段共用这一条：花纹线宽在没有花纹时
 * 没有东西可染、可加粗。`hatch` 是脚本里的开集字符串（`''` / `'/o'`…），只认空与否
 */
const HAS_HATCH = (read: (prop: string) => unknown): boolean => {
  const h = read('hatch')
  return h !== undefined && h !== null && String(h) !== '' && String(h).toLowerCase() !== 'none'
}

/** 固定细分的轴可以只有长度。只有显式关闭次刻度时才收起从属字段。 */
const MINOR_ON = (read: (prop: string) => unknown): boolean => read('minor_visible') !== false

/** title / text / axis_label / legend_text 共用的模板 */
const TEXT_PROFILE: RoleProfile = {
  // 字体/字号/字形/颜色/对齐通常被 TextStyleBar 承接（进 presentFields 之前
  // 就被滤掉）；点名在这里是给**没凑齐工具条判据**的文字元素兜底——
  // 它们的字号/颜色也必须在首屏，不能因为少一个 weight 字段就掉进「更多」
  // 背景（bbox_*）在首屏、紧跟字体行（2026-09-11 用户反馈）；开关关着时从属字段
  // 仍由 visibleWhen 收起，首屏只多一行「＋添加背景」
  primary: [
    'text', 'fontfamily', 'fontsize', 'weight', 'style', 'color', 'ha',
    'bbox_visible', 'bbox_facecolor', 'bbox_alpha', 'bbox_edgecolor',
  ],
  // 背景的细项（边框线宽 / 内边距 / 圆角）是低频调参：收成一行摘要，背景开关与
  // 颜色 / 不透明度 / 边框颜色仍在首屏（上面那条 2026-09-11 的反馈只要求这几项）。
  // 认领先于分桶、可见性仍由 `visibleWhen`（背景开关）先判：背景关着不出现；
  // 用户改过的字段永远可见，但此刻在收起的行里——行的右值报「n 项已修改」
  folds: [
    { id: 'bboxDetail', labelKey: 'foldBboxDetail', props: ['bbox_linewidth', 'bbox_pad', 'bbox_rounded', 'bbox_centering'] },
  ],
  more: [
    'va', 'rotation', 'linespacing', 'alpha',
    'stroke_enabled', 'stroke_color', 'stroke_width',
    'labelpad', 'visible',
  ],
  visibleWhen: TEXT_EFFECT_VISIBILITY,
}

/**
 * 角色 → 首屏模板。
 *
 * 这里只写**顺序与归属**：模板点名的属性 manifest 里没有就自动跳过
 * （能力仍由引擎说了算），模板没点名的属性按 registry 的兜底规则进
 * more/advanced——未知字段绝不丢失。
 *
 * 挑选标准（docs/ux/INSPECTOR_REDESIGN.md §2.3）：科研用户拿到该元素后
 * 最可能要改的 4–8 个属性进 primary；中频进 more；层级 / 裸坐标这类
 * 低频诊断进 advanced。文字类角色（title / text / axis_label / legend_text）
 * 的高频属性由共享文字控件（TextControls）承接，不在这张表里。
 */
export const ROLE_PROFILES: Record<string, RoleProfile> = {
  // 文字类：内容 + 字体/字号/字形/颜色/对齐（TextControls 行）+ 背景是首屏；
  // 垂直对齐 / 旋转 / 行距 / 透明度 / 描边进「更多」
  title: TEXT_PROFILE,
  text: TEXT_PROFILE,
  axis_label: TEXT_PROFILE,
  // 图例项 = 一段文字 + 一个条目（ADR 0034）：文字那半与别的文字一样，
  // 条目那半（与图中对象的绑定、示意线样式）也在首屏——用户选中一条图例项
  // 最可能要改的正是它的线型 / 线宽 / 标记。图例标题没有条目字段，模板里
  // 点名的属性 manifest 没给就自动跳过。
  legend_text: {
    // 链接开关紧跟文字样式、排在背景之前：它决定下面示意线样式出不出现，
    // 不该被六条背景参数压到最下面
    primary: [
      ...TEXT_PROFILE.primary.slice(0, TEXT_PROFILE.primary.indexOf('bbox_visible')),
      'binding',
      ...TEXT_PROFILE.primary.slice(TEXT_PROFILE.primary.indexOf('bbox_visible')),
      'handle_color',
      'handle_linestyle',
      'handle_linewidth',
      'handle_marker',
      'handle_markersize',
    ],
    more: [...(TEXT_PROFILE.more ?? [])],
    folds: TEXT_PROFILE.folds,
    visibleWhen: {
      ...TEXT_EFFECT_VISIBILITY,
      // 示意线的样式只在**断开链接后**出现（审计 T18）：链接中它由图中对象
      // 派生，摆一个此刻写了就会改变关系的控件，比收起来更不诚实。判据读的
      // 是 `binding` 字段（override 优先），与链接开关显示的状态同一个值；
      // 没有源的项引擎不发 `binding`，读出 undefined ≠ follow_source，样式
      // 照常在——那种项本来就没什么可跟随的。
      ...Object.fromEntries(
        LEGEND_ENTRY_STYLE_PROPS.map((prop) => [
          prop,
          (read: (p: string) => unknown) => read('binding') !== 'follow_source',
        ]),
      ),
      // 没有连线时与曲线同一条规则
      handle_linewidth: (read) =>
        read('binding') !== 'follow_source' && HAS_LINE(read, 'handle_linestyle'),
      handle_color: (read, field) =>
        read('binding') !== 'follow_source' &&
        (HAS_LINE(read, 'handle_linestyle') || !field('handle_color')?.line_only),
      // 标记大小还要有标记
      handle_markersize: (read) =>
        read('binding') !== 'follow_source' && read('handle_marker') !== 'None',
    },
  },
  // 曲线：颜色 / 线型 / 线宽紧凑在前；标记的尺寸与填充 / 描边色只在选了标记
  // 之后才铺开（审计 T15）——「无标记」时摆一个标记大小是此刻写了不生效的控件
  line: {
    primary: [
      'label', 'color', 'linewidth', 'linestyle',
      'marker', 'markersize', 'markerfacecolor', 'markeredgecolor',
    ],
    more: ['alpha', 'visible'],
    visibleWhen: {
      // 只画标记的曲线：线宽不起作用；颜色要有标记跟着它走才起作用（标记的填充 / 描边在下面一组）
      linewidth: (read) => HAS_LINE(read),
      color: (read, field) => HAS_LINE(read) || !field('color')?.line_only,
      markersize: HAS_MARKER,
      markerfacecolor: HAS_MARKER,
      markeredgecolor: HAS_MARKER,
    },
    // 系列名 → 线条 → 数据点（2026-09-13 审计 B48）：五六个控件平铺时颜色 / 线宽 /
    // 线型与标记那一组读不出边界，像一张配置表。第二组叫「数据点」而不是「标记」：
    // 它的第一个字段就叫「标记」，组名再写一遍等于同一个词连出两行
    primaryGroups: [
      { labelKey: 'groupLine', props: ['color', 'linewidth', 'linestyle'] },
      { labelKey: 'groupMarker', props: ['marker', 'markersize', 'markerfacecolor', 'markeredgecolor'] },
    ],
  },
  linecoll: {
    primary: ['color', 'linewidth', 'linestyle'],
    more: ['alpha', 'visible'],
  },
  scatter: {
    primary: ['facecolor', 'cmap', 'vmin', 'vmax', 'marker', 'size', 'edgecolor', 'linewidth', 'alpha'],
    more: ['label', 'hatch', 'linestyle', 'visible'],
  },
  // 填充区域 / 形状：**填充一组、描边一组**，与画布图形同一套词汇和排版
  // （审计 T21）。以前纹理夹在描边色与透明度之间——它是填充的一部分，
  // 该挨着填充色。线型从「更多」提上来，与画布图形的描边组一致。
  fill: {
    // 渐变色带出 `gradient`（两端颜色）而不出 facecolor，占的是同一个位置
    primary: ['facecolor', 'gradient', 'hatch', 'edgecolor', 'linewidth', 'linestyle', 'alpha'],
    more: ['label', 'visible'],
  },
  // 纹理三项（图案 · 颜色 · 线宽）挨在一起；颜色与线宽只在有花纹时出现。
  // 线宽（matplotlib 3.10+）、颜色（3.11+）是引擎按真实 setter 发的字段：旧版本没有这一行，
  // 版面里点名而没有字段的 prop 本来就不画（#874）
  bar_series: {
    primary: [
      'label', 'facecolor', 'edgecolor', 'linewidth', 'hatch', 'hatchcolor', 'hatch_linewidth', 'alpha',
    ],
    more: ['bar_shape', 'bar_width', 'bar_thickness', 'visible'],
    visibleWhen: { hatchcolor: HAS_HATCH, hatch_linewidth: HAS_HATCH },
  },
  bar: {
    primary: ['facecolor', 'edgecolor', 'linewidth', 'hatch', 'hatchcolor', 'hatch_linewidth', 'alpha'],
    more: ['visible'],
    visibleWhen: { hatchcolor: HAS_HATCH, hatch_linewidth: HAS_HATCH },
  },
  patch: {
    primary: [
      'size_frac',
      'facecolor', 'fill', 'hatch', 'hatchcolor', 'hatch_linewidth',
      'edgecolor', 'linewidth', 'linestyle', 'alpha',
    ],
    more: ['visible'],
    visibleWhen: {
      // 「填充」关着时只有填充色画了不显形（见 engine/manifest.py `_patch_fields`
      // 的实测：fill 关着时 facecolor 一个像素都不出）。纹理不受 `fill` 管：
      // matplotlib 3.11 实测 `Rectangle(fill=False, hatch='//')` 照样画出纹理
      // （无边框 5638 个非背景像素，对照无纹理 0）。所以 hatch 不按 FILLED 门控，
      // 否则用户没法给未填充的形状加纹理；线宽只看有没有花纹。
      facecolor: FILLED,
      hatchcolor: HAS_HATCH,
      hatch_linewidth: HAS_HATCH,
    },
  },
  errorbar: {
    primary: ['color', 'ecolor', 'linewidth', 'capsize', 'cap_thickness', 'alpha'],
    more: ['visible'],
  },
  arrow: {
    primary: ['arrowstyle', 'color', 'linewidth', 'linestyle'],
    more: ['mutation_scale', 'alpha', 'visible'],
  },
  // 图例（ADR 0034）：首屏是位置、列数、边框（审计 T17「主区保留位置、字体、
  // 列数和条目」）。字号由图例卡的 Typography 接管、条目顺序由图例卡的条目
  // 列表接管（`LEGEND_CARD_PROPS`）、五条间距由排版详情卡接管
  // （`LEGEND_SPACING_PROPS`）——三者都在 presentFields 之前就被让出来了，
  // 所以这张表里不再点名它们；`visibleWhen` 仍然管着它们（卡与通用列表共用
  // `registry.fieldVisible` 这一条判据）。
  legend: {
    primary: [
      // `loc_anchor` 紧跟着 `loc`：位置控件的外侧带承接掉它（在 presentFields
      // 之前就让出来了），这里点名只是让「控件不在场时字段仍在它该在的位置」
      'loc', 'loc_anchor', 'ncol',
      'frameon', 'frame_linewidth', 'frame_rounded', 'edgecolor', 'facecolor',
    ],
    more: [
      'title', 'title_fontsize', 'fontsize', 'framealpha',
      'entry_order', 'visible',
    ],
    visibleWhen: {
      // 列距只在多列时有地方可摆；边框的五条只在边框开着时有意义——
      // `framealpha` 在「更多」里，漏了它就是「此刻写了不生效的控件」（2026-09-12 critique）
      columnspacing: (read) => Number(read('ncol')) > 1,
      frame_linewidth: (read) => read('frameon') !== false,
      frame_rounded: (read) => read('frameon') !== false,
      edgecolor: (read) => read('frameon') !== false,
      facecolor: (read) => read('frameon') !== false,
      framealpha: (read) => read('frameon') !== false,
    },
  },
  axes: {
    // 低频项收成摘要行（2026-10-01，设计稿 A6）：网格的两个开关与颜色 / 线型 / 线宽 /
    // 不透明度（用户拍板：开关也收进来，四边示意图只管边框和刻度）；背景色与显示、
    // 占比（`position`）与堆叠层级
    folds: [
      { id: 'grid', labelKey: 'foldGrid', props: ['grid_visible', 'grid_x', 'grid_y', 'grid_color', 'grid_linestyle', 'grid_linewidth', 'grid_alpha'] },
      { id: 'background', labelKey: 'foldBackground', props: ['facecolor', 'visible', 'position', 'zorder'] },
    ],
    // 子图页按任务分三段（审计 T12），各由一张卡承接、从通用列表里让出来：
    //   范围 / 坐标变换  —— ElementInspector 的 AxesRangeCard
    //                      （xlim / ylim / xscale / yscale / invert_* / aspect）
    //   刻度与网格      —— TickAndSpineDiagram（ticks_* / spine_<side>；网格开关在「网格线」摘要行）
    //   边框            —— SpineFrameCard（spine_color / spine_linewidth / 逐边）
    // 这里点名的顺序只对**没被卡承接**的场合生效（卡不渲染时字段仍不丢）。
    // 尺寸（mm）由 AxesSizeMm 组件承接；裸 position rect 是 figure 分数
    // 坐标的诊断视图，进 advanced（manifest-first 泄漏，见审计 P6）。
    primary: ['elev', 'azim', 'roll', 'angular_axis_position', 'xlim', 'ylim', 'xscale', 'yscale', 'invert_x', 'invert_y', 'aspect'],
    more: [
      'grid_color', 'grid_linestyle', 'grid_linewidth', 'grid_alpha',
      'spine_color', 'spine_linewidth', 'facecolor', 'visible',
    ],
  },
  // 三维子图（审计 T24）：角度三条 + 投影方式在首屏，旁边一个静态方向示意
  // （`ViewAngleDiagram`，不是第二个控件）。背景面板 / 网格 / 轴箭头各自是
  // 一个开关，**关着时从属设置一并收起**——审计点名的正是「关掉箭头仍显示
  // 颜色、线宽、大小」。这里不点名其余字段：它们按引擎分组落进「更多」，
  // 组标题（坐标轴 / 轴箭头）就是从那儿来的。
  axes3d: {
    primary: ['elev', 'azim', 'roll', 'proj_type'],
    more: ['visible'],
    visibleWhen: {
      pane_color: (read) => read('pane_visible') !== false,
      arrow_color: (read) => read('axis_arrows') === true,
      arrow_width: (read) => read('axis_arrows') === true,
      arrow_head: (read) => read('axis_arrows') === true,
    },
  },
  // 刻度组页把这些再分成「刻度 / 文字」两段（ElementInspector 的 TickPage）：
  // 这张表只管每个字段可不可见（模式从属）与段内顺序，不管落在哪一段
  // 「文字」段的顺序与文本角色同一套：字体 → 字号 → 颜色（2026-09-14 审计 A2：此前 fontfamily
  // 没进这张表，靠注册表兜底排到最末，同一组属性在刻度页与标题页顺序相反）
  ticks: {
    // 摘要行（2026-10-01，设计稿 A5）：刻度放在哪 / 小刻度 / 数字格式 / 字体和颜色。
    // 方向、长度、宽度由刻度任务卡承接；显示、字号、旋转留在面上。小刻度的开关与
    // 长宽在卡里（`TickMinorBlock`），这里认领的是它从属的方式 / 间距 / 格式
    folds: [
      { id: 'placement', labelKey: 'foldTickPlacement', props: ['major_mode', 'major_step', 'major_values'] },
      { id: 'minor', labelKey: 'foldTickMinor', props: ['minor_mode', 'minor_step', 'minor_format'] },
      { id: 'numformat', labelKey: 'foldTickFormat', props: ['format'] },
      { id: 'fontcolor', labelKey: 'foldTickFont', props: ['fontfamily', 'color'] },
    ],
    primary: ['fontsize'],
    more: [
      'direction', 'length', 'width', 'mark_color', 'minor_visible', 'minor_length', 'minor_width', 'minor_mark_color',
      'rotation', 'visible',
    ],
    visibleWhen: {
      // 间距只在 step 模式下生效、固定值只在 fixed 模式下生效：
      // 摆一个此刻写了不生效的控件比藏起来更不诚实；已被用户改过的
      // 照样显示（registry 兜底），不会因折叠而不可发现。
      major_step: (read) => read('major_mode') === 'step',
      major_values: (read) => read('major_mode') === 'fixed',
      // 次刻度关着时它的长度 / 线宽 / 方式 / 间距 / 格式一并收起（审计 T13）。
      // 刻度卡（不走桶）与通用列表共用这一份判据（`registry.fieldVisible`），
      // 不各写一套——与文字的背景 / 描边从属字段同一种机制
      minor_length: MINOR_ON,
      minor_width: MINOR_ON,
      minor_mark_color: MINOR_ON,
      minor_mode: MINOR_ON,
      minor_format: MINOR_ON,
      minor_step: (read) => MINOR_ON(read) && read('minor_mode') === 'step',
    },
  },
  // 色条（审计 T23）：名称进主区——它是图上写着的那行字（「Intensity (a.u.)」），
  // 不该藏在「更多」里。方向与两端延伸用小色条预览（见 `controlKindOf`），
  // 不是两个文字下拉。与热图共用的那份色阶由 `ColorScaleLink` 说出口，
  // 字段本身两边照旧各有一份（同一份状态的两个 gid，改哪边另一边都跟着变）。
  colorbar: {
    primary: ['label', 'cmap', 'vmin', 'vmax', 'orientation', 'extend', 'tick_fontsize'],
    more: ['tick_color', 'outline_visible', 'outline_color', 'outline_width', 'visible'],
    pairRows: [['vmin', 'vmax']],
  },
  image: {
    primary: ['cmap', 'vmin', 'vmax', 'alpha'],
    more: ['interpolation', 'gradient_color', 'visible'],
    advanced: ['origin'],
    pairRows: [['vmin', 'vmax']],
  },
  // 整张图只有三件事：图幅、背景色、透明背景——全部在首屏（审计 T11）。
  // 透明背景开着时背景色画了也不显形，按开关收起；用户改过的照样显示
  figure: {
    primary: ['size_mm', 'facecolor', 'transparent'],
    visibleWhen: {
      facecolor: (read) => read('transparent') !== true,
    },
  },
}
