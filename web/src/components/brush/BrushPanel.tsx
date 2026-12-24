import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { PRO_NAME } from '@/lib/brand'
import type { Manifest } from '@/lib/api'
import { brushCatalogue, extractBrush, newBrushItemId, type BrushItem } from '@/lib/styleBrush'
import { readColorKeys } from '@/lib/palette/colorKeys'
import { cn } from '@/lib/utils'
import { enterElementEdit } from '@/store/actions'
import { applyBrushToAll, batchTargets, brushesOf, changeBrush, createBrush, figureName, flushBrush, outcomeText, removeBrush, STYLE_BRUSH_FEATURE, useBrushStore, type Brush } from '@/store/brushStore'
import { useDocumentStore } from '@/store/documentStore'
import { licenseHas, useLicenseStore } from '@/store/licenseStore'
import { useProfileStore } from '@/store/profileStore'
import { exactPanelManifest, useExactPanelManifest, usePanelRender, useRenderStore } from '@/store/renderStore'
import type { PanelObject } from '@/types/document'
import { roleName } from '../inspector/roles/registry'
import { useRichColorHost } from '../inspector/documentColors'
import { useCurrentFigure } from '../left/useProblemScope'
import { PremiumLock } from '../license/PremiumLock'
import { Button, IconButton } from '../ui/Button'
import { Card } from '../ui/Card'
import { ColorFieldContext } from '../ui/colorPalette'
import { ICON_SIZE } from '../ui/Icon'
import { ChevronRight, Ellipsis, Paintbrush, Pencil, Pipette, Trash2, X } from '../ui/icons'
import { TextInput } from '../ui/Input'
import { Menu, MenuItem } from '../ui/Menu'
import { BrushMap } from './BrushMap'
import { AddChips, br, BrushCard, cardName, cardsOf, defaultProps, roleRank } from './BrushCard'

const useStyleBrushUnlocked = () => useLicenseStore((s) => licenseHas(s.status, STYLE_BRUSH_FEATURE))

/** 「样式」面板的「样式刷」一档（ADR 0250）：从当前图吸取 → 命名保存 → 点图套用；每一项都能手动改 */
export function BrushPanel() {
  useTranslation('inspector')
  const records = useProfileStore((s) => s.brushes)
  const { drafts, editing, armed, batch, arm, cancel, edit } = useBrushStore()
  const brushes = brushesOf(records, drafts)
  const unlocked = useStyleBrushUnlocked()
  useEffect(() => {
    if (!useProfileStore.getState().loaded) void useProfileStore.getState().load()
  }, [])
  const current = brushes.find((b) => b.id === editing)
  if (current && unlocked) return <BrushEditor key={current.id} brush={current} />
  return (
    <div className="flex min-h-0 flex-1 flex-col px-3 pb-3" data-brush-panel>
      <PickButton />
      {/* 列表按内容高：结果那一句紧跟在最后一张卡下面，不沉到整栏最底 */}
      <ul className="-mx-1 mt-2 flex min-h-0 flex-col gap-2 overflow-y-auto px-1 py-0.5" role="list">
        {brushes.map((b) => {
          const on = armed?.id === b.id
          const running = batch?.brush === b.id
          return (
            <li key={b.id}>
              <Card padding="none" interactive={unlocked} selected={on || running} className="flex h-10 items-center gap-1 pr-1.5">
              <button
                type="button"
                data-brush={b.id}
                aria-pressed={on}
                disabled={!unlocked}
                title={unlocked ? br('useTip') : br('lockTip', { pro: PRO_NAME })}
                onClick={() => (on && !armed?.keep ? cancel() : arm(b.id))}
                onDoubleClick={() => arm(b.id, true)}
                className="flex h-full min-w-0 flex-1 items-center gap-2 rounded-lg pl-3 pr-1 text-left text-sm text-ink outline-none focus-visible:focus-ring disabled:text-ink-3"
              >
                <Paintbrush size={ICON_SIZE.sm} className={on ? 'text-ink' : 'text-ink-3'} />
                <span className={cn('min-w-0 flex-1 truncate', on && 'font-medium')} title={b.name}>{b.name}</span>
                <span className="shrink-0 text-xs text-ink-3">{br('items', { count: b.items.filter((i) => i.on).length })}</span>
              </button>
              {running ? (
                // 就在原来的「编辑」位置上，进行中与结束后都不跳
                <IconButton label={br('cancel')} shortcut="Esc" iconSize="sm" data-brush-stop onClick={cancel}>
                  <X size={ICON_SIZE.sm} />
                </IconButton>
              ) : unlocked ? (
                <IconButton label={br('edit')} iconSize="sm" data-brush-edit onClick={() => edit(b.id)}>
                  <Pencil size={ICON_SIZE.sm} />
                </IconButton>
              ) : (
                // Pro 到期后：已存的仍是用户自己的，可以删
                <IconButton label={br('delete')} iconSize="sm" onClick={() => void removeBrush(b.id)}>
                  <Trash2 size={ICON_SIZE.sm} />
                </IconButton>
              )}
              </Card>
            </li>
          )
        })}
      </ul>
      <BrushNote />
    </div>
  )
}

