import { optionLabel as baseOptionLabel, propLabel as basePropLabel } from '@/store/actions'
import { displayLabel } from './mathtext'
import type { Manifest, ManifestGroup } from '@/lib/api'
import { currentLocale, t } from '@/i18n'

/**
 * 图内元素属性的显示注册表。
 *
 * 引擎 manifest 只给 prop 名和 group 名，**显示名与顺序全在前端**。这里是
 * 唯一的真源：新增角色时只补这张表，动态表单不需要改。
 *
 * ## 为什么表里还留着中文
 *
 * `ENGINE_GROUP` 与 `ENGINE_LABEL_PATTERNS` 的键是**引擎协议里的字面量**，
 * 不是界面文案：manifest 里的 `group` 与 `label` 今天就是这些中文串，它们是
 * worker 发过来的数据。前端在这里把它们映射成 i18n key，**认不出来的原样
 * 透出**——脚本自定义的分组、引擎新加的元素类型都不会因此变成空白。
 *
 * 更干净的做法是让引擎发稳定 id（`group: "typography"`）而不是散文，但那是
 * worker 协议的改动，会动到写回校验里的 manifest 比对与整条渲染链路，本次
 * 多语言改造刻意不碰。见 docs/i18n.md 的「边界」一节。
 */

/**
 * 同名属性在不同角色下说的不是一回事：figure/axes 的 facecolor 是背景，
 * 柱/散点/填充的 facecolor 是图元自己的填充色，叫「背景色」会误导。
 *
 * `linewidth` 同理，而且更容易读错：在曲线与误差棒上它是**那条线本身**的
 * 宽度，在这五个角色上它是**描边**的宽度——散点面板里一个光写着「线宽」的
 * 数字紧挨着「点大小」，用户猜不出它改的是描边（审计 T16）。
 *
 * 全产品的宽度只有一个名词：**线宽**。限定词说的是「哪条线」——描边线宽、
 * 端帽线宽。审计 T20 点名的「线宽与粗细命名不统一」在这条规则下消失：
 * 界面上再没有第二个词表示同一个量。
 */
const ROLE_SCOPED_PROPS: Record<string, string[]> = {
  bar: ['facecolor', 'linewidth'],
  bar_series: ['facecolor', 'linewidth'],
  scatter: ['facecolor', 'linewidth'],
  fill: ['facecolor', 'linewidth'],
  // 脚本 add_patch 出的独立形状：facecolor 是它自己的填充
  patch: ['facecolor', 'linewidth'],
}

/**
 * 属性显示名。查找顺序：角色专属 → 通用 → store 里的基础表 → **属性名原文**。
 *
 * 最后那条回退是硬要求：matplotlib 的属性是开放集合，脚本能暴露前端从没见过
 * 的 prop。查不到时显示 `linewidth` 比显示空白或 `inspector.prop.linewidth`
 * 有用得多。
 */
export const propLabel = (prop: string, role?: string): string => {
  if (role && ROLE_SCOPED_PROPS[role]?.includes(prop)) {
    const scoped = t(`propByRole.${role}.${prop}`, { ns: 'inspector', defaultValue: '' })
    if (scoped) return scoped
  }
  const generic = t(`prop.${prop}`, { ns: 'inspector', defaultValue: '' })
  return generic || basePropLabel(prop)
}

/** 角色显示名，用在「已选 N 个文字」这类多选标题上；未知角色回落到通用说法。 */
export const roleName = (role: string): string =>
  t(`role.${role}`, { ns: 'inspector', defaultValue: '' }) || t('role.unknown', { ns: 'inspector' })

/**
 * enum 选项的显示名。色图名（viridis…）与格式串（%.1f）保持原文——它们是
 * matplotlib 的标识符，翻译反而让人对不上文档；脚本自定义的枚举值同理。
 *
 * **查表只有 `store/actions.optionLabel` 一处。** 这里一度自己也查一遍
 * `enum.<prop>.<value>`——同一个键、同一个命名空间、同一个实例，只是
 * defaultValue 不同，于是「查不到就回退」的那一跳永远走不到，两段代码
 * 表达的是同一条保证。冗余的保证杀不死：给其中任何一段做变异，另一段都
 * 会把结果补回来，用例照样绿（本轮实测两条变异双双存活）。属性名那条
 * （`propLabel`）不一样，它**真有**角色专属的第一跳，所以留着。
 */
export const optionLabel = (prop: string, value: string): string => baseOptionLabel(prop, value)

