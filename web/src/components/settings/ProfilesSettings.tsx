/**
 * 「样式」与「规范」两个设置分区共用的骨架（Session 10，ADR 0029；Session 19
 * 起按 `kind` 分成两页，ADR 0038）。
 *
 * 两件事**绝不放进同一张表单**：
 *
 *     样式 Style  —— 图长什么样；应用到图 = 一次可撤销的文档修改
 *     规范 Spec   —— 图要满足什么；只用于检查，**永远不改图**
 *
 * 两者共用列表与增删改复制的骨架，编辑区各是各的——混在一起改的话，
 * 「我只是想把字号调大」会顺手把验收口径也放宽，而用户不会知道。
 * 规范页顶部多一行「本项目现在按哪套检查、用的是快照还是全局」——项目里存的
 * 是绑定 + 规则快照（ADR 0029），这层关系在这里说清，不在导出面板里猜。
 * 内部 id / 版本号只在「详情」折叠区里出现（`profileText.ts` 的纪律）。
 *
 * 磁盘一律走 `store/profileStore` → `/api/profiles/*` → `engine/profilestore.py`。
 * 这个组件里没有一行 fetch，也没有任何磁盘格式的知识。
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Copy, Download, Ellipsis, Plus, RotateCcw, Trash2, Upload, X } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
import { pickLabel } from '@/lib/pageColumns'
import type { ProfileKind, ProfileRecord } from '@/lib/api'
import {
  profileName,
  profileOriginLabel,
  profileTechnicalDetail,
  profileWarningText,
} from '@/lib/profileText'
import { bindingFor, journalCarry, resolveCheckSpec, type SpecCatalogEntry } from '@/lib/specBinding'
import { journalCatalogUi } from '@/lib/journalUi'
import { JournalPicker } from '../journal/JournalPicker'
import { JournalRequirements } from '../journal/JournalRequirements'
import { JournalSourceIdentityWarning } from '../journal/JournalSourceIdentityWarning'
import { JournalJperStageWarning } from '../journal/JournalJperStageWarning'
import { JournalLeukosScopeWarning } from '../journal/JournalLeukosScopeWarning'
import { JournalNanophotonicsWarning } from '../journal/JournalNanophotonicsWarning'
import { useDocumentStore } from '@/store/documentStore'
import { useProfileStore } from '@/store/profileStore'
import { isLegacyBasis, withPageBasis } from '@/lib/stylePresets'
import { bindCanvasStyle } from '@/store/styleBinding'
import { askConfirm, useUiStore } from '@/store/uiStore'
import { askDiscardDraft } from '../askDiscardDraft'
import { Button, IconButton } from '../ui/Button'
import { Card } from '../ui/Card'
import { EmptyState } from '../ui/EmptyState'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { Menu, MenuItem, MenuSeparator } from '../ui/Menu'
import { Select } from '../ui/Select'
import { NumberField, TextInput } from '../ui/Input'
import { Notice } from '../ui/Notice'
import { StatusPill } from '../ui/StatusPill'
import { Toggle } from '../ui/Toggle'
import {
  DiagnosticDisclosure,
  DiagnosticItem,
  GroupNotice,
  SettingRow,
  SettingValueRow,
} from './SettingRow'
import { StyleSamplePreview } from './StyleSamplePreview'
import { StyleProfileFields } from './StyleProfileFields'
import { derivePageColumns, type PageColumnSpec } from '@/lib/profile'
import { cn } from '@/lib/utils'
import { clearPath, rawValueText, readPath, writePath } from './profilePath'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`profiles.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/* -------------------------------------------------------------------------- */
/*  可编辑字段表                                                                */
/*                                                                            */
/*  声明式而不是每个字段手写一行：加一条规则时只在表里加一行，**而漏改的表现是   */
/*  "设置里改了、检查还按老数字"** —— 那种 bug 没有任何界面信号。               */
/* -------------------------------------------------------------------------- */
interface NumField {
  /** 点分路径，如 `widths_mm.single` */
  path: string
  labelKey: string
  min: number
  max: number
  step: number
  unit?: string
  /** 归到哪一组（`profiles.group.*`）。分组只影响排版，写进磁盘的内容一个字不变 */
  group: string
  /** 这个阈值喂给哪条检查规则（规范页专用；只做标注，设置页不复述判据） */
  rule?: string
}

const SPEC_FIELDS: NumField[] = [
  { path: 'min_effective_font_size_pt', labelKey: 'minFont', min: 1, max: 72, step: 0.5, unit: 'pt', group: 'fonts', rule: 'font-too-small' },
  { path: 'absolute_min_font_size_pt', labelKey: 'floorFont', min: 0, max: 72, step: 0.5, unit: 'pt', group: 'fonts', rule: 'font-below-absolute-floor' },
  { path: 'default_font_size_pt', labelKey: 'defaultFont', min: 1, max: 72, step: 0.5, unit: 'pt', group: 'fonts' },
  { path: 'max_font_size_pt', labelKey: 'maxFont', min: 1, max: 200, step: 1, unit: 'pt', group: 'fonts', rule: 'font-too-large' },
  { path: 'widths_mm.single', labelKey: 'singleWidth', min: 10, max: 1000, step: 1, unit: 'mm', group: 'page' },
  { path: 'widths_mm.double', labelKey: 'doubleWidth', min: 10, max: 1000, step: 1, unit: 'mm', group: 'page' },
  { path: 'widths_mm.tolerance_mm', labelKey: 'widthTolerance', min: 0, max: 50, step: 0.1, unit: 'mm', group: 'page' },
  { path: 'min_raster_dpi', labelKey: 'minDpi', min: 1, max: 4800, step: 50, unit: 'dpi', group: 'raster', rule: 'raster-dpi' },
  {
    path: 'preferred_formats.export_dpi_default',
    labelKey: 'exportDpi',
    min: 1,
    max: 4800,
    step: 50,
    unit: 'dpi',
    group: 'raster',
  },
]

/** 分组的显示顺序（表里出现的顺序不算数：加一条字段不该悄悄换掉版面）。 */
const GROUP_ORDER = ['fonts', 'page', 'raster']

/** 按 `group` 归并，顺序取 `GROUP_ORDER`。 */
function groupFields(fields: NumField[]): { group: string; fields: NumField[] }[] {
  return GROUP_ORDER.map((group) => ({ group, fields: fields.filter((f) => f.group === group) }))
    .filter((g) => g.fields.length > 0)
}