/** 从当前图吸取。图还没读出元素时，用户点了这里才读（不自动跑脚本），读到后接着吸取 */
function PickButton() {
  const { edit } = useBrushStore()
  const figure = useCurrentFigure()
  const panel = useDocumentStore((s) => {
    const o = figure.id ? s.doc.objects.find((x) => x.id === figure.id) : undefined
    return o?.type === 'panel' ? (o as PanelObject) : null
  })
  const manifest = useExactPanelManifest(panel)
  const failed = usePanelRender(panel)?.status === 'error'
  const [want, setWant] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const pick = async (p: PanelObject, m: Manifest) => {
    setWant(null)
    setBusy(true)
    const made = await createBrush(br('defaultName', { name: figureName(p) }), extractBrush(p, m, readColorKeys(useDocumentStore.getState().doc.colorKeys) ?? undefined).items)
    setBusy(false)
    if (made) edit(made.id)
  }
  const waiting = !!want && want === panel?.id && !failed
  useEffect(() => {
    if (waiting && panel && manifest) void pick(panel, manifest)
  })
  return (
    <PremiumLock feature={STYLE_BRUSH_FEATURE} side="bottom" soft full tip={br('lockTip', { pro: PRO_NAME })}>
      <Button
        variant="secondary"
        className="w-full"
        disabled={!panel || (!manifest && !panel.script)}
        disabledReason={!panel ? br('pickFirst') : !manifest && !panel.script ? br('unreadable') : undefined}
        loading={waiting || busy}
        data-brush-pick
        onClick={() => {
          if (!panel) return
          if (manifest) return void pick(panel, manifest)
          setWant(panel.id)
          enterElementEdit(panel.id, { leftTab: 'keep' })
        }}
      >
        <Pipette size={ICON_SIZE.sm} />
        <span className="truncate">{panel ? br('pick', { name: figureName(panel) }) : br('pickFirst')}</span>
      </Button>
    </PremiumLock>
  )
}

/** 面板底部的一句话：此刻该做什么，或刚才套用的结果。拿着样式刷时附两个去处：整张画布、整份排版 */
function BrushNote() {
  const { armed, waiting, batch, outcome, saveError } = useBrushStore()
  // 图数随文档变
  useDocumentStore((s) => s.doc.objects)
  useDocumentStore((s) => s.canvases)
  const idle = !!armed && !waiting.length && !batch && !saveError && !outcome
  const canvas = idle ? batchTargets('canvas').length : 0
  const layout = idle ? batchTargets('layout').length : 0
  // 只有一张图时点图即可；排版里别处没有图时两档是一回事
  const scopes = [
    ...(canvas > 1 ? [{ scope: 'canvas' as const, label: br('toCanvas'), count: canvas }] : []),
    ...(layout > canvas ? [{ scope: 'layout' as const, label: br('toLayout'), count: layout }] : []),
  ]
  const text =
    saveError ??
    (batch
      ? br(batch.phase === 'read' ? 'batchReading' : 'batchFitting', { n: Math.min(batch.done + 1, batch.total), total: batch.total })
      : waiting.length
        ? br('reading')
        : outcome
          ? outcomeText(outcome)
          : armed
            ? br(armed.keep ? 'armedKeep' : scopes.length ? 'armedOr' : 'armed')
            : null)
  // 批量的进度与结果画在缩略版面上，那句话只留给读屏
  const map = !saveError && !waiting.length ? (batch ?? (outcome?.kind === 'batch' ? outcome : null)) : null
  return (
    <div className="shrink-0 pt-2">
      <p role="status" className={map ? 'sr-only' : 'min-h-5 text-xs text-ink-2'} data-brush-note>{text}</p>
      {map && (
        <div className="-mx-1 -mt-1 max-h-60 overflow-y-auto px-1 py-0.5"><BrushMap marks={map.marks} documentId={map.documentId} label={text ?? ''} /></div>
      )}
      {scopes.length > 0 && !armed?.keep && (
        <div className="flex gap-2 pt-1">
          {scopes.map((x) => (
            <Button key={x.scope} variant="secondary" className="min-w-0 flex-1" data-brush-scope={x.scope} onClick={() => void applyBrushToAll(x.scope)}>
              <span className="truncate">{x.label}</span>
              <span className="shrink-0 text-ink-3">{br('figures', { count: x.count })}</span>
            </Button>
          ))}
        </div>
      )}
    </div>
  )
}