/**
 * 这个下拉（`options`）里**不止一项**会显示成它的名字。两种撞法都要数：两个族的中文名相同
 * （`BiauKaiHK` 与 `BiauKaiHK Regular` 都叫「標楷體-港澳」），以及有中文名的族撞上
 * 一个**本身就叫这个名字**、表里没有显示名的族（只有中文名的「宋体」与 `Songti SC`
 * →「宋体」）——只数表里的值会漏掉后一种，两项显示得一模一样。
 *
 * 按 (选项数组, 表对象, 语言) 缓存：下拉每一项都要问一次，同一次渲染里的调用共用一份
 */
const SHARED_NAMES = new WeakMap<object, WeakMap<object, { lang: string; names: Set<string> }>>()

function sharedNames(
  labels: Readonly<Record<string, string>>,
  options: readonly string[],
): Set<string> {
  const lang = currentLocale()
  let byLabels = SHARED_NAMES.get(options)
  if (!byLabels) SHARED_NAMES.set(options, (byLabels = new WeakMap()))
  const hit = byLabels.get(labels)
  if (hit && hit.lang === lang) return hit.names
  const seen = new Set<string>()
  const names = new Set<string>()
  const shown = (name: string) => {
    if (seen.has(name)) names.add(name)
    seen.add(name)
  }
  // 只数**这个下拉里**的项：显示名表是整份 manifest 的，StylePanel 那一行的选项只是它的子集，
  // 选项之外的同名族不该给唯一看得见的那一项补上族名
  for (const o of new Set(options)) {
    const zh = labels[o]
    shown(zh && zh !== o ? zh : optionLabel('fontfamily', o))
  }
  byLabels.set(labels, { lang, names })
  return names
}

/**
 * 字体下拉一项的显示名：简体中文界面显示中文名（`Songti SC` → 宋体-简），其余语言（含繁体）显示
 * 族名——一种语言只显示一个名字。没有中文名的、通用族（serif 等）照旧走 `optionLabel`。
 *
 * 唯一的例外是**重名**（见 `sharedNames`）：下拉里另有一项也显示成这个中文名时，只显示
 * 中文名就是两个一模一样的项，这时补上族名「標楷體-港澳（BiauKaiHK Regular）」分得开。
 *
 * `labels` 是字段上的 `option_labels`（`withMachineFamilies` 从 manifest 挂上来的），
 * `options` 是**这个下拉的全部选项**（撞名要连没有显示名的族一起数，所以必传）。
 * 只管显示，写入值永远是 `value`。
 */
export function fontFamilyOptionLabel(
  value: string,
  labels: Readonly<Record<string, string>> | undefined,
  options: readonly string[],
): string {
  const zh = labels?.[value]
  // 只有简体中文界面显示中文名：表里多是简体名（「宋体-简」），繁体界面里冒出简体字比族名更别扭，与其余语言一样显示族名
  if (!labels || !zh || zh === value || currentLocale() !== 'zh-CN') {
    return optionLabel('fontfamily', value)
  }
  return sharedNames(labels, options).has(zh) ? `${zh}（${value}）` : zh
}

/* ---------------------- 引擎发过来的分组名 → 显示名 ------------------------ */

/** manifest 的 `group` 字面量 → i18n key。键是协议数据，不是界面文案。 */
const ENGINE_GROUP: Record<string, string> = {
  位置与尺寸: 'geometry',
  视角: 'view',
  数据范围: 'dataRange',
  坐标轴: 'axis',
  轴箭头: 'axisArrows',
  刻度: 'ticks',
  刻度线: 'tickMarks',
  刻度定位: 'tickLocator',
  网格与边框: 'gridFrame',
  '边框（逐条）': 'gridFramePerSide',
  线条与标记: 'lineMarker',
  // 散点 / 填充族的线型与花纹（`_collection_fields`）
  线条与填充: 'lineFill',
  // stem 图的标记那一组（`_stem_fields`）
  标记: 'marker',
  渐变填充: 'gradientFill',
  颜色映射: 'colormap',
  文字: 'text',
  排版: 'typography',
  背景: 'background',
  描边: 'stroke',
  图例: 'legend',
  图例项: 'legendEntry',
  样式: 'style',
  布局: 'layout',
  排列: 'arrange',
  高级: 'advanced',
}

