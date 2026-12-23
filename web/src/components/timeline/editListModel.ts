import type { Manifest } from '@/lib/api'
import { COPY_PROP, isCopyGid } from '@/lib/figureElementCopy'
import { isEffectiveOverrideAt } from '@/lib/effectiveOverride'
import { userEditCount } from '@/lib/overrideCounts'
import { isStaleIdentityOverride } from '@/lib/overrideIdentity'
import { pagePtLens, PAGE_PT_PROPS } from '@/lib/stylePresets'
import type { ChangeValue } from '@/lib/vectorChanges'
import { optionLabel } from '@/store/actions'
import type { PanelObject } from '@/types/document'
import { changeValue } from '../changePlan/changePlanModel'
import { fullTextOf, untruncatedLabel } from '../inspector/identityCrumbs'
import { displayLabel } from '../inspector/roles/mathtext'

/** 一处修改：改前（脚本原值，引擎没报就缺席）→ 改后；`targets` = 撤回这一处要清掉的地址 */
export interface EditRow {
  gid: string
  prop: string
  /** 并进系列那张卡的单根柱子：它自己的名字（引擎原文） */
  part?: string
  /** 属性名按哪个角色叫 */
  role?: string
  /** 图内副本本身（`copy_of`）：不是「某项设置」，撤回 = 去掉这个副本 */
  copy?: boolean
  before?: ChangeValue
  /** 缺席 = 结构化的值，说不成一句话 */
  after?: ChangeValue
  targets: { gid: string; prop: string }[]
}

export interface EditGroup {
  gid: string
  /** 元素此刻的名字（引擎原文，截断的用户文字已补全，显示前过 `engineLabel`）；不在清单里时缺席 */
  label?: string
  role?: string
  /** 图里已经没有这个元素了（或 gid 换了主人）：不能定位，只能撤回 */
  gone: boolean
  rows: EditRow[]
}

/** 一个值在界面上怎么说：枚举走属性面板那张表，pt 量带单位，其余与修改方案同一份说法 */
export function editValue(prop: string, v: unknown): ChangeValue | undefined {
  if (Array.isArray(v) && v.length > 0 && v.every((x) => typeof x === 'string')) return editValue(prop, v[0])
  if (typeof v === 'string' && v) {
    const named = optionLabel(prop, v)
    if (named !== v) return { text: named }
    // matplotlib 的 'none' = 没有这一笔（描边 / 填充）
    if (/^none$/i.test(v)) return changeValue(prop, null)
  }
  // 公式先换成可读文本再截短：截断了的 `$` 不成对，就换不成了
  const out = changeValue(prop, typeof v === 'string' ? displayLabel(v) : v)
  return out && typeof v === 'number' && PAGE_PT_PROPS.has(prop) ? { ...out, text: `${out.text} pt` } : out
}

/**
 * 这张图被改过的每一处，按元素分组，最近动过的元素在前。
 * 与「N 项已修改」同一判据（`userEditCount` 不数记号）；重复的 (gid, prop) 只列生效的那条。
 * `manifest` 只用来取名字与原值（显示用），缺席时照样列出、照样能撤回。
 */
export function editGroups(panel: PanelObject, manifest: Manifest | null): EditGroup[] {
  const lens = pagePtLens(panel)
  const byGid = new Map(manifest?.elements.map((e) => [e.gid, e]))
  // 单根柱子并进它的系列：四根柱子换色是一件事，不占四张卡
  const seriesOf = (gid: string) => byGid.get(/^(.+)\.bar_\d+$/.exec(gid)?.[1] ?? '')
  const unlisted = new Set(manifest?.unlisted_override_gids ?? [])
  const groups = new Map<string, EditGroup>()
  panel.overrides.forEach((o, i) => {
    if (!userEditCount([o]) || !isEffectiveOverrideAt(panel.overrides, i)) return
    const el = byGid.get(o.gid)
    const gone = !!manifest && ((!el && !unlisted.has(o.gid)) || isStaleIdentityOverride(o, manifest))
    // 同一个 gid 可能既有有效的修改、又有认错主人的旧修改：分开列
    const series = gone ? undefined : seriesOf(o.gid)
    const own = series ?? el
    const gid = own?.gid ?? o.gid
    const key = `${gone ? 'gone' : 'live'}\0${gid}`
    const at = { gid: o.gid, ...(el ? { role: el.role } : {}), ...(series && el ? { part: el.label } : {}) }
    const g: EditGroup = groups.get(key) ?? { gid, ...(own && !gone ? { label: untruncatedLabel(own.label, fullTextOf(own)), role: own.role } : {}), gone, rows: [] }
    const target = { gid: o.gid, prop: o.prop }
    if (o.prop === COPY_PROP && isCopyGid(o.gid)) {
      // 去掉副本 = 连同它身上的样式一起清，不留下指向空处的修改
      const targets = panel.overrides.filter((x) => x.gid === o.gid).map((x) => ({ gid: x.gid, prop: x.prop }))
      g.rows.unshift({ ...at, prop: o.prop, copy: true, targets })
    } else {
      const original = gone ? undefined : el?.editable.find((f) => f.prop === o.prop)?.value_original
      const after = editValue(o.prop, lens.toPage(o.prop, o.value))
      g.rows.push({
        ...at,
        prop: o.prop,
        ...(original !== undefined && after ? { before: editValue(o.prop, lens.toPage(o.prop, original)) } : {}),
        ...(after ? { after } : {}),
        targets: [target],
      })
    }
    groups.delete(key)
    groups.set(key, g)
  })
  return [...groups.values()].reverse()
}

/** 小样张取值：元素此刻的值；柱形系列的填充色取每根柱子自己的颜色 */
export function sampleValues(gid: string, manifest: Manifest | null): (prop: string) => unknown {
  const value = (g: string, prop: string) => manifest?.elements.find((e) => e.gid === g)?.editable.find((f) => f.prop === prop)?.value
  return (prop) => {
    if (prop !== 'facecolor') return value(gid, prop)
    const bars = (manifest?.elements ?? []).filter((e) => e.gid.startsWith(`${gid}.bar_`)).map((e) => value(e.gid, prop))
    return bars.length ? bars : value(gid, prop)
  }
}
