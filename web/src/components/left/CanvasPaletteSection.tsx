import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { PALETTES, paletteSource, type CatalogPalette } from '@/lib/palette/catalog'
import { canvasSlots, type ColorGroup } from '@/lib/palette/colorKeys'
import { contrastRatio, VISIONS, type Vision } from '@/lib/palette/cvd'
import { colorForSlot, evaluate, rankPalettes, type RankedPalette } from '@/lib/palette/rank'
import { schemeOfTable, userPalettesOf, userScheme } from '@/lib/palette/userPalettes'
import { currentGroupColors, currentSeriesColors } from '@/lib/palette/currentColors'
import { cn } from '@/lib/utils'
import { useDocumentStore } from '@/store/documentStore'
import {
  applyPaletteScheme,
  canvasPaletteState,
  mergePaletteGroups,
  planPaletteSchemePreview,
  setPaletteGroupNeutral,
  type PaletteApplyResult,
} from '@/store/paletteActions'
import { usePaletteLibrary, type PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { useProfileStore } from '@/store/profileStore'
import { structuralPanelManifest, useRenderStore } from '@/store/renderStore'
import {
  clearPalettePreview,
  holdPalettePreview,
  showPalettePreview,
} from '@/store/palettePreviewStore'
import { useCvdPreviewStore } from '@/store/cvdPreviewStore'
import { Badge } from '../ui/Badge'
import { Button, IconButton } from '../ui/Button'
import { Popover } from '../ui/Popover'
import { Tip } from '../ui/Tooltip'
import { Check, Copy } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Section } from '../ui/Field'
import { Select, type SelectOption } from '../ui/Select'
import { SearchSelect } from '../ui/SearchSelect'
import { displayLabel } from '../inspector/roles/mathtext'
import { PaletteLibraryActions } from '../palette/PaletteLibraryActions'

