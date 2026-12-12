/**
 * 「置灰要说原因」门禁（「不许无声失败」三件事里的 (a)，规则：docs/rules/frontend/ui-visual-discipline.md）：
 * 每个**可能为真**的 `disabled` / `aria-disabled`，身边要有一句会随状态变的原因，或落在下面几类「用户看得见原因」的形状里；
 * 否则必须在台账 `disabledReasonLedger.json` 登记。
 *
 * 主语：**每一个带置灰属性的 JSX 元素**（不是每个按钮——菜单项、开关、输入框、下拉都算）。
 * 判据（TypeScript AST，扫描器 `test/disabledReasonScan.ts`）：
 *  - 有原因：`title` / `aria-describedby` / `aria-description` / `disabledReason`（菜单项另认 `reason` / `tip`），且值与置灰表达式共用变量、
 *    或名字本身在算原因；或 `<Tip><span tabIndex><Button disabled/></span></Tip>` 这种「包一层专给置灰控件出气泡」的写法。
 *    置灰的原生控件收不到指针事件，所以直接包在外面的 Tip / IconButton 的 `tip` **不算**。
 *  - 豁免（每类都是「用户当场看得见原因」，各自有单测钉死形状）：忙碌（控件自己转圈 / 变文案，或表达式只由 busy / switching / saving
 *    这类名字组成）、转发（`disabled={disabled}`，原因归给传 prop 的调用点）、空值（`!x.trim()`、`xs.length === 0`）、
 *    边界（`i === 0` 的上移）、表单锁定（`!editable` 且 `editable` 由 busy 算出）、以上几类用 `||` 拼起来。
 *  - 判不出就别判：看不出的写法落在「无原因」一侧，由台账兜住，不静默放过。
 * 台账键 = 文件 + 外层组件 + 标签 + 置灰表达式（不用行号），同键多处用 `count`；`reason` 以 `TODO(silent): ` 开头 = 真无声置灰、
 * 待补原因，站点数钉在 `SILENT_CAP`，**只许降不许升**。
 */
import { describe, expect, it } from 'vitest'
import { scan, scanSource, type DisabledSite } from './test/disabledReasonScan'
import ledgerJson from './disabledReasonLedger.json'

/**
 * `TODO(silent)` 条目覆盖的站点数上限：只许降不许升（补上原因就删台账条目并把这个数改小）。
 * 172→176：忙碌标记改成只解释与它同名的 `||` 条件（`loading={busy} disabled={busy || !ready}` 不再整体放行），新暴露 4 处。
 */
const SILENT_CAP = 176

interface LedgerEntry { file: string; key: string; count: number; reason: string }
const ledger = ledgerJson.entries as LedgerEntry[]
const idOf = (e: { file: string; key: string }) => `${e.file} :: ${e.key}`
const isTodo = (e: LedgerEntry) => e.reason.startsWith('TODO(silent): ')