/** 分组显示名；引擎发来没登记过的分组原样透出。 */
export const groupLabel = (name: string): string => {
  const key = ENGINE_GROUP[name]
  return key ? t(`group.${key}`, { ns: 'inspector' }) : name
}

/**
 * 分组的稳定顺序。manifest 里 group 出现的次序取决于引擎实现，按这张表排
 * 才能保证同类角色之间的版面一致。**按引擎名排，不按显示名**——否则换成
 * 英文界面后版面顺序会跟着字母序漂走。未登记的分组排在最后。
 */
const GROUP_ORDER = [
  '位置与尺寸',
  '视角',
  '数据范围',
  '坐标轴',
  '轴箭头',
  '刻度',
  '刻度线',
  '刻度定位',
  '网格与边框',
  '边框（逐条）',
  '线条与标记',
  '线条与填充',
  '标记',
  '渐变填充',
  '颜色映射',
  '文字',
  '排版',
  '背景',
  '描边',
  '图例',
  '图例项',
  '样式',
  '布局',
  '排列',
  '高级',
]

export const groupRank = (name: string) => {
  const i = GROUP_ORDER.indexOf(name)
  return i < 0 ? GROUP_ORDER.length : i
}

/* ---------------------- 引擎发过来的元素名 → 显示名 ------------------------ */

/**
 * manifest 的 `label` 是**带用户内容的散文**（`曲线 “电流密度”`、`子图 2`）。
 * 这里按引擎当前的构词法把它拆成「类型 + 序号/内容」再用当前语言重组。
 *
 * 三条纪律：
 *   ① 引号里的内容是**用户自己的文字**（曲线名、标题、刻度文本），原样带过去，
 *      一个字都不翻；
 *   ② 匹配不上的原样返回——引擎改了措辞只会退回中文，不会变成空白；
 *   ③ 顺序敏感：`散点 “x”` 必须排在 `散点系列 N` 之前那类前缀冲突要先长后短。
 */
const ENGINE_LABEL_PATTERNS: { re: RegExp; key: string }[] = [
  { re: /^整张图$/, key: 'figure' },
  { re: /^色条轴$/, key: 'colorbarAxes' },
  { re: /^色条$/, key: 'colorbar' },
  { re: /^图例$/, key: 'legend' },
  { re: /^标注箭头$/, key: 'annotationArrow' },
  { re: /^图例标题 “(.*)”$/s, key: 'legendTitleNamed' },
  { re: /^图例项 “(.*)”$/s, key: 'legendEntryNamed' },
  { re: /^柱形系列 “(.*)”$/s, key: 'barSeriesNamed' },
  { re: /^柱形系列 (\d+)$/, key: 'barSeries' },
  { re: /^散点 “(.*)”$/s, key: 'scatterNamed' },
  { re: /^散点系列 (\d+)$/, key: 'scatterSeries' },
  { re: /^曲线 “(.*)”$/s, key: 'lineNamed' },
  { re: /^曲线 (\d+)$/, key: 'line' },
  { re: /^标题 “(.*)”$/s, key: 'titleNamed' },
  { re: /^文字 “(.*)”$/s, key: 'textNamed' },
  { re: /^刻度 “(.*)”$/s, key: 'tickNamed' },
  { re: /^子图 (\d+)$/, key: 'axes' },
  // twinx/twiny 的双生轴：「子图 2（右轴）」，同侧第二条带序号「（右轴 2）」。
  // 引擎侧的构词出处是 engine/manifest.py 的 _TWIN_SIDE_NAMES。
  { re: /^子图 (\d+)（(左轴|右轴|上轴|下轴)( \d+)?）$/, key: 'axesTwin' },
  { re: /^柱 (\d+)$/, key: 'bar' },
  { re: /^误差棒 (\d+)$/, key: 'errorbar' },
  { re: /^误差带 (\d+)$/, key: 'errorBand' },
  { re: /^图像 (\d+)$/, key: 'image' },
  { re: /^填充区域 (\d+)$/, key: 'fillArea' },
  { re: /^形状 (\d+)$/, key: 'shape' },
  { re: /^箭头 (\d+)$/, key: 'arrow' },
  // Origin 图页补画的绘图框（引擎 `svgchart.FrameEdges`），引擎按类名起名
  { re: /^FrameEdges (\d+)$/, key: 'frameEdges' },
  { re: /^([XYZ]) 轴 “(.*)”$/s, key: 'axisLabelNamed' },
  { re: /^([XYZ]|Z2) 刻度文字$/, key: 'tickLabels' },
  { re: /^(左轴|右轴|上轴|下轴)刻度文字$/, key: 'axisSideTickLabels' },
  { re: /^色条刻度 “(.*)”$/s, key: 'colourbarTickLabels' },
]

