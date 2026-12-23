/**
 * 修改方案「应用」的纯逻辑（ADR 0206 §四）：规范化、逐组勾选后的 override 列表、基线核对。
 *
 * **同源对**：`canonicalPatches` / `applyGroups` 与后端 `engine/patchspec.canonicalize`、`engine/changeplan.apply_groups` 是同一个定义，
 * 两侧各读 `tests/golden/change_plan_apply_vectors.json` 对拍（本侧 `changePlanApply.golden.test.ts`，后端 `tests/test_changeplan_golden.py`）。
 * 改任何一侧都要同步另一侧与向量。规则：形状不合规的条目剔除；同一 (gid, prop) 最后一条赢（整条为单位，identity 不继承）；按 (gid, prop) 的
 * Unicode 码点序排序（与 Python 的字符串比较一致，不用 UTF-16 码元序）。
 *
 * 只做算术与比较，不碰文档：写文档是 `store/changePlanStore` 经 `documentStore.commit` 的一次提交。
 */
import type { ChangePlanGroup, ChangePlanPatch } from '@/lib/api'
import type { PanelOverride } from '@/types/document'
import { isProjectCenteringOverride } from '@/lib/projectCenteringMarker'
import { isRedrawFrameOverride } from '@/lib/scriptedBitmaps'

type Json = null | boolean | number | string | Json[] | { [k: string]: Json }

function validValue(v: unknown, depth = 0): boolean {
  if (depth > 32) return false
  if (v === null || typeof v === 'boolean' || typeof v === 'string') return true
  if (typeof v === 'number') return Number.isFinite(v)
  if (Array.isArray(v)) return v.every((x) => validValue(x, depth + 1))
  if (typeof v === 'object') return Object.values(v as object).every((x) => validValue(x, depth + 1))
  return false
}

/** 按 Unicode 码点比较（Python `str` 的序）；`<` 比的是 UTF-16 码元，astral 字符会排错位 */
function cmp(a: string, b: string): number {
  const x = Array.from(a)
  const y = Array.from(b)
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    const d = x[i].codePointAt(0)! - y[i].codePointAt(0)!
    if (d !== 0) return d
  }
  return x.length - y.length
}

/** 规范化后的 override 列表（同后端 `patchspec.canonicalize`）；非列表 = 空 */
export function canonicalPatches(patches: unknown): ChangePlanPatch[] {
  if (!Array.isArray(patches)) return []
  const merged = new Map<string, ChangePlanPatch>()
  for (const e of patches) {
    if (e === null || typeof e !== 'object' || Array.isArray(e)) continue
    const r = e as Record<string, unknown>
    const { gid, prop } = r
    if (typeof gid !== 'string' || !gid || typeof prop !== 'string' || !prop) continue
    if (!('value' in r) || !validValue(r.value)) continue
    if ('identity' in r && (typeof r.identity !== 'string' || !r.identity)) continue
    const item: ChangePlanPatch = { gid, prop, value: r.value }
    if (typeof r.identity === 'string') item.identity = r.identity
    // JSON 数组当键：gid / prop 里出现任何字符都不会串键
    merged.set(JSON.stringify([gid, prop]), item)
  }
  return [...merged.values()].sort((a, b) => cmp(a.gid, b.gid) || cmp(a.prop, b.prop))
}

/** B0 ⊕ 勾选的那些组的 `patch`（规范化后的全量列表；带 `key` 的联动行要它自己也在 `keys` 里）；同后端 `changeplan.apply_groups` */
export function applyGroups(
  base: readonly unknown[],
  groups: readonly Pick<ChangePlanGroup, 'key' | 'changes'>[],
  keys: Iterable<string>,
): ChangePlanPatch[] {
  const chosen = new Set(keys)
  const out: unknown[] = [...base]
  for (const g of groups) {
    if (!chosen.has(g.key)) continue
    // 联动行（ADR 0219 §五）带自己的 `key`：组与它自己都勾上才写
    for (const c of g.changes) if (typeof c.key !== 'string' || chosen.has(c.key)) out.push(c.patch)
  }
  return canonicalPatches(out)
}

type KeyedGroup = Pick<ChangePlanGroup, 'key' | 'changes'>