describe('置灰要说原因：无原因、非豁免的置灰点都在台账里', () => {
  const all = scan()
  const needLedger = all.filter((s) => !s.hasReason && !s.exempt)

  it('实际「无原因置灰点」集合 == 台账', () => {
    const actual = new Map<string, number>()
    for (const s of needLedger) actual.set(idOf(s), (actual.get(idOf(s)) ?? 0) + 1)
    const expected = new Map<string, number>()
    for (const e of ledger) expected.set(idOf(e), (expected.get(idOf(e)) ?? 0) + e.count)
    const missing = [...actual].filter(([k, n]) => (expected.get(k) ?? 0) < n).map(([k, n]) => `${k}（实际 ${n}，台账 ${expected.get(k) ?? 0}）`)
    const stale = [...expected].filter(([k, n]) => (actual.get(k) ?? 0) < n).map(([k, n]) => `${k}（台账 ${n}，实际 ${actual.get(k) ?? 0}）`)
    expect(
      { 新增未登记: missing, 台账陈旧: stale },
      '新增未登记 = 这个控件置灰了却没说为什么：给它一句原因（Button 的 disabledReason / 原生 title / 菜单项 reason），' +
        '或确属用户当场看得懂的，去 disabledReasonLedger.json 登记并写真理由。台账陈旧 = 已经补了原因或控件已删，删掉对应条目并下调 SILENT_CAP。',
    ).toEqual({ 新增未登记: [], 台账陈旧: [] })
  })

  it('台账条目：理由必填、不许占位、键不重复、count 为正整数', () => {
    const seen = new Set<string>()
    for (const e of ledger) {
      expect(seen.has(idOf(e)), `重复条目 ${idOf(e)}`).toBe(false)
      seen.add(idOf(e))
      expect(Number.isInteger(e.count) && e.count > 0, `${idOf(e)} 的 count 必须是正整数`).toBe(true)
      const r = e.reason.replace(/^TODO\(silent\):\s*/, '').trim()
      expect(r.length >= 12, `${idOf(e)} 的 reason 太短 / 为空`).toBe(true)
      expect(/^(待定|无|n\/a|todo|tbd|xxx|同上|\.+)$/i.test(r), `${idOf(e)} 的 reason 是占位`).toBe(false)
      expect(/\d+\s*:\s*\d+$/.test(e.key) || /:\d+\b/.test(e.key), `${idOf(e)} 的键里不许带行号`).toBe(false)
    }
  })

  it('TODO(silent) 站点数不超过上限（只许降不许升）', () => {
    const n = ledger.filter(isTodo).reduce((a, e) => a + e.count, 0)
    expect(n, '无声置灰变多了：新增的置灰控件要么说原因，要么写真理由登记').toBeLessThanOrEqual(SILENT_CAP)
  })

  it('扫描器自检：确有置灰点与各类豁免被认出（防扫描器静默失效）', () => {
    expect(all.length).toBeGreaterThan(300)
    const kinds = new Set(all.map((s) => s.exempt).filter(Boolean))
    for (const k of ['busy-structural', 'busy-name', 'forwarded', 'empty', 'boundary', 'form-lock', 'busy-or-empty']) {
      expect(kinds.has(k as DisabledSite['exempt']), `一类豁免都没认出：${k}`).toBe(true)
    }
    expect(all.some((s) => s.hasReason)).toBe(true)
  })
})

/** 反证：植入的写法必须按预期被判。每个 case 是一段 TSX。 */
const judge = (src: string): DisabledSite[] => scanSource('planted.tsx', src)
const bad = (s: DisabledSite) => !s.hasReason && !s.exempt