/** 轴侧字面量（引擎协议中文）→ twinSide 翻译键。 */
const AXIS_SIDE_KEYS: Record<string, string> = {
  左轴: 'left',
  右轴: 'right',
  上轴: 'top',
  下轴: 'bottom',
}

/**
 * 引擎元素名 → 当前语言。中文界面下是恒等映射（key 的中文译文与引擎原串
 * 一致），英文界面下重组成英文。
 */
export function engineLabel(label: string): string {
  // mathtext 在这里一并换成可读文本（2026-09-14 审计 A3）：树 / 问题面板 / 导出清单 /
  // 上下文栏 / 图例项都从这一个出口取名字，不再各自露出 `$\mathrm{…}$`
  return displayLabel(engineLabelRaw(label))
}

/** 引擎给的单位：物理单位各语言通用，只有「数据单位」是一个词，按当前语言说 */
export const engineUnit = (unit: string | undefined): string | undefined =>
  unit === '数据单位' ? t('engineLabel.dataUnit', { ns: 'inspector' }) : unit

/** 图内副本的登记名（ADR 0207，引擎 `COPY_LABEL_SUFFIX`）：`<源的名字> 的副本` */
const COPY_LABEL = /^([\s\S]+) 的副本$/

/**
 * 从数据出图的模板给每个数据对象起的 label 是 `图元@层 | 分组 | 分面`（`ai_data_template.make_label`，引擎按它找数据，不能改）。
 * 显示时去掉开头的图元代号：`曲线 “hline_summary | 对照组”` → `汇总线 “对照组”`。只认登记过的图元代号，用户自己起的名字原样保留。
 */
const TEMPLATE_MARKS =
  'jitter|points|line|step|band|errorbar|bar|stacked_bar|box|violin|hist|ecdf|density|fit_line|identity_line|hline_summary|heatmap|field_map|dot_matrix|paired_lines'
const TEMPLATE_LABEL = new RegExp(`^(曲线|散点|柱形系列) “(${TEMPLATE_MARKS})(?:@\\w+)? \\| (.+)”$`, 's')
/** 代号单独成名（没有分组）时只有这三种有自己的叫法 */
const TEMPLATE_BARE = /^曲线 “(hline_summary|fit_line|identity_line)(?:@\w+)?”$/
const MARK_NAME_KEYS: Record<string, string> = { hline_summary: 'summaryLine', fit_line: 'fitLine', identity_line: 'identityLine' }
const TYPE_NAMED_KEYS: Record<string, string> = { 曲线: 'lineNamed', 散点: 'scatterNamed', 柱形系列: 'barSeriesNamed' }

const EMPTY_NAMED = / “\s*”$/

function templateLabel(label: string): string | null {
  const bare = TEMPLATE_BARE.exec(label)
  if (bare) return t(`engineLabel.${MARK_NAME_KEYS[bare[1]]}`, { ns: 'inspector' })
  const m = TEMPLATE_LABEL.exec(label)
  if (!m) return null
  // 分隔符是没有转义的竖线；数据文字里自带的竖线与反斜杠在引擎侧转义过，这里还原
  const value = m[3].split(' | ').map((s) => s.replace(/\\([\\|])/g, '$1')).join(' · ')
  const special = m[1] === '曲线' ? MARK_NAME_KEYS[m[2]] : undefined
  return t(`engineLabel.${special ? `${special}Named` : TYPE_NAMED_KEYS[m[1]]}`, { ns: 'inspector', value })
}