const pp = (key: string, values?: Record<string, unknown>) =>
  translate(`palettePanel.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 色觉名写成字面量表：模板拼出来的键死键门禁看不见 */
const VISION_LABEL: Record<Vision, () => string> = {
  normal: () => pp('visionNormal'),
  protanomaly: () => pp('visionProtanomaly'),
  deuteranomaly: () => pp('visionDeuteranomaly'),
  tritanomaly: () => pp('visionTritanomaly'),
}

/** 一套方案对这几组的结论：一句话 */
function verdictText(r: RankedPalette, groups: readonly ColorGroup[]): string {
  if (r.tooFew) return pp('verdictTooFew', { colors: r.palette.colors.length, count: groups.length })
  if (!r.closest) return pp('verdictSingle')
  const de = Math.round(r.closest.deltaE)
  if (r.fits) return pp('verdictFits', { de })
  return pp('verdictClash', {
    vision: VISION_LABEL[r.closest.vision](),
    a: displayLabel(groups[r.closest.i]?.name ?? '') || pp('unnamed'),
    b: displayLabel(groups[r.closest.j]?.name ?? '') || pp('unnamed'),
    de,
  })
}

/** 方案的色条：一排紧挨着的色块，外面一圈细边（与样式小样张同一种「样本」语气） */
function Swatches({ colors, max = 6 }: { colors: readonly string[]; max?: number }) {
  return (
    <span
      aria-hidden
      data-palette-swatches
      className="flex h-3.5 shrink-0 overflow-hidden rounded-xs inset-ring inset-ring-border"
    >
      {colors.slice(0, max).map((c, i) => (
        <span key={i} className="w-3 shrink-0" style={{ background: c }} />
      ))}
    </span>
  )
}

/**
 * 一组的颜色：还没选方案时是它**此刻在图上的真实颜色**，几张图里用了不同颜色就叠成几颗（正是要统一的那几组）；
 * 选了方案是方案给它的颜色。读不出颜色 / 超出色数是一圈虚线。
 */
function GroupDots({ colors, copied, onCopy }: {
  colors: readonly string[]
  copied: string | null
  onCopy: (value: string) => void
}) {
  const value = colors.join(', ')
  const first = colors[0]
  const isCopied = !!first && copied === value
  const dots = (
    <span aria-hidden data-palette-dot className="flex w-5 shrink-0 items-center -space-x-1">
      {colors.length ? (
        colors.slice(0, 3).map((c, i) => (
          <span
            key={c}
            className={cn('size-3 shrink-0 rounded-full inset-ring inset-ring-border-strong transition-transform', i === 0 && isCopied && 'scale-125')}
            style={{ background: c }}
          />
        ))
      ) : (
        <span className="size-3 shrink-0 rounded-full border border-dashed border-ink-faint" />
      )}
    </span>
  )
  if (!first) return dots
  return (
    <Tip label={pp('copyColorHint', { color: value })} tone="light">
      <button
        type="button"
        data-palette-copy-dot
        aria-label={pp('copyColor', { color: value })}
        className="group/dot relative inline-flex h-5 w-5 shrink-0 items-center rounded-full"
        onClick={() => onCopy(value)}
      >
        <span
          aria-hidden
          className="pointer-events-none absolute left-0 top-1/2 size-3 -translate-y-1/2 rounded-full opacity-0 transition-opacity group-hover/dot:opacity-100 group-focus-visible/dot:opacity-100"
          style={{ boxShadow: `0 0 0 3px color-mix(in srgb, ${first} 30%, transparent)` }}
        />
        {dots}
        {isCopied && (
          <span aria-hidden data-palette-copy-dot-check className="pointer-events-none absolute left-0 top-1/2 grid size-3 -translate-y-1/2 place-items-center">
            <Check className={contrastRatio(first) < 4.5 ? 'text-paper-ink' : 'text-paper'} size={ICON_SIZE.xs} />
          </span>
        )}
      </button>
    </Tip>
  )
}

export function SchemeLabel({ palette, withSource = false }: { palette: CatalogPalette; withSource?: boolean }) {
  const src = withSource ? paletteSource(palette.source)?.name : null
  return (
    <span data-palette-option={palette.id} title={src ?? undefined} className="flex min-w-0 flex-1 items-center gap-2">
      <Swatches colors={palette.colors} />
      <span data-palette-name className="min-w-16 truncate">{palette.name}</span>
      {palette.styleOf && <Badge data-palette-style-of>{pp('styleBadge')}</Badge>}
    </span>
  )
}

/** 结论一行：前面一颗状态点（分得开 = 绿、撞色 / 色数不够 = 黄），字用说明色，不整句染色 */
function Verdict({ r, groups }: { r: RankedPalette; groups: readonly ColorGroup[] }) {
  const ok = r.fits || (!r.tooFew && !r.closest)
  return (
    <p data-palette-verdict className="type-caption flex items-start gap-1.5">
      <span aria-hidden className={cn('mt-1.5 size-1.5 shrink-0 rounded-full', ok ? 'bg-ok' : 'bg-warn')} />
      <span
        className={cn('min-w-0', !ok && 'text-ink-2')}
        title={r.fits && r.closest ? pp('verdictFitsDetail', { de: Math.round(r.closest.deltaE) }) : undefined}
      >
        {verdictText(r, groups)}
      </span>
    </p>
  )
}

/** 当前配色：一条色带 + 名字。一张画布只有一套，所以面板上只出现这一条；其它方案点开才看得到 */
function CurrentPalette({ colors, name }: { colors: readonly string[]; name: string }) {
  return (
    <span data-palette-current className="flex min-w-0 items-center gap-2.5">
      <span
        aria-hidden
        className="relative flex h-5 w-28 shrink-0 overflow-hidden rounded-sm after:absolute after:inset-0 after:rounded-sm after:inset-ring after:inset-ring-border"
      >
        {colors.slice(0, 7).map((c, i) => (
          <span key={i} className="flex-1" style={{ background: c }} />
        ))}
      </span>
      <span className="min-w-0 truncate font-medium text-ink">{name}</span>
    </span>
  )
}

function copyPaletteValue(value: string): Promise<boolean> {
  return Promise.resolve().then(() => navigator.clipboard.writeText(value)).then(() => true, () => false)
}

function PaletteCopyPopover({ colors, copied, onCopy }: { colors: readonly string[]; copied: string | null; onCopy: (value: string) => void }) {
  const all = colors.join(', ')
  return (
    <Popover
      width={136}
      className="max-h-[var(--radix-popover-content-available-height)] overflow-y-auto"
      ariaLabel={pp('copyPalette')}
      trigger={<IconButton data-palette-copy-trigger className="shrink-0" iconSize="sm" label={pp('copyPalette')}><Copy size={ICON_SIZE.sm} /></IconButton>}
    >
      <div data-palette-copy-popover className="flex flex-col gap-0.5">
        {colors.map((color, index) => (
          <Button data-palette-copy-color={color} key={`${color}-${index}`} size="sm" variant="ghost" className="w-full justify-start gap-2 px-1.5 font-mono text-xs" aria-label={pp('copyColor', { color })} onClick={() => onCopy(color)}>
            <span aria-hidden className="size-3 shrink-0 rounded-full inset-ring inset-ring-border" style={{ background: color }} />
            <span className="min-w-0 flex-1 text-left">{color}</span>
            {copied === color && <Check className="shrink-0" size={ICON_SIZE.sm} aria-hidden />}
          </Button>
        ))}
        <div className="my-1 border-t border-border" />
        <Button data-palette-copy-all size="sm" variant="ghost" className="w-full justify-start gap-2 px-1.5 text-xs" aria-label={pp('copyAll')} onClick={() => onCopy(all)}>
          {copied === all ? <Check size={ICON_SIZE.sm} aria-hidden /> : <Copy size={ICON_SIZE.sm} aria-hidden />}
          <span>{pp('copyAll')}</span>
        </Button>
      </div>
    </Popover>
  )
}

/**
 * 样式面板画布档里的「配色」一节（ADR 0210 方向 A）：当前配色 + 这张画布的组。
 *
 * - 面板上只有当前这一套（一张画布一套，2026-12-22 维护者：几套并排会被看成同时生效）；点开是带搜索的弹层：「适合这张画布」（过了硬约束、按最小色差排）在前，其余与期刊风格在「更多」；
 *   ↑↓ / 悬停只在画布上预览（不写文档），回车选用，Esc 关上什么都不变。
 * - 选用 = 一次 commit、一步撤销（`store/paletteActions`）。手改过颜色的系列不动，结果在下面说出来。
 * - 名字像对照组的只**建议**中性灰，点了才生效；同名不同身份的组只**建议**并入，点了才合。
 *
 * 入口由 `lib/paletteUi.ts` 的总开关控制（1.0 起打开），挂在 `CanvasStyleLayer` 里。
 */
export function CanvasPaletteSection() {
  useTranslation('workspace')
  const doc = useDocumentStore((s) => s.doc)
  const documentId = useDocumentStore((s) => s.documentId)
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const byKey = useRenderStore((s) => s.byKey)
  const latest = useRenderStore((s) => s.latest)
  const state = useMemo(() => canvasPaletteState(doc, { byKey, latest }), [doc, byKey, latest])
  // 色觉判定与排序看的槽：各组的槽，加上没有图例名的系列各图内分到的槽（它们与组同样要在同一张图里分得开）
  const slots = useMemo(() => canvasSlots(state.groups, state.unlabeled), [state.groups, state.unlabeled])
  const records = useProfileStore((s) => s.palettes)
  const canCreate = useProfileStore((s) => s.palettesReady)
  useEffect(() => {
    if (!useProfileStore.getState().loaded) void useProfileStore.getState().load()
  }, [])
  const scheme = useMemo(() => schemeOfTable(state.table), [state.table])
  // 自建的在前；文档带着快照、本机清单里没有的那一套（别人的文件、删掉了）也列着，否则当前方案在列表里找不到
  const mine = useMemo(() => {
    const own = userPalettesOf(records, 'categorical').map(userScheme)
    return scheme && !scheme.source && !own.some((p) => p.id === scheme.id) ? [scheme, ...own] : own
  }, [records, scheme])
  const ranked = useMemo(() => [...mine.map((p) => evaluate(p, slots)), ...rankPalettes(slots, PALETTES)], [mine, slots])
  const [active, setActive] = useState<string | null>(null)
  const [last, setLast] = useState<PaletteApplyResult | null>(null)
  const [copyFeedback, setCopyFeedback] = useState<{ value: string } | null>(null)
  const copyScope = useRef(0)
  const copied = copyFeedback?.value ?? null
  const vision = useCvdPreviewStore((s) => s.vision)
  const chosen = state.stored ? state.table.scheme : null
  const manifestOf = (panelId: string) => {
    const o = doc.objects.find((x) => x.id === panelId)
    return o?.type === 'panel' ? structuralPanelManifest({ byKey, latest }, o) : null
  }
  const colorsNow = currentGroupColors(state.groups, manifestOf)
  // 色带代表整张画布：没有图例名的系列不进组列表，但它们的颜色也在图上
  const originalColors = currentSeriesColors([...state.groups.flatMap((g) => g.series), ...state.unlabeled], manifestOf)

  const paletteColors = chosen && scheme ? scheme.colors : originalColors
  const groupColors = state.groups.map((g) => {
    const c = scheme && state.stored ? colorForSlot(g.slot, scheme) : null
    return state.stored ? (c ? [c] : []) : (colorsNow.get(g.key) ?? [])
  })
  const copyScopeKey = JSON.stringify([documentId, activeCanvasId, chosen, paletteColors, state.groups.map((g, i) => [g.key, groupColors[i]])])

  // 色觉预览只是「看一眼」：这一节不在了（关面板、换到单图档）就回到正常色觉，不留一张悄悄变了色的画布
  useEffect(() => () => useCvdPreviewStore.getState().setVision('normal'), [])
  // 弹层里 ↑↓ / 悬停到哪一套，画布上所有面板先换成那套颜色（只改显示，ADR 0210 §六）；关弹层 / Esc 还原
  useEffect(() => {
    if (active) showPalettePreview(planPaletteSchemePreview(active))
    else clearPalettePreview()
  }, [active])
  useEffect(() => () => clearPalettePreview(), [])
  // The original colors and the chosen scheme can both change while a clipboard write is pending.
  useEffect(() => {
    setCopyFeedback(null)
    return () => { copyScope.current += 1 }
  }, [copyScopeKey])
  useEffect(() => {
    if (!copyFeedback) return
    const timer = window.setTimeout(() => setCopyFeedback(null), 1500)
    return () => window.clearTimeout(timer)
  }, [copyFeedback])

  const copy = async (value: string) => {
    const scope = copyScope.current
    if (await copyPaletteValue(value) && scope === copyScope.current) setCopyFeedback({ value })
  }

  if (!state.groups.length && !state.unlabeled.length) return null

  const current = scheme ? evaluate(scheme, slots) : null
  const options: SelectOption<string>[] = ranked.map((r) => {
    const fit = r.fits && !r.palette.styleOf
    const src = paletteSource(r.palette.source)
    return {
      value: r.palette.id,
      label: <SchemeLabel palette={r.palette} withSource />,
      group: !r.palette.source ? pp('groupMine') : fit ? pp('groupFits') : pp('groupMore'),
      searchText: [r.palette.name, r.palette.styleOf, src?.name].filter(Boolean).join(' '),
    }
  })
  // 「适合」一组排前：rankPalettes 已经是过约束的在前，期刊风格从里面挪到「更多」
  const order = [pp('groupMine'), pp('groupFits'), pp('groupMore')]
  options.sort((a, b) => order.indexOf(a.group ?? '') - order.indexOf(b.group ?? ''))

  const pick = (id: string) => {
    // 同名不同写法的组默认分开上色、不先问（维护者 12-17 Desk 卡 c-a4f5b88434）：要并时点该组的「并入 X」，单独一步、可撤销
    const merges: { into: string; from: string }[] = []
    // 画布上正预览着的就是这一套（且没有顺手并组，颜色与预览一致）：写完让预览挂着等新图，不先闪回旧色
    const keep = id === active && !merges.length
    if (!keep) clearPalettePreview()
    setLast(applyPaletteScheme(id, merges))
    if (keep) holdPalettePreview()
  }

  const openLibrary = (view: PaletteLibraryRequest['view']) =>
    usePaletteLibrary.getState().show({
      use: 'categorical',
      view,
      seed: { colors: paletteColors },
      groups: [pp('groupFits'), pp('groupMore')].map((label) => ({
        label,
        items: options
          .filter((o) => o.group === label)
          .flatMap((o) => ranked.filter((r) => r.palette.id === o.value))
          .map((r) => ({ key: r.palette.id, name: r.palette.name, colors: r.palette.colors })),
      })),
      current: chosen ?? null,
      onPick: (p) => pick('revision' in p ? userScheme(p).id : p.key),
    })

  // 弹层底部只留键位提示与两颗小图标：它不随高亮项变，弹层高度固定，↑↓ 时列表不会跳（预览只在画布上看）
  const footer = (
    <div data-palette-footer className="mt-1 flex items-center gap-1 border-t border-border pt-1">
      <p className="type-meta min-w-0 flex-1 px-2 text-ink-3">{pp('keysHint')}</p>
      {canCreate && <PaletteLibraryActions onOpen={openLibrary} />}
    </div>
  )

  return (
    <Section
      title={pp('title')}
      data-palette-section
      action={
        // 色觉预览是「换副眼镜看一眼」，不是配色的一项设置：收在标题右侧
        <Select
          className="w-auto border-transparent bg-transparent pr-0 text-xs text-ink-2 shadow-none hover:text-ink"
          ariaLabel={pp('visionPreview')}
          title={pp('visionPreview')}
          value={vision}
          onChange={(v) => useCvdPreviewStore.getState().setVision(v as Vision)}
          options={VISIONS.map((v) => ({ value: v, label: VISION_LABEL[v]() }))}
        />
      }
    >
      {vision !== 'normal' && (
        <p data-palette-vision-hint className="type-caption mb-1.5">
          {pp('visionHint')}
        </p>
      )}
      {/* `data-palette-scheme`：方案下拉的稳定锚点（e2e 认它，不认可达名 / 译文） */}
      <div data-palette-scheme className="flex min-w-0 items-center gap-1">
        <SearchSelect
          className="h-auto min-w-0 flex-1 py-1.5 pl-1.5"
          ariaLabel={pp('scheme')}
          searchLabel={pp('search')}
          emptyLabel={pp('noMatch')}
          value={chosen ?? ''}
          triggerLabel={
            chosen && scheme ? (
              <CurrentPalette colors={scheme.colors} name={scheme.name} />
            ) : (
              // 还没统一过：色带就是图上现在的颜色
              <CurrentPalette colors={originalColors} name={pp('original')} />
            )
          }
          options={options}
          grouped
          width={{ min: 300 }}
          onActiveChange={setActive}
          footer={footer}
          onChange={(id) => void pick(id)}
        />
        {paletteColors.length > 0 && <PaletteCopyPopover colors={paletteColors} copied={copied} onCopy={copy} />}
      </div>
      {state.groups.length > 0 && (
        <ul data-palette-groups aria-label={pp('groups')} className="mt-1.5 flex flex-col">
          {state.groups.map((g, i) => (
            <GroupRow
              key={g.key}
              group={g}
              colors={groupColors[i]}
              mergeInto={state.merges.find((m) => m.from === g.key)}
              editable={state.stored}
              copied={copied}
              onCopy={copy}
            />
          ))}
        </ul>
      )}
      {state.stored && current && (
        <div className="mt-1.5">
          <Verdict r={current} groups={state.groups} />
        </div>
      )}
      <PaletteNotes
        pending={state.pendingPanels}
        raster={state.rasterPanels}
        unidentified={state.unidentifiedPanels}
        last={last}
      />
    </Section>
  )
}

function GroupRow({
  group,
  colors,
  mergeInto,
  editable,
  copied,
  onCopy,
}: {
  group: ColorGroup
  colors: readonly string[]
  mergeInto?: { into: string; from: string; name: string }
  editable: boolean
  copied: string | null
  onCopy: (value: string) => void
}) {
  const figures = new Set(group.series.map((s) => s.panelId)).size
  const neutral = group.slot === 'neutral'
  let action: { label: string; run: () => void } | null = null
  if (editable && mergeInto) {
    action = { label: pp('mergeInto', { name: displayLabel(mergeInto.name) }), run: () => mergePaletteGroups(mergeInto.into, mergeInto.from) }
  } else if (editable && group.suggestNeutral) {
    action = { label: pp('useNeutral'), run: () => setPaletteGroupNeutral(group.key, true) }
  } else if (editable && neutral) {
    action = { label: pp('dropNeutral'), run: () => setPaletteGroupNeutral(group.key, false) }
  }
  return (
    <li data-palette-group={group.key} className="group/row flex h-7 min-w-0 items-center gap-2">
      <GroupDots colors={colors} copied={copied} onCopy={onCopy} />
      <span className="min-w-0 truncate text-sm" title={displayLabel(group.name)}>
        {displayLabel(group.name) || <span className="text-ink-3">{pp('unnamed')}</span>}
      </span>
      {neutral && (
        <span data-palette-neutral className="shrink-0 text-xs text-ink-3">
          {pp('neutral')}
        </span>
      )}
      <span className="ml-auto flex shrink-0 items-center">
        {action ? (
          <Button
            size="sm"
            variant="ghost"
            data-palette-action={group.key}
            className="-mr-2 px-2 text-xs text-ink-2 hover:text-ink"
            title={pp('figures', { count: figures })}
            onClick={action.run}
          >
            {action.label}
          </Button>
        ) : figures > 1 ? (
          // 只在一张图里出现的不标：标了每行都一样，看不出哪几组跨图
          <span className="text-xs tabular-nums text-ink-3">{pp('figures', { count: figures })}</span>
        ) : null}
      </span>
    </li>
  )
}

function PaletteNotes({
  pending,
  raster,
  unidentified,
  last,
}: {
  pending: number
  raster: number
  unidentified: number
  last: PaletteApplyResult | null
}) {
  const lines = [
    pending > 0 ? pp('pending', { count: pending }) : null,
    raster > 0 ? pp('raster', { count: raster }) : null,
    unidentified > 0 ? pp('unidentified', { count: unidentified }) : null,
    last && last.skipped > 0 ? pp('skipped', { count: last.skipped }) : null,
    last && last.uncolored > 0 ? pp('uncolored', { count: last.uncolored }) : null,
  ].filter((x): x is string => !!x)
  if (!lines.length) return null
  return (
    <div data-palette-notes className="mt-1.5 flex flex-col gap-0.5">
      {lines.map((l) => (
        <p key={l} className="type-caption">
          {l}
        </p>
      ))}
    </div>
  )
}