function useCanvasFigures() {
  const objects = useDocumentStore((s) => s.doc.objects)
  const byKey = useRenderStore((s) => s.byKey)
  return useMemo(
    () => objects.flatMap((o) => {
      const manifest = o.type === 'panel' ? exactPanelManifest({ byKey }, o) : null
      return o.type === 'panel' && manifest ? [{ panel: o, manifest }] : []
    }),
    [objects, byKey],
  )
}

function BrushEditor({ brush }: { brush: Brush }) {
  const { edit, arm, cancel, armed, batch } = useBrushStore()
  const colorHost = useRichColorHost()
  const figures = useCanvasFigures()
  const catalogue = useMemo(() => brushCatalogue(figures), [figures])
  const groups = cardsOf(brush.items)
  const cards = groups.filter((c) => c.items.some((i) => i.on))
  // 一次展开一张：其余收成一行（样张 + 名称 + 摘要），整套样式一眼看完
  const [open, setOpen] = useState<string | null>(cards.length <= 2 ? (cards[0]?.key ?? null) : null)
  const set = (items: BrushItem[]) => changeBrush({ ...brush, items })
  const on = armed?.id === brush.id || batch?.brush === brush.id
  // 离开编辑页（返回、换页签、关面板）时把草稿立刻存掉
  useEffect(() => () => void flushBrush(brush.id), [brush.id])
  const addCard = (role: string) => {
    const fields = catalogue.get(role) ?? []
    const want = defaultProps(role)
    const use = fields.filter((f) => want.includes(f.prop))
    set([...brush.items, ...(use.length ? use : fields.slice(0, 3)).map((f) => ({ id: newBrushItemId(), role, prop: f.prop, value: f.value, on: true }))])
    setOpen(role)
  }
  const absent = [
    ...groups.filter((c) => !cards.includes(c)).map((c) => ({
      key: c.key,
      role: c.role,
      label: cardName(c, brush.items),
      add: () => {
        set(brush.items.map((i) => (c.items.some((x) => x.id === i.id) ? { ...i, on: true } : i)))
        setOpen(c.key)
      },
    })),
    ...[...catalogue.keys()].filter((r) => !groups.some((c) => c.key === r)).map((r) => ({ key: r, role: r, label: roleName(r), add: () => addCard(r) })),
  ].sort((a, b) => roleRank(a.role) - roleRank(b.role))
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-brush-editor>
      <div className="flex shrink-0 items-center gap-1 px-3 pb-2">
        <IconButton label={br('back')} iconSize="sm" data-brush-back onClick={() => edit(null)}>
          <ChevronRight size={ICON_SIZE.sm} className="rotate-180" />
        </IconButton>
        <TextInput aria-label={br('name')} value={brush.name} onChange={(e) => changeBrush({ ...brush, name: e.target.value })} />
        {/* 删整套收进菜单：与卡片右上角「移除这一张」的垃圾桶上下相邻时容易点错 */}
        <Menu align="end" width={168} trigger={<IconButton label={br('more')} iconSize="sm" data-brush-more><Ellipsis size={ICON_SIZE.sm} /></IconButton>}>
          <MenuItem icon={Trash2} onSelect={() => void removeBrush(brush.id)}>{br('delete')}</MenuItem>
        </Menu>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-3 pb-2 pt-0.5">
        <ColorFieldContext.Provider value={colorHost}>
        {cards.map((c) => (
          <BrushCard
            key={c.key}
            card={c}
            all={brush.items}
            fields={catalogue.get(c.role) ?? []}
            open={open === c.key}
            onOpen={(v) => setOpen(v ? c.key : null)}
            onChange={(items) => set([...brush.items.filter((i) => !c.items.some((x) => x.id === i.id)), ...items])}
          />
        ))}
        </ColorFieldContext.Provider>
        <AddChips className="pl-2" items={absent} />
      </div>
      <div className="shrink-0 px-3 pb-3 pt-2">
        <Button variant="primary" className="w-full" disabled={!on && !cards.length} data-brush-use onClick={() => (on ? cancel() : arm(brush.id))}>
          {br(on ? 'cancel' : 'use')}
        </Button>
        <BrushNote />
      </div>
    </div>
  )
}