/** 勾上的 key（组 + 联动行，ADR 0219 §五）：`unchecked` 里记着取消的；交给 `applyGroups` */
export function checkedKeys(groups: readonly KeyedGroup[], unchecked: Readonly<Record<string, boolean>>): string[] {
  const out: string[] = []
  for (const g of groups) {
    if (unchecked[g.key]) continue
    out.push(g.key)
    for (const c of g.changes) if (typeof c.key === 'string' && !unchecked[c.key]) out.push(c.key)
  }
  return out
}

/** 卡片初始的「取消勾选」：默认不勾的联动行（按名字对上的同名系列）；没有 = 空对象（与以前一致） */
export function initialUnchecked(plan: { groups: readonly KeyedGroup[] } | null | undefined): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  for (const g of plan?.groups ?? []) for (const c of g.changes) if (typeof c.key === 'string' && c.default_off) out[c.key] = true
  return out
}

/**
 * 新一版方案到达时的取消勾选：上一版里已有的 key 保留用户的选择，这一版**新出现**的默认不勾的联动行补成不勾。
 * 每条把方案放进卡里的路径（生成、续改、「再加一条」、插件出的方案）都要过它，否则同名系列那行会显示成勾上、应用时也写进去。
 */
export function seedUnchecked(
  prev: Readonly<Record<string, boolean>>,
  prevPlan: { groups: readonly KeyedGroup[] } | null | undefined,
  plan: { groups: readonly KeyedGroup[] } | null | undefined,
): Record<string, boolean> {
  const known = new Set<string>()
  for (const g of prevPlan?.groups ?? []) {
    known.add(g.key)
    for (const c of g.changes) if (typeof c.key === 'string') known.add(c.key)
  }
  const out = { ...prev }
  for (const [k, v] of Object.entries(initialUnchecked(plan))) if (!known.has(k)) out[k] = v
  return out
}

/** 当前勾选是不是方案的默认勾选（= `candidate_patches`、「修改后」那张图）：每组都勾、联动行与默认一致 */
export function isDefaultSelection(groups: readonly KeyedGroup[], unchecked: Readonly<Record<string, boolean>>): boolean {
  for (const g of groups) {
    if (unchecked[g.key]) return false
    for (const c of g.changes) if (typeof c.key === 'string' && !!unchecked[c.key] !== !!c.default_off) return false
  }
  return true
}