function engineLabelRaw(label: string): string {
  // 内容是空的（用户把图例项文字删掉了）：只说类型，不留一对空引号
  if (EMPTY_NAMED.test(label)) return engineLabelRaw(label.replace(EMPTY_NAMED, ' “\u0000”')).replace(/\s*[“„«「]\s*\u0000.*$/s, '')
  const template = templateLabel(label)
  if (template) return template
  const copy = COPY_LABEL.exec(label)
  if (copy) return t('engineLabel.copyOf', { ns: 'inspector', name: engineLabelRaw(copy[1]) })
  for (const { re, key } of ENGINE_LABEL_PATTERNS) {
    const m = re.exec(label)
    if (!m) continue
    if (key === 'axesTwin') {
      // (宿主序号, 轴侧, 可选“ 序号”) 三个组：轴侧翻成当前语言，序号原样拼上
      const side = t(`engineLabel.twinSide.${AXIS_SIDE_KEYS[m[2]]}`, { ns: 'inspector' })
      return t('engineLabel.axesTwin', { ns: 'inspector', value: m[1], side, ord: m[3] ?? '' })
    }
    if (key === 'axisSideTickLabels') {
      const side = t(`engineLabel.twinSide.${AXIS_SIDE_KEYS[m[1]]}`, { ns: 'inspector' })
      return t('engineLabel.axisSideTickLabels', { ns: 'inspector', side })
    }
    // 单捕获组统一喂给 {{value}}；轴标签那条是 (轴名, 文字) 两个组
    const values =
      m.length === 3
        ? { axis: m[1], value: m[2] }
        : m.length === 2
          ? { axis: m[1], value: m[1] }
          : {}
    return t(`engineLabel.${key}`, { ns: 'inspector', ...values })
  }
  return label
}

/**
 * 引擎明确不支持的能力：不画空白页、不摆假的 disabled 控件，
 * 而是说清为什么，并把用户导向改图助手（那条路真能做到）。
 *
 * 目前是空表。**色条曾经在这里**——那条说明写的是「翻转方向必须销毁重建
 * 色条轴、会打乱 gid」，而引擎已改成**就地**改造（同一个 Axes 对象，
 * `fig.axes` 顺序一个字节不动，见 engine/overrides.py 的 `_cb_reorient`），
 * 方向与两端延伸都成了普通的 enum 字段。留着这条机制是因为「说清为什么
 * 做不到」比「摆一个点了没反应的控件」好，下一个真做不到的能力还得用它。
 */
export const UNSUPPORTED_ROLES = [] as const

export const unsupportedOf = (role: string): { title: string; reason: string } | undefined =>
  (UNSUPPORTED_ROLES as readonly string[]).includes(role)
    ? {
        title: t(`unsupported.${role}.title`, { ns: 'inspector' }),
        reason: t(`unsupported.${role}.reason`, { ns: 'inspector' }),
      }
    : undefined

/**
 * 字段的「中性默认」——等于它就说明脚本没在这上面做文章。
 * 只登记有明确关闭态的开关与零值，其余字段不表态（避免误判成「有内容」）。
 */
const NEUTRAL: Record<string, unknown> = {
  bbox_visible: false,
  stroke_enabled: false,
  axis_arrows: false,
  visible: true,
  rotation: 0,
  grid_x: false,
  grid_y: false,
  // 刻度线四边开关：matplotlib 默认下/左有、上/右无（issue #92）
  ticks_bottom: true,
  ticks_top: false,
  ticks_left: true,
  ticks_right: false,
  frameon: false,
  transparent: false,
  invert_x: false,
  invert_y: false,
  outline_visible: false,
  major_mode: 'auto',
  minor_mode: 'auto',
  minor_format: 'none',
  extend: 'neither',
}

/**
 * 分组是否「已经有内容」：组里任一字段被脚本设成了非中性值，或用户改过。
 *
 * 这条是可发现性的关键：Ra 标签本来就带黑底（bbox_visible=true），
 * 折叠着会让用户以为背景不可编辑，所以这种组要默认展开。
 */
export function groupHasContent(
  fields: { prop: string; value: unknown }[],
  isOverridden: (prop: string) => boolean,
): boolean {
  return fields.some((f) => {
    if (isOverridden(f.prop)) return true
    if (!(f.prop in NEUTRAL)) return false
    return f.value !== NEUTRAL[f.prop]
  })
}

/**
 * 组的显示名：「共享色条组（子图 2、子图 3）」。组不是图内元素、引擎不给它起中文名——
 * 名字由成员子图的名字现拼，跟着当前语言走（成员名照样过 `engineLabel`）。元素树、
 * 面包屑、「只看此分支」的提示条都从这一个出口取。
 */
export function groupName(group: ManifestGroup, manifest: Manifest): string {
  const sep = t('modelGroup.memberSeparator', { ns: 'inspector' })
  const members = group.subplot_gids
    .map((g) => manifest.elements.find((e) => e.gid === g))
    .map((e, i) => (e ? engineLabel(e.label) : group.subplot_gids[i]))
    .join(sep)
  return t('modelGroup.sharedColorbar', { ns: 'inspector', members })
}