/** 一个数值字段在**只读摘要**里长什么样。没设过时说「未设置」，不谎报一个数。 */
function formatValue(raw: unknown, unit?: string): string {
  if (raw === null) return st('unspecified') // null = 该规范没规定这一项（如期刊没写栏宽），不说成 "null"
  if (raw === undefined) return st('unset')
  // 认不出的值照原值说，不说成「未设置」（与样式页同一条，`rawValueText`）
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return rawValueText(raw)
  return unit ? `${raw} ${unit}` : String(raw)
}

/**
 * 一组字段：`FormSection`（组名）+ `FieldGroup`（12 圆角的组底，行间内缩分隔线）。分组只影响排版（审计 T41 / T42）；
 * 组名留在 `data-field-group`（用例按它找这一组）。与样式页 `StyleProfileFields` 同一种分组。
 */
function ProfileFieldGroup({ group, children }: { group: string; children: ReactNode }) {
  return (
    <FormSection title={st(`group.${group}`)}>
      <FieldGroup data-field-group={group}>{children}</FieldGroup>
    </FormSection>
  )
}

/**
 * 规范页「正在使用」组里的四个关键数（Session 6；2026-10-07 设计审计 §9.1 改成四栏统计条）：最小字号 / 单栏宽 /
 * 双栏宽 / 最低分辨率，数字 17 / 600（type-heading 一档、等宽数字），名字 type-caption 在下。
 * 这是「规范 = 图要满足什么」的第一眼——与样式页（图长什么样、先看示例图）在认知上分开。数字来自
 * `resolveCheckSpec` 解析出的**本项目实际在用**的那份，不是库里正在浏览的那条；全部规则在下面的折叠行里。
 */
const KEY_RULES = ['minFont', 'singleWidth', 'doubleWidth', 'minDpi'] as const

/** 规范库下拉里「按期刊」那条虚拟条目的值（不会与真实记录 id 撞：后端 id 只有字母数字与连字符） */
const JOURNAL_ENTRY = '\u0000journal'

/** 草稿里的期刊自有栏位（从期刊复制出来的规范带着它）；没有 = null */
function draftColumns(draft: Record<string, unknown> | null): PageColumnSpec[] | null {
  const cols = draft?.page_columns
  return Array.isArray(cols) && cols.length ? (cols as PageColumnSpec[]) : null
}

const columnLabel = (c: PageColumnSpec) => pickLabel(c.label)

/**
 * 改一栏的宽度。栏位是页宽判据的权威（`derivePageColumns` 先看它），所以从期刊复制来的规范**改的是栏位本身**；
 * `widths_mm.single / double` 跟着由 exact 栏位重算（最窄 / 最宽，只有一栏时双栏为 null），与期刊折叠同一口径（ADR 0155 §3b），
 * 不留一对与栏位对不上的旧数（Codex #1849 P2）。
 */
export function withColumnWidth(d: Record<string, unknown>, index: number, width: number): Record<string, unknown> {
  const next = structuredClone(d)
  const cols = next.page_columns as PageColumnSpec[]
  cols[index] = { ...cols[index], width_mm: width }
  const exact = cols.filter((c) => (c.qualifier ?? 'exact') === 'exact').map((c) => c.width_mm)
  if (exact.length) {
    const widths = { ...((next.widths_mm as Record<string, unknown>) ?? {}) }
    widths.single = Math.min(...exact)
    widths.double = exact.length > 1 ? Math.max(...exact) : null
    next.widths_mm = widths
  }
  return next
}

/** 期刊没写时也只显示数值的字段（不是期刊会规定的东西，或者有固定的推荐值） */
const PLAIN_WHEN_SILENT = new Set(['widths_mm.tolerance_mm', 'preferred_formats.export_dpi_default'])

/**
 * 期刊条目下一个字段的显示值：期刊写了（折进预检的）→ 那个数；没写 → 「未规定」，后面小字说实际按多少检查。
 * 判据与上面 `KeyRules` 同一套：出处表里 `affects === 'preflight'` 才算期刊规定的；栏宽由期刊自有栏位派生时也算。
 */
function journalFieldValue(
  f: NumField,
  profile: Record<string, unknown>,
  sources: Record<string, { affects?: string }>,
): string {
  const raw = readPath(profile, f.path)
  const fromJournal =
    sources[f.path]?.affects === 'preflight' ||
    (f.path.startsWith('widths_mm.') && f.path !== 'widths_mm.tolerance_mm' && sources.page_columns?.affects === 'preflight')
  // 宽度容差是工具的判据参数、推荐导出分辨率期刊没写就按 600 推荐（用户 2026-11-11 裁决）：都只写数，不说「未规定」
  if (fromJournal || PLAIN_WHEN_SILENT.has(f.path)) return formatValue(raw, f.unit)
  if (f.path === 'min_effective_font_size_pt') {
    const advice = bodyAdvice(profile)
    // 期刊只给了建议值：直接写数，后面标「建议」（维护者 2026-12-16：有规定就不写「未规定」）；
    // 「约 / 通常」（typical）不是建议，照旧「未规定 · 约 N pt」，与要求清单的「有要求」一致
    if (advice?.value_pt != null && advice.qualifier === 'recommended') return `${formatValue(advice.value_pt, 'pt')} · ${st('adviceTag')}`
    if (advice?.value_pt != null) return `${st('unspecified')} · ${st('typicalHint', { pt: advice.value_pt })}`
  }
  // 底里是 null（栏宽）或 0（字号下限）= 根本不检查，只说「未规定」
  if (raw === null || raw === undefined || raw === 0) return st('unspecified')
  return `${st('unspecified')} · ${st('defaultHint', { value: raw, unit: f.unit ?? '' }).trim()}`
}

/** 期刊的正文字号建议（advisories 的 body_min）；qualifier 区分「建议」与「约 / 通常」 */
function bodyAdvice(profile: Record<string, unknown>): { value_pt?: number; qualifier?: string } | undefined {
  return (profile.advisories as { role?: string; value_pt?: number; qualifier?: string }[] | undefined)?.find((a) => a.role === 'body_min')
}