/** 键序固定的序列化：同一份内容 = 同一个串（嵌套对象键序不影响比较） */
function stable(v: Json | undefined): string {
  if (Array.isArray(v)) return `[${v.map(stable).join(',')}]`
  if (v !== null && typeof v === 'object') {
    return `{${Object.keys(v)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stable(v[k])}`)
      .join(',')}}`
  }
  return JSON.stringify(v ?? null)
}

/** 两份 override 列表规范化之后是不是同一件事（基线核对、撤销前核对用） */
export function samePatches(a: readonly unknown[], b: readonly unknown[]): boolean {
  return stable(withoutMarkers(a) as unknown as Json) === stable(withoutMarkers(b) as unknown as Json)
}

/**
 * 比较「这张图的修改是不是那一份」时不算项目默认的文字居中（`figure.text_box_centering`，ADR 0241）：它是文档写入口按项目字段
 * 派生的标记，不是谁的修改——写下方案之后它会被自动补上，后端算 `base_patches` 时可能带着也可能没带。不改 `canonicalPatches`：
 * 那是与后端 `patchspec.canonicalize` 对拍的同源对，这里只在比较这一步去掉。
 * 「用脚本重画」记号（`figure.frame = "savefig"`）同理：PDF 原件进单图编辑后后台自动落的一条、什么都不改（`isRedrawFrameOverride`），
 * 慢机器上它会落在「发出指令」与「方案回来」之间，只比 override 就把没人动过的图判成「图已改过」。写入方案时由 `writeOverrides` 保留它。
 */
const withoutMarkers = (patches: readonly unknown[]): ChangePlanPatch[] =>
  canonicalPatches(patches).filter((p) => !isProjectCenteringOverride(p) && !isRedrawFrameOverride(p))

/** 方案的 patch → 文档里的 `PanelOverride`（形状相同，这里只是去掉多余字段、成为新对象） */
export function toOverrides(patches: readonly ChangePlanPatch[]): PanelOverride[] {
  return patches.map((p) => ({ gid: p.gid, prop: p.prop, value: p.value, ...(p.identity ? { identity: p.identity } : {}) }))
}

/** 图源身份：方案是为「这个文件 + 这份脚本（+ 磁盘修订）」算的；换素材 / 脚本改了，方案就不再适用 */
export interface PlanSource {
  fileId: string
  script: string | null
  /** 磁盘素材的修订（mtime）；两边都有才比（还没读到不算变了） */
  mtime?: number
}

export function sameSource(a: PlanSource, b: PlanSource): boolean {
  return a.fileId === b.fileId && (a.script ?? null) === (b.script ?? null) && (a.mtime === undefined || b.mtime === undefined || a.mtime === b.mtime)
}

/** 卡片 / 弹窗 / 应用判据共用的状态来源（`PlanEntry` 的结构子集，免得 lib 反过来依赖 store） */
export interface PlanStatusInput {
  status: 'generating' | 'ready' | 'applied' | 'discarded' | 'stale' | 'failed' | 'handoff' | 'answered'
  /** 'vector' = 改图助手改画布矢量对象的方案：不挂在某张图上，基线由应用那一刻的 handle 自己核 */
  kind?: 'figure' | 'vector'
  plan?: { base_patches: readonly unknown[]; base?: { target: string }; kind?: 'script' }
  appliedPatches?: readonly unknown[]
  /** 应用那一次 commit 的历史条目 */
  appliedEntry?: unknown
  source?: PlanSource
}

/**
 * 卡片此刻的状态：存着的状态 + 这张图**此刻**的 override（`current`，图不在了 = null）+ 图源身份（`source`，此刻的）。
 * 待确认 / 已应用的方案以文档为准——⌘Z 把应用撤回了就又是「待确认」，重做回来又是「已应用」，
 * 既不是方案的改前也不是我们写的那份就是「图已改过」（对不上了）。**换了素材 / 脚本**（图源身份对不上，或后端记的 `base.target` 不是这个文件）
 * 同样是「图已改过」——换素材后 overrides 可能恰好也是空的，只比 override 会把为原图算的 patch 写进新图。其余状态照存着的。
 */
export function effectiveStatus(
  e: PlanStatusInput,
  current: readonly unknown[] | null,
  source?: PlanSource | null,
): PlanStatusInput['status'] {
  if ((e.status !== 'ready' && e.status !== 'applied') || !e.plan) return e.status
  // 矢量编辑方案按对象状态判（`changePlanModel.effectiveStatus`，历史条目会被之后的回写换掉）：这里原样
  if (e.kind === 'vector') return e.status
  // 脚本修改方案（ADR 0206 PR 6）：应用 / 撤销都是后端写脚本，不在文档历史里——已应用就是已应用（⌘Z 不撤脚本）；
  // 待确认时脚本是否还是生成时那一版由后端在应用那一刻锁内核（对不上 409 → 卡片转「图已改过」），图源修订这里不看
  // （撤销之后脚本回到改前，同一份方案可以再应用）
  if (e.plan.kind === 'script') {
    if (e.status === 'applied') return 'applied'
    if (!current) return 'stale'
    if (source && e.plan.base && e.plan.base.target !== source.fileId) return 'stale'
    return samePatches(current, e.plan.base_patches) ? 'ready' : 'stale'
  }
  if (!current) return 'stale'
  if (source) {
    // 已应用的卡以文档里持久化的事实为准：这张图此刻的修改仍是应用时写下的那份、图还是同一个素材 = 已应用。
    // 素材的修订（mtime）不看——重开项目后脚本重新跑过、文件时间变了，不等于这次应用丢了（#2892）
    if (e.status === 'applied' && e.appliedPatches && samePatches(current, e.appliedPatches)
      && (!e.source || (e.source.fileId === source.fileId && (e.source.script ?? null) === (source.script ?? null)))
      && (!e.plan.base || e.plan.base.target === source.fileId)) return 'applied'
    if (e.source && !sameSource(e.source, source)) return 'stale'
    if (e.plan.base && e.plan.base.target !== source.fileId) return 'stale'
  }
  if (e.status === 'applied' && e.appliedPatches && samePatches(current, e.appliedPatches)) return 'applied'
  return samePatches(current, e.plan.base_patches) ? 'ready' : 'stale'
}