describe('扫描器反证：植入的无声置灰被抓到，说了原因的放行', () => {
  it('植入：无原因的置灰按钮 → 判红', () => {
    const r = judge(`export function C({ ready }: { ready: boolean }) { return <Button onClick={go} disabled={!ready}>去</Button> }`)
    expect(r).toHaveLength(1)
    expect(bad(r[0])).toBe(true)
  })
  it('植入：IconButton 的 tip 讲了原因，但置灰的原生控件浮不出气泡 → 仍判红', () => {
    const r = judge(`export function C({ blocked }: { blocked: boolean }) { return <IconButton label="合并" tip={blocked ? '至少选两张' : true} disabled={blocked} /> }`)
    expect(bad(r[0])).toBe(true)
  })
  it('植入：title 只是控件的名字（静态串 / 与置灰无关）→ 判红', () => {
    const r = judge(`export function C({ ready }: { ready: boolean }) { return <button title="合并" disabled={!ready} /> }`)
    expect(bad(r[0])).toBe(true)
    const r2 = judge(`export function C({ ready, mode }: { ready: boolean; mode: string }) { return <button title={mode === 'a' ? '甲' : '乙'} disabled={!ready} /> }`)
    expect(bad(r2[0])).toBe(true)
  })
  it('title 随置灰状态变 → 放行', () => {
    const r = judge(`export function C({ ready }: { ready: boolean }) { return <button title={ready ? undefined : '先选一张图'} disabled={!ready} /> }`)
    expect(r[0].hasReason).toBe(true)
  })
  it('Button 的 disabledReason（共享载体）→ 放行', () => {
    const r = judge(`export function C({ n }: { n: number }) { return <Button disabledReason={n < 2 ? '至少选两项' : undefined} disabled={n < 2} /> }`)
    expect(r[0].hasReason).toBe(true)
  })
  it('菜单项的 reason / tip → 放行；同样的 tip 挂在 Button 上不算载体', () => {
    expect(judge(`export function C({ off }: { off: boolean }) { return <MenuItem disabled={off} reason={off ? '先选图' : undefined}>x</MenuItem> }`)[0].hasReason).toBe(true)
    expect(bad(judge(`export function C({ off }: { off: boolean }) { return <Button disabled={off} tip={off ? '先选图' : undefined}>x</Button> }`)[0])).toBe(true)
  })
  it('Tip 与置灰控件之间隔一层 span（专为置灰出气泡）→ 放行', () => {
    const r = judge(`export function C() { return <Tip label={why}><span tabIndex={0}><Button disabled>x</Button></span></Tip> }`)
    expect(r[0].hasReason).toBe(true)
  })
  it('豁免各类的形状', () => {
    const ex = (expr: string) => judge(`export function C() { return <Button disabled={${expr}}>x</Button> }`)[0].exempt
    expect(ex('busy')).toBe('busy-name')
    expect(ex('entry.answering')).toBe('busy-name')
    expect(ex("phase === 'busy'")).toBe('busy-name')
    expect(ex('!name.trim()')).toBe('empty')
    expect(ex('items.length === 0')).toBe('empty')
    expect(ex('i === 0')).toBe('boundary')
    expect(ex('offset + PAGE >= total')).toBe('boundary')
    expect(ex('busy || !name.trim()')).toBe('busy-or-empty')
    // 以下都不该被豁免：别处的状态 / 带 null 比较 / 与忙碌无关的组合
    expect(ex('count < 2')).toBeNull()
    expect(ex('offset === null')).toBeNull()
    expect(ex('done === 0')).toBeNull()
    expect(ex('busy || !ready')).toBeNull()
    expect(ex('!ready')).toBeNull()
  })
  it('转发只在 disabled 是外层组件自己的形参时成立；editable 只在由 busy 算出时是表单锁定', () => {
    expect(judge(`export function C({ disabled }: { disabled: boolean }) { return <Button disabled={disabled}>x</Button> }`)[0].exempt).toBe('forwarded')
    expect(bad(judge(`export function C() { const disabled = f(); return <Button disabled={disabled}>x</Button> }`)[0])).toBe(true)
    expect(judge(`export function C() { const busy = useB(); const editable = !busy && p !== 'done'; return <input disabled={!editable} /> }`)[0].exempt).toBe('form-lock')
    expect(bad(judge(`export function C() { const editable = useRights(); return <input disabled={!editable} /> }`)[0])).toBe(true)
  })
  it('忙碌标记只解释同名条件：`loading={busy} disabled={busy || !ready}` 不得整体放行', () => {
    const r = judge(`export function C({ ready, busy }: any) { return <Button loading={busy} disabled={busy || !ready}>x</Button> }`)
    expect(bad(r[0])).toBe(true)
    // 每个条件都有交代时仍放行：同名忙碌、空值、边界
    expect(judge(`export function C({ busy }: any) { return <Button loading={busy} disabled={busy}>x</Button> }`)[0].exempt).toBe('busy-structural')
    expect(judge(`export function C({ busy, name }: any) { return <Button loading={busy} disabled={busy || !name.trim()}>x</Button> }`)[0].exempt).toBe('busy-structural')
    // Spinner 条件同理
    expect(bad(judge(`export function C({ ready, busy }: any) { return <Button disabled={busy || !ready}>{busy && <Spinner />}x</Button> }`)[0])).toBe(true)
  })
  it('「loading 只管转圈」不替别的置灰背书；false / undefined / 不可点的 aria-disabled 说明元素不进扫描', () => {
    expect(bad(judge(`export function C({ ready, busy }: any) { return <Button loading={busy} disabled={!ready}>x</Button> }`)[0])).toBe(true)
    expect(judge(`export function C() { return <Button disabled={false}>x</Button> }`)).toHaveLength(0)
    expect(judge(`export function C() { return <span aria-disabled={true}>灰字说明</span> }`)).toHaveLength(0)
  })
})