function KeyRules({
  profile,
  journalSources,
}: {
  profile: Record<string, unknown>
  /** 按期刊选的绑定里存的出处（路径 → {affects}）；没按期刊选过 = undefined，四个数照旧 */
  journalSources?: Record<string, { affects?: string }>
}) {
  const journal = journalSources != null
  // 期刊有自己的栏位表（Science 的 1 / 2 / 3 栏……）：单栏宽 + 双栏宽两格并成一格「栏宽」，列出它自己的全部栏位
  const cols = derivePageColumns(profile as never)
  const ownColumns = journal && Array.isArray(profile.page_columns) && profile.page_columns.length > 0 && cols.length > 0
  // 没按期刊选时，规范没写的那几格不占位置（一排大字「未规定」没有信息）；按期刊选过就照旧说清期刊写没写
  const keys = ownColumns
    ? (['minFont', 'columns', 'minDpi'] as const)
    : journal
      ? KEY_RULES
      : KEY_RULES.filter((k) => readPath(profile, SPEC_FIELDS.find((x) => x.labelKey === k)!.path) != null)
  if (keys.length === 0) return null
  return (
    <dl
      data-spec-key-rules
      // 只剩两格时各占一半，不在右边留空洞
      className={cn('grid gap-x-4 gap-y-2', keys.length === 2 ? 'grid-cols-2' : 'grid-cols-4 @max-[424px]:grid-cols-2 @max-[424px]:gap-y-3')}
    >
      {keys.map((key) => {
        if (key === 'columns') {
          return (
            <div key={key} data-key-rule-columns className="col-span-2 flex min-w-0 flex-col-reverse gap-0.5">
              <dt className="type-caption truncate">{st('field.columns')}</dt>
              <dd className="type-heading truncate tabular-nums">{`${cols.map((c) => c.width_mm).join(' / ')} ${'mm'}`}</dd>
            </div>
          )
        }
        const f = SPEC_FIELDS.find((x) => x.labelKey === key)!
        const raw = readPath(profile, f.path)
        // 最小字号 0 = 底规范（期刊底）没有硬性下限：说「未规定」，不露出底层的 0；期刊只给了建议值时在名字后小字提示
        const noFloor = key === 'minFont' && typeof raw === 'number' && raw <= 0
        const advice = noFloor ? bodyAdvice(profile) : undefined
        // 「建议」直接写数（维护者 2026-12-16）；「约 / 通常」大数字照旧「未规定」，小字「约 N pt」
        const recommended = advice?.value_pt != null && advice.qualifier === 'recommended'
        // 分辨率由中性底兜底（期刊没规定、或只给了建议值）：大数字「未规定」，小字写实际按多少检查
        const dpiFallback =
          journal && key === 'minDpi' && typeof raw === 'number' && journalSources?.min_raster_dpi?.affects !== 'preflight'
        // 期刊另给了线稿的分辨率下限（ADR 0227）：小字补「线条图 N dpi」（与要求清单同词）
        const lineArtRaw = key === 'minDpi' && journal ? readPath(profile, 'min_raster_dpi_line_art') : null
        const lineArt = typeof lineArtRaw === 'number' && lineArtRaw > 0 ? lineArtRaw : null
        return (
          <div key={key} className="flex min-w-0 flex-col-reverse justify-end gap-0.5">
            <dt className="type-caption truncate whitespace-nowrap">
              {st(`field.${f.labelKey}`)}
              {advice?.value_pt != null && (
                <span data-key-rule-advice> · {recommended ? st('adviceTag') : st('typicalHint', { pt: advice.value_pt })}</span>
              )}
              {dpiFallback && <span data-key-rule-default> · {st('defaultHint', { value: raw, unit: f.unit ?? '' })}</span>}
              {lineArt != null && <span data-key-rule-line-art> · {st('lineArtHint', { value: lineArt })}</span>}
            </dt>
            <dd className="type-heading truncate tabular-nums">
              {recommended
                ? formatValue(advice.value_pt!, 'pt')
                : noFloor || dpiFallback
                  ? st('unspecified')
                  : formatValue(raw, f.unit)}
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

export function ProfilesSettings({
  kind,
  onDirtyChange,
}: {
  kind: ProfileKind
  /**
   * 草稿与库里存着的那一版不一样了（含只改了名字）：外壳据此在导航项上挂一个点，
   * 切分区 / 关设置之前先问一句（设计审计 2026-10-07 §9.1）。卸载时报一次 false。
   */
  onDirtyChange?: (dirty: boolean) => void
}) {
  useTranslation('dialogs')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [draft, setDraft] = useState<Record<string, unknown> | null>(null)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement | null>(null)

  const records = useProfileStore((s) => (kind === 'style' ? s.styles : s.specs))
  const error = useProfileStore((s) => s.error)
  const conflict = useProfileStore((s) => s.conflict)
  const loaded = useProfileStore((s) => s.loaded)

  useEffect(() => {
    void useProfileStore.getState().load()
  }, [])
  // 同一个组件实例在两个分区之间复用时，选中项不能带到另一类清单上
  useEffect(() => {
    setSelectedId(null)
  }, [kind])

  /**
   * 本项目按期刊检查时，库里多一条「按期刊」的虚拟条目，而且**默认看的就是它**：此前下拉退回库里第一条（默认规范），
   * 下面列着它的 80 / 150 mm，与上面期刊的 90 / 140 / 190 mm 同屏打架，用户读成「现在按 80 / 150 检查」。
   * 期刊底 `journal-base-v1` 不列出（ADR 0155 §2），这条虚拟条目是它在库里唯一的露面方式。
   */
  const journalRef = useDocumentStore((s) => (kind === 'spec' && journalCatalogUi() ? s.doc.profile?.journalRef : undefined))
  const viewJournal = !!journalRef && (selectedId === null || selectedId === JOURNAL_ENTRY)
  const selected = useMemo(
    () => records.find((r) => r.id === selectedId) ?? (viewJournal ? null : (records[0] ?? null)),
    [records, selectedId, viewJournal],
  )

  // 选中项换了就重置草稿。**不做 merge**：把上一条的编辑内容带到下一条上，
  // 是那种"我明明没改它"的 bug 里最难查的一种。
  // `loaded` 也是键：清单没回来之前 store 里是前端的内置占位（`builtinSpecRecords`），它与后端那份**同 id、
  // 同 revision**、data 却不一定相同——只认 id + revision 的话占位的 data 会一直留在草稿里，页面显示旧值、
  // 导航挂上「没存」的点、切页弹放弃确认，而用户什么都没改（e2e 350px 用例撞出）。占位只有只读内置，
  // 所以只有只读记录把 `loaded` 算进键：加载中仍可复制 / 新建 / 导入，成功返回的可编辑记录已经是真数据，
  // 用户也已经能编辑它；迟到的清单（包括写操作触发的重拉）不能用全局 loaded 切换抹掉这份草稿（Codex #828 P1）。
  // 在渲染里换（React 的「随 props 调整 state」写法），不放 effect：effect 晚一拍，键变了的那一帧草稿还是旧的，
  // `changed` 先报一次 true 再撤——导航上的点闪一下，恰好在那一帧点切页就会弹放弃确认。
  const draftKey = selected ? `${selected.id}\u0000${selected.revision}\u0000${selected.read_only ? loaded : 'editable'}` : `none\u0000${loaded}`
  const [draftFor, setDraftFor] = useState<string | null>(null)
  if (draftFor !== draftKey) {
    setDraftFor(draftKey)
    setDraft(selected ? structuredClone(selected.data) : null)
    setName(selected ? profileName(selected) : '')
  }

  const editable = !!selected && !selected.read_only
  // 空名字不算「改好了」：让它可保存的话，保存会静默跳过改名那一步
  // （后端拒绝空名），用户看到的是"点了保存、名字没变、也没报错"。
  const dirty =
    !!selected &&
    !!draft &&
    !!name.trim() &&
    (JSON.stringify(draft) !== JSON.stringify(selected.data) ||
      name.trim() !== profileName(selected))

  /**
   * 「有没存的改动」——与上面的 `dirty` 不同，空名字也算（那是一份**改了但存不了**的
   * 草稿，丢掉它照样要问）。换选中项、新建 / 复制 / 导入（都会换选中项）、切分区、关设置
   * 都会整份丢掉它，所以这几条路先过 `leaveDraft()`。
   */
  const changed =
    !!selected &&
    !!draft &&
    (JSON.stringify(draft) !== JSON.stringify(selected.data) || name.trim() !== profileName(selected))
  const onDirtyChangeRef = useRef(onDirtyChange)
  onDirtyChangeRef.current = onDirtyChange
  useEffect(() => {
    onDirtyChangeRef.current?.(changed)
  }, [changed])
  useEffect(() => () => onDirtyChangeRef.current?.(false), [])
  /** 草稿干净就直接放行；脏了先问，「继续编辑」= false（调用方什么都不做） */
  const leaveDraft = async () => !changed || (await askDiscardDraft())
  const select = async (id: string) => {
    if (id === selected?.id) return
    if (!(await leaveDraft())) return
    setSelectedId(id)
  }

  // 样式页的字段不在这张表里：它们与左栏样式面板同一张行表（`StyleProfileFields`）
  const grouped = useMemo(() => (kind === 'spec' ? groupFields(SPEC_FIELDS) : []), [kind])


  /** 一次会写盘的操作：期间禁用按钮，无论成败都恢复。 */
  const withBusy = async <T,>(op: () => Promise<T>): Promise<T> => {
    setBusy(true)
    try {
      return await op()
    } finally {
      setBusy(false)
    }
  }

  const create = async () => {
    if (!(await leaveDraft())) return
    await withBusy(async () => {
      // 新建 = 从当前选中的那条复制（多半就是内置默认）。**空白模板没有意义**：
      // 一份什么规则都没有的规范会把所有检查静默放行。
      const base = selected ?? records[0]
      if (!base) return
      const rec = await useProfileStore.getState().duplicate(kind, base.id, st('newName'))
      if (rec) setSelectedId(rec.id)
    })
  }

  const duplicate = async () => {
    if (!(await leaveDraft())) return
    await withBusy(async () => {
      if (!selected) {
        // 期刊条目：复制的是**本项目实际在用**的那份（期刊底 + 期刊覆盖折好的全文），成为一份普通的自定义规范。
        // `listed: false` 是期刊底自己的身份，带进副本的话这份自定义在清单里也会被藏起来
        if (!viewJournal || !journalRef || !resolved) return
        const { listed: _listed, ...data } = resolved.profile as unknown as Record<string, unknown>
        const rec = await useProfileStore
          .getState()
          .create(kind, st('copyOf', { name: journalRef.label }), data)
        if (rec) setSelectedId(rec.id)
        return
      }
      // 名字**在前端拼**：后端的 `display_name` 对内置来说是中文兜底
      // （真正的名字是 `name_key` 查出来的），让后端拼就会在英文界面里
      // 造出一条叫「默认样式 副本」的配置。
      const rec = await useProfileStore
        .getState()
        .duplicate(kind, selected.id, st('copyOf', { name: profileName(selected) }))
      if (rec) setSelectedId(rec.id)
    })
  }

  const save = () =>
    withBusy(async () => {
      if (!selected || !draft) return
      const api = useProfileStore.getState()
      // 样式：旧版存下的（没有 `pt_basis`）在这里第一次被编辑时升级成按页面 pt 记，
      // 与样式面板同一条规则（`stylePresets.withPageBasis`）
      const upgraded = kind === 'style' && isLegacyBasis(draft)
      const payload = kind === 'style' ? withPageBasis(draft as { pt_basis?: 'page' }) : draft
      const saved = await api.save(kind, selected.id, payload as Record<string, unknown>)
      if (!saved) return
      const trimmed = name.trim()
      if (trimmed && trimmed !== profileName(selected)) {
        await api.rename(kind, selected.id, trimmed)
      }
      useUiStore
        .getState()
        .setStatus(
          upgraded
            ? msg('stylePanel.upgradedLegacy', { name: trimmed }, 'workspace')
            : msg('profiles.saved', { name: trimmed }, 'dialogs'),
          'done',
        )
    })

  const remove = () =>
    withBusy(async () => {
      if (!selected || selected.read_only) return
      const ok = await askConfirm({
        title: msg('profiles.deleteTitle', { name: profileName(selected) }, 'dialogs'),
        body: msg('profiles.deleteBody', undefined, 'dialogs'),
        confirmLabel: msg('actions.delete', undefined, 'common'),
        danger: true,
      })
      if (!ok) return
      if (await useProfileStore.getState().remove(kind, selected.id)) setSelectedId(null)
    })

  const restore = () =>
    withBusy(async () => {
      if (!selected || selected.read_only) return
      const ok = await askConfirm({
        title: msg('profiles.restoreTitle', { name: profileName(selected) }, 'dialogs'),
        body: msg('profiles.restoreBody', undefined, 'dialogs'),
        confirmLabel: msg('profiles.restoreConfirm', undefined, 'dialogs'),
      })
      if (ok) await useProfileStore.getState().restoreDefaults(kind, selected.id)
    })

  const exportOne = () =>
    withBusy(async () => {
      if (!selected) return
      const text = await useProfileStore.getState().exportOne(kind, selected.id)
      if (!text) return
      // 与「导出诊断包」同一条路径（`DiagnosticsSettings` 的 `downloadDiagnostics`）：
      // 浏览器里能给的只有"下载一个文件"，桌面端也走这条。
      const blob = new Blob([text], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      try {
        const a = document.createElement('a')
        a.href = url
        a.download = `${selected.id}.tavotto-profile.json`
        a.click()
      } finally {
        // 不撤销就是一条挂到刷新为止的引用
        URL.revokeObjectURL(url)
      }
    })

  const importOne = async (file: File) => {
    // 导入成功会选中导进来的那份：草稿没存就先问（问在选完文件之后——在打开文件
    // 选择器之前 await 会丢掉用户手势，选择器在 WebView 里弹不出来）
    if (!(await leaveDraft())) return
    await withBusy(async () => {
      const text = await file.text()
      const rec = await useProfileStore.getState().importOne(kind, text)
      if (rec) setSelectedId(rec.id)
    })
  }

  /* -------------------- 与当前项目 / 当前图的两个明确出口 ------------------ */
  const doc = useDocumentStore((s) => s.doc)
  const commit = useDocumentStore((s) => s.commit)

  const asCatalogEntry = (r: ProfileRecord): SpecCatalogEntry => ({
    id: r.id,
    display_name: r.display_name,
    name_key: r.name_key,
    version: r.version,
    built_in: r.built_in,
    data: r.data,
  })

  /** 「为当前项目选择规范」：写一条带快照的绑定进文档（可撤销、正确 dirty）。 */
  const useForProject = async () => {
    if (!selected || kind !== 'spec') return
    // 按期刊检查时换成库里的另一份 = 期刊绑定整套放下（`journalCarry`）：同一次 commit，撤销即回到期刊，不先问
    commit(msg('history.setPublicationProfile', undefined, 'workspace'), (d) => {
      d.profile = bindingFor(asCatalogEntry(selected), {
        ...journalCarry(doc.profile, selected.id),
        // 跟随的表态跟着项目走：换一套规范不该把它悄悄关掉
        follow: doc.profile?.follow,
      })
    })
    useUiStore
      .getState()
      .setStatus(msg('profiles.usedForProject', { name: profileName(selected) }, 'dialogs'), 'done')
  }

  /**
   * 「跟随这套规范的更新」。默认**不跟随**（项目结果稳定，ADR 0029）；
   * 打开它等于用户明确说"以后别问我，直接按最新的算"——所以它同样是一次
   * 文档修改（可撤销、正确 dirty），而不是一个本机偏好。
   */
  const setFollow = (on: boolean) => {
    // 跟随的是项目**显式绑定**的那一份（在「正在使用」组里），不是库里此刻正浏览的那一条
    const target = doc.profile?.id ? records.find((r) => r.id === doc.profile?.id) : undefined
    if (!target || kind !== 'spec') return
    commit(msg('history.setPublicationProfile', undefined, 'workspace'), (d) => {
      d.profile = bindingFor(asCatalogEntry(target), {
        ...journalCarry(doc.profile, target.id),
        follow: on,
      })
    })
  }

  /**
   * 「用于当前画布」：当前画布**跟随**这套样式（ADR 0081：应用 = 绑定，唯一实现是
   * `styleBinding.bindCanvasStyle`，左栏样式面板底部的选择器调的是同一个函数）。
   * 绑完关掉设置、打开左栏样式面板——对齐的结果在画布上，看得见才知道改了什么。
   */
  const useForCanvas = () => {
    if (kind !== 'style' || !selected || changed) return
    bindCanvasStyle(selected.id)
    useUiStore.getState().openStylePanel()
  }

  const boundId = doc.profile?.id
  /** 期刊入口开关（`lib/journalUi`）：关着时设置页与此 PR 之前一样 */
  const journalOn = journalCatalogUi()

  /**
   * 规范页顶部那一行：本项目按哪套检查、用的是快照还是全局。判据只有
   * `lib/specBinding.resolveCheckSpec` 一份（导出面板用的同一个）。
   */
  const specCatalog = useMemo<SpecCatalogEntry[]>(
    () => (kind === 'spec' ? records.map(asCatalogEntry) : []),
    [kind, records], // eslint-disable-line react-hooks/exhaustive-deps
  )
  const resolved = useMemo(
    () => (kind === 'spec' ? resolveCheckSpec(doc.profile, specCatalog) : null),
    [kind, doc.profile, specCatalog],
  )
  const boundRecord = boundId ? records.find((r) => r.id === boundId) : undefined
  const syncToGlobal = () => {
    if (!boundRecord) return
    commit(msg('history.setPublicationProfile', undefined, 'workspace'), (d) => {
      d.profile = bindingFor(asCatalogEntry(boundRecord), {
        ...journalCarry(doc.profile, boundRecord.id),
        follow: doc.profile?.follow,
      })
    })
  }

  /**
   * 读屏与视觉都只有一个主动作（Design Constitution 第五节）：规范页里「本项目用
   * 这套规范」在选中那条还没被项目采用时是主动作；样式页 / 已采用的规范页里，
   * 只读那份的主动作是「复制一份再修改」，可编辑那份的是「保存」。
   *
   * **「在用」的判据是实际在用的那份，不是显式绑定**（全面打磨 D03）：文档里没指定过
   * 任何规范时检查走内置默认，那也是「在用」——此前 `boundId === selected.id` 把这种
   * 回退读成「没在用」，于是同一页顶部写着「当前项目使用 · 默认规范」，下面的身份行
   * 却给「默认规范」摆着一颗「本项目用这套规范」。判据只有 `resolveCheckSpec` 一份，
   * 导出面板与这里量的是同一个。
   */
  const inUseId = resolved?.profileId ?? null
  const bound = kind === 'spec' && !!selected && inUseId === selected.id
  /** 「在用」是回退来的（文档里一条绑定都没有）：固化成显式绑定还是一件真事 */
  const inUseByFallback = bound && !boundId

  /** 放弃这份草稿：回到库里存着的那一版（吸底保存条上的「放弃修改」） */
  const discard = () => {
    if (!selected) return
    setDraft(structuredClone(selected.data))
    setName(profileName(selected))
  }

  return (
    <>
      {/* 规范页「正在使用」组：本项目按哪套检查 + 四个关键数 + 跟随更新 + 全部规则（折叠行）。
          项目里存的是**绑定 + 规则全文快照**（ADR 0029）。检查用的就是这几个数，
          全局清单里的同名规范改了也不影响它——这层关系在这里摊开，别让用户去
          导出面板里猜（审计 T41）。解析只有 `resolveCheckSpec` 一份判据。
          「跟随更新」此前在页面最底下、而且只在库里正浏览着那一份时才出现（2026-10-07 设计审计 §9.1）：
          它是项目绑定的一个属性，与「在用哪一份」放在一起。 */}
      {resolved && (
        <FormSection title={st('binding.current')} data-spec-binding data-settings-anchor="spec.inUse">
          <FieldGroup>
            {/* 按期刊选的绑定：底是不列出的中性底，名字就是下面「期刊」那一行，不再另起一行说 id */}
            {!(journalOn && doc.profile?.journalRef) && (
              <SettingRow
                label={
                  boundRecord
                    ? profileName(boundRecord)
                    : resolved.source === 'builtin'
                      ? st('binding.builtinDefault')
                      : (boundId ?? '')
                }
                status={
                  <>
                    {/* 内置默认：名字「通用可读性」已说明一切，不再写「没有指定过，按内置默认检查」（2026-12-17 维护者） */}
                    {resolved.source !== 'builtin' && st(`binding.source.${resolved.source}`)}
                    {resolved.globalMissing && <span className="block">{st('binding.globalMissing')}</span>}
                    {resolved.updateAvailable && <span className="block">{st('binding.updateAvailable')}</span>}
                  </>
                }
              >
                {resolved.updateAvailable && (
                  <Button variant="secondary" size="sm" onClick={syncToGlobal}>
                    {st('binding.sync')}
                  </Button>
                )}
              </SettingRow>
            )}
            {journalOn && (
              <SettingRow label={translate('journal.title', { ns: 'dialogs' })} controlId="journal-picker" data-settings-anchor="spec.journal">
                <JournalPicker />
              </SettingRow>
            )}
            {journalOn && doc.profile?.journalRef && <JournalSourceIdentityWarning />}
            {journalOn && doc.profile?.journalRef && <JournalJperStageWarning />}
            {journalOn && doc.profile?.journalRef && <JournalLeukosScopeWarning />}
            {journalOn && doc.profile?.journalRef && <JournalNanophotonicsWarning />}
            {journalOn && doc.profile?.journalRef && (
              <DiagnosticDisclosure variant="row" data-journal-disclosure title={translate('journal.requirements', { ns: 'dialogs' })}>
                <JournalRequirements />
              </DiagnosticDisclosure>
            )}
            <div>
              <KeyRules
                profile={resolved.profile as unknown as Record<string, unknown>}
                journalSources={journalOn && doc.profile?.journalRef ? (doc.profile.journalSources ?? {}) : undefined}
              />
            </div>
            {boundRecord && (
              <SettingRow label={st('follow')} controlId="profile-follow" data-settings-anchor="spec.follow">
                <Toggle
                  id="profile-follow"
                  checked={doc.profile?.follow === true}
                  onChange={setFollow}
                  aria-label={st('follow')}
                />
              </SettingRow>
            )}
            {/* 按期刊检查时全部规则就在下面的「按期刊」条目里（每项说清期刊写没写），这里不再摆第二份 */}
            {!journalRef && <DiagnosticDisclosure variant="row" title={st('snapshotTitle')}>
              {SPEC_FIELDS.map((f) => (
                <DiagnosticItem
                  key={f.path}
                  name={st(`field.${f.labelKey}`)}
                  value={formatValue(
                    readPath(resolved.profile as unknown as Record<string, unknown>, f.path),
                    f.unit,
                  )}
                />
              ))}
            </DiagnosticDisclosure>}
          </FieldGroup>
        </FormSection>
      )}

      {/* 库：**一个 Select**（约 260px）+ 行尾 ⋯（2026-10-07 设计审计 §9.1）。此前两到四份是分段、再多换 Select——
          加一份配置，控件就换一种、宽度也跟着跳。新建 / 复制 / 导入 / 导出 / 恢复 / 删除收进 ⋯；本项目在用的
          那份在选项名后标出来。 */}
      <FormSection>
        <FieldGroup>
          <SettingRow
            label={st(`library.${kind}`)}
            layout="balanced"
            data-profile-library
            data-settings-anchor={`${kind}.library`}
          >
            {loaded && records.length === 0 ? (
              <span className="type-caption">{st('empty')}</span>
            ) : (
              <Select
                value={viewJournal ? JOURNAL_ENTRY : (selected?.id ?? '')}
                onChange={(id) => void select(id)}
                ariaLabel={st(`library.${kind}`)}
                title={selected ? profileTechnicalDetail(selected) : undefined}
                className="w-65 min-w-0 shrink"
                options={[
                  ...(journalRef
                    ? [{ value: JOURNAL_ENTRY, label: st('journalEntry', { name: journalRef.label }), hint: st('inUse') }]
                    : []),
                  ...records.map((r) => ({
                  value: r.id,
                  label: profileName(r),
                  // 「内置 / 本项目在用」只在展开的列表里写；收起时下面那一行已经说了
                  hint: [
                    r.built_in ? st('builtin') : null,
                    kind === 'spec' && inUseId === r.id ? st('inUse') : null,
                  ]
                    .filter(Boolean)
                    .join(' · '),
                  })),
                ]}
              />
            )}
            <Menu
              align="end"
              trigger={
                <IconButton label={st('more')} iconSize="sm">
                  <Ellipsis size={ICON_SIZE.sm} aria-hidden />
                </IconButton>
              }
            >
              <MenuItem icon={Plus} onSelect={() => void create()} disabled={!records.length}>
                {st('new')}
              </MenuItem>
              <MenuItem icon={Copy} onSelect={() => void duplicate()} disabled={!selected && !viewJournal}>
                {st('duplicate')}
              </MenuItem>
              <MenuItem icon={Download} onSelect={() => void exportOne()} disabled={!selected}>
                {st('export')}
              </MenuItem>
              <MenuItem icon={Upload} onSelect={() => fileRef.current?.click()}>
                {st('import')}
              </MenuItem>
              {/* 「恢复默认 / 删除」是这一份的低频动作（全面打磨 D04）。不可恢复的原因作为项的
                  第二行常驻——禁用项收不到指针事件，气泡不能是唯一的说明 */}
              {editable && (
                <>
                  <MenuSeparator />
                  <MenuItem
                    icon={RotateCcw}
                    disabled={!selected?.derived_from}
                    reason={selected?.derived_from ? undefined : st('restoreNeedsOrigin')}
                    onSelect={() => void restore()}
                  >
                    {st('restore')}
                  </MenuItem>
                  <MenuItem icon={Trash2} danger onSelect={() => void remove()}>
                    {st('delete')}
                  </MenuItem>
                </>
              )}
            </Menu>
            <input
              ref={fileRef}
              type="file"
              accept="application/json,.json"
              className="hidden"
              aria-hidden="true"
              tabIndex={-1}
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) void importOne(f)
              }}
            />
          </SettingRow>

          {/* 身份行：名字 + 来源 + **这一份唯一的主动作**（2026-09-15 打磨批次 B，L3；全面打磨 D04）。
              只读那份：「这份改不了、想改按这里」是**状态 + 动作**——只读这个事实是徽标，「复制出来的那份
              可以编辑」是就在旁边的按钮。可编辑那份的「保存」在吸底保存条上（改了才出现）。 */}
          {selected && (
            <div
              data-profile-identity
              // 只读那一档的锚点照旧（用例认它，不认某一句话）
              data-profile-readonly={editable ? undefined : ''}
              className="flex min-h-7 flex-wrap items-center gap-x-3 gap-y-2"
            >
              {editable ? (
                <TextInput
                  id="profile-name"
                  className="w-56"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  aria-label={st('name')}
                />
              ) : (
                <>
                  <span className="min-w-0 truncate text-base font-medium text-ink">{name}</span>
                  <span className="shrink-0 text-sm text-ink-3" data-profile-readonly>
                    {selected.built_in ? st('readOnlyBuiltinBadge') : st('readOnlyBadge')}
                  </span>
                </>
              )}
              {/* 动作簇自己也折行：极窄（~350 CSS px）时「在用」+ 两颗按钮比组还宽，不折就越出组右缘被裁掉（Codex #828 P2 同族） */}
              <span className="ml-auto flex max-w-full flex-wrap items-center justify-end gap-1.5">
                {kind === 'spec' &&
                  (bound ? (
                    <>
                      <StatusPill tone="ok" dot>
                        {st('inUse')}
                      </StatusPill>
                      {/* 在用是**回退**来的（文档里一条绑定都没有）：把这一刻固定下来仍是
                          一件真事，但它不叫「用这套」——那句话读起来像现在没在用（D03） */}
                      {inUseByFallback && (
                        <Button variant="ghost" size="sm" onClick={useForProject}>
                          {st('pinAsProject')}
                        </Button>
                      )}
                    </>
                  ) : (
                    <Button variant="secondary" size="sm" onClick={useForProject}>
                      {st('useForProject')}
                    </Button>
                  ))}
                {kind === 'style' && (
                  <Button
                    variant="secondary"
                    size="sm"
                    // 草稿没存：绑定用的是库里存着的那一版，而这颗钮会直接关掉设置（不经
                    // 外壳的放弃确认）——先存再用（Codex #547）。判的是 `changed`（空名字的
                    // 草稿也算）。原因写在 title 里，不是一颗按了没反应的钮
                    disabled={changed}
                    title={changed ? st('useForCanvasSaveFirst') : undefined}
                    onClick={useForCanvas}
                  >
                    {st('useForCanvas')}
                  </Button>
                )}
                {!editable && (
                  <Button variant="ghost" size="sm" onClick={duplicate} loading={busy} data-profile-duplicate>
                    <Copy size={ICON_SIZE.sm} aria-hidden />
                    {st('duplicateToEdit')}
                  </Button>
                )}
              </span>
            </div>
          )}
          {/* 「按期刊」条目的身份行：只读、在用；唯一的动作是从它复制出一份可改的自定义规范 */}
          {viewJournal && journalRef && (
            <div data-profile-identity data-profile-journal className="flex min-h-7 flex-wrap items-center gap-x-3 gap-y-2">
              <span className="min-w-0 truncate text-base font-medium text-ink">{journalRef.label}</span>
              <span className="shrink-0 text-sm text-ink-3">{st('journalBadge')}</span>
              <span className="ml-auto flex max-w-full flex-wrap items-center justify-end gap-1.5">
                <StatusPill tone="ok" dot>
                  {st('inUse')}
                </StatusPill>
                <Button variant="ghost" size="sm" onClick={duplicate} loading={busy} data-profile-duplicate>
                  <Copy size={ICON_SIZE.sm} aria-hidden />
                  {st('duplicateToEdit')}
                </Button>
              </span>
            </div>
          )}
        </FieldGroup>
      </FormSection>

      {/* 编辑区（Style 与 Spec 各是各的一套字段） */}
      {viewJournal && resolved ? (
        /* 按期刊：本项目实际在用的值，每项说清期刊写没写；期刊有自己的栏位表时单 / 双栏两行并成一行「栏宽」 */
        grouped.map(({ group, fields: groupFields }) => {
          const profile = resolved.profile as unknown as Record<string, unknown>
          const sources = doc.profile?.journalSources ?? {}
          const cols = derivePageColumns(profile as never)
          const ownColumns = Array.isArray(profile.page_columns) && profile.page_columns.length > 0 && cols.length > 0
          return (
            <ProfileFieldGroup key={group} group={group}>
              {groupFields.map((f) => {
                if (ownColumns && f.path === 'widths_mm.double') return null
                if (ownColumns && f.path === 'widths_mm.single') {
                  return (
                    <SettingValueRow
                      key="columns"
                      data-journal-field="page_columns"
                      label={st('field.columns')}
                      value={`${cols.map((c) => c.width_mm).join(' / ')} mm`}
                    />
                  )
                }
                return (
                  <SettingValueRow
                    key={f.path}
                    data-journal-field={f.path}
                    label={st(`field.${f.labelKey}`)}
                    value={journalFieldValue(f, profile, sources)}
                  />
                )
              })}
            </ProfileFieldGroup>
          )
        }).concat(
          // 从期刊条目复制 / 导入失败（如自定义规范满了）：原因照样摆出来，不只在普通条目的分支里（Codex #1849 P2）
          error ? [<Notice key="journal-error" tone="danger">{conflict ? st('conflict', { name: profileName(conflict) }) : error.message}</Notice>] : [],
        )
      ) : !selected ? (
        /* 一条都没有时不摆一整套禁用的输入框，只给出口（审计 T42）。
           入口是**导入**不是「新建」：新建等于从选中的那条复制一份，清单空着
           的时候它没有可复制的来源，摆上去就是一颗按了没反应的按钮。
           还没加载完时什么都不画——那不是空，是"还不知道"。 */
        loaded && (
          <EmptyState
            art="sheet"
            title={st('empty')}
            action={{ label: st('import'), onClick: () => fileRef.current?.click() }}
          />
        )
      ) : (
        <>
          {/* 样式页先看图（审计 T42）：字号 / 线宽 / 边框 / 字体族按**当前草稿**现算，
              所以「把刻度字号调到 7」当场看得见。纯几何、不跑引擎。图坐在一张 plain 卡里（只要圆角、不要面） */}
          {kind === 'style' && (
            <FormSection title={st('previewTitle')} data-settings-anchor="style.preview">
              <Card appearance="plain" padding="none">
                <StyleSamplePreview data={draft} />
              </Card>
            </FormSection>
          )}

          {kind === 'style' && draft && (
            <StyleProfileFields
              draft={draft}
              editable={editable}
              onChange={(update) => setDraft((d) => (d ? update(d) : d))}
            />
          )}
          {grouped.map(({ group, fields: groupFields }) => (
            <ProfileFieldGroup key={group} group={group}>
              {groupFields.map((f) => {
                // 带期刊自有栏位的规范（从期刊复制来的）：单 / 双栏两格换成逐栏一行，改的是栏位本身（Codex #1849 P2）
                const cols = draftColumns(draft)
                if (cols && f.path === 'widths_mm.double') return null
                if (cols && f.path === 'widths_mm.single') {
                  return cols.map((c, i) =>
                    editable ? (
                      <SettingRow key={`col-${c.id}`} label={columnLabel(c)} density="compact" data-profile-column={c.id}>
                        <NumberField
                          value={c.width_mm}
                          min={10}
                          max={1000}
                          step={1}
                          precision={0}
                          unit="mm"
                          fill
                          ariaLabel={columnLabel(c)}
                          className="w-28"
                          onChange={(v) => setDraft((d) => (d ? withColumnWidth(d, i, v) : d))}
                        />
                      </SettingRow>
                    ) : (
                      <SettingValueRow key={`col-${c.id}`} label={columnLabel(c)} value={formatValue(c.width_mm, 'mm')} />
                    ),
                  )
                }
                const raw = readPath(draft ?? {}, f.path)
                const set = typeof raw === 'number' && Number.isFinite(raw)
                // 写着但控件认不出（导入的 `"12pt"`）：照原值显示、能清，不说成「未设置」
                const present = raw !== undefined
                if (!editable) {
                  return (
                    <SettingValueRow
                      key={f.path}
                      label={st(`field.${f.labelKey}`)}
                      value={formatValue(raw, f.unit)}
                    />
                  )
                }
                return (
                  <SettingRow key={f.path} label={st(`field.${f.labelKey}`)} density="compact">
                    {/* **「这份配置没管这一项」是独立一档**，不是"等于某个数"。
                        `mixed` 让输入框留空而不是谎报一个值；旁边的 × 是回到
                        那一档的唯一出口（否则设过一次就再也撤不回来）。 */}
                    <NumberField
                      value={set ? (raw as number) : f.min}
                      mixed={!set}
                      mixedPlaceholder={present && !set ? rawValueText(raw) : st('unset')}
                      onClear={present ? () => setDraft((d) => (d ? clearPath(d, f.path) : d)) : undefined}
                      min={f.min}
                      max={f.max}
                      step={f.step}
                      precision={f.step < 1 ? 2 : 0}
                      unit={f.unit}
                      fill
                      ariaLabel={st(`field.${f.labelKey}`)}
                      className="w-28"
                      onChange={(v) => setDraft((d) => (d ? writePath(d, f.path, v) : d))}
                    />
                    {present && (
                      <IconButton
                        iconSize="sm"
                        label={st('clearField', { field: st(`field.${f.labelKey}`) })}
                        onClick={() => setDraft((d) => (d ? clearPath(d, f.path) : d))}
                      >
                        <X size={ICON_SIZE.sm} aria-hidden className="text-ink-3" />
                      </IconButton>
                    )}
                  </SettingRow>
                )
              })}
            </ProfileFieldGroup>
          ))}

          <FieldGroup>
            {!!selected.warnings.length && (
              <GroupNotice tone="neutral">
                <ul className="flex flex-col gap-0.5">
                  {selected.warnings.map((w) => (
                    <li key={w}>{profileWarningText(w)}</li>
                  ))}
                </ul>
              </GroupNotice>
            )}
            {/* 内部 id / 版本 / 修订号只在这里出现（profileText.ts 的纪律） */}
            <DiagnosticDisclosure variant="row" title={st('details')}>
              <DiagnosticItem name={st('detail.id')} value={selected.id} />
              <DiagnosticItem name={st('detail.version')} value={selected.version || '—'} />
              <DiagnosticItem name={st('detail.revision')} value={String(selected.revision)} />
              <DiagnosticItem name={st('detail.origin')} value={profileOriginLabel(selected)} />
            </DiagnosticDisclosure>
          </FieldGroup>

          {/* 只读那份没有保存条：错误落在编辑区末尾 */}
          {!editable && conflict && <Notice tone="danger">{st('conflict', { name: profileName(conflict) })}</Notice>}
          {!editable && error && !conflict && <Notice tone="danger">{error.message}</Notice>}

          {/* 吸底保存条（2026-10-07 设计审计 §9.1 P0）：可编辑那份常驻、钉在内容区底边——字段清单再长，
              「放弃 / 保存」与保存失败的原因都在眼前（此前保存键在身份行、错误在页尾，隔着一整屏）。
              没改过时两颗钮停用、不写「有未保存的修改」；常驻而不是改了才冒出来：第一次改动时页面不跳。
              切分区 / 关设置时外壳另有一道放弃确认 + 导航蓝点（`onDirtyChange`）。 */}
          {/* 负边距与 -bottom-6 抵掉内容区的 py-6：吸底位置按内边距之内算，写 0 时条下面还会露出一截字段 */}
          {editable && (
            <div
              data-profile-savebar
              className="sticky -bottom-6 z-sticky -mb-6 flex flex-col gap-2 border-t border-border bg-surface pb-4 pt-3"
            >
              {conflict && <Notice tone="danger">{st('conflict', { name: profileName(conflict) })}</Notice>}
              {error && !conflict && <Notice tone="danger">{error.message}</Notice>}
              <div className="flex items-center justify-end gap-2">
                <span className="type-caption mr-auto">
                  {changed ? translate('draftGuard.unsaved', { ns: 'dialogs' }) : null}
                </span>
                <Button variant="secondary" size="lg" data-profile-discard disabled={busy || !changed} onClick={discard}>
                  {translate('draftGuard.discard', { ns: 'dialogs' })}
                </Button>
                <Button variant="primary" size="lg" data-profile-save disabled={!dirty} loading={busy} onClick={save}>
                  {st('save')}
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </>
  )
}
