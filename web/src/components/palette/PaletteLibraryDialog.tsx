import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { ProfileRecord } from '@/lib/api'
import { MAX_COLORS, MAX_PALETTE_NAME, MIN_COLORS } from '@/lib/palette/colormapValue'
import { contrastRatio } from '@/lib/palette/cvd'
import { nextColor } from '@/lib/palette/nextColor'
import { PALETTE_FILE_ACCEPT, parseColorFile, parseColors } from '@/lib/palette/parseColors'
import { paletteData, STARTER_COLORS, userPalettesOf, userScheme, type PaletteUse, type UserPaletteData } from '@/lib/palette/userPalettes'
import { cn } from '@/lib/utils'
import { usePaletteLibrary, type PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { useProfileStore } from '@/store/profileStore'
import { gradientOfStops } from '../inspector/controls/colormapStops'
import { Button, IconButton } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { ICON_SIZE } from '../ui/Icon'
import { ArrowLeftRight, Check, FolderOpen, Pencil, Plus, Trash2, X } from '../ui/icons'
import { TextInput } from '../ui/Input'
import { Notice } from '../ui/Notice'
import { Segmented } from '../ui/Segmented'
import { Tip } from '../ui/Tooltip'

/** 逐个改颜色最多摆几颗；更多的（导入的 256 级色图）只看整条 */
const MAX_DOTS = 12

/** 起点最多取五个颜色：256 级的色图摊开没法逐个改 */
function starter(request: PaletteLibraryRequest): string[] {
  const from = request.seed?.colors ?? []
  if (from.length < MIN_COLORS) return [...STARTER_COLORS[request.use]]
  if (request.use === 'categorical' || request.seed?.discrete) return from.slice(0, MAX_DOTS).map((c) => c.toLowerCase())
  const n = Math.min(5, from.length)
  return Array.from({ length: n }, (_, i) => from[Math.round((i * (from.length - 1)) / (n - 1))].toLowerCase())
}

/** 一套配色的样子：数值配色是一条渐变 / 分段，分类配色是并排的色块 */
function PaletteStrip({ use, colors, discrete, className }: { use: PaletteUse; colors: readonly string[]; discrete: boolean; className: string }) {
  return (
    <span
      aria-hidden
      data-palette-strip={use}
      className={cn('block w-full rounded-md inset-ring inset-ring-border', className)}
      style={{ background: gradientOfStops(colors, use === 'categorical' || discrete) ?? undefined }}
    />
  )
}

/**
 * 配色库（ADR 0210 修订 2026-12-24，#1487）：一格一套，点一下就用上；自建的可以改、可以删（图里存的是颜色本身，不受影响）。
 * 新建从图上现在的颜色起步，点色块就能换；有现成色号的粘进来或选文件。分类配色与数值配色共用，用途由打开它的地方定。
 */
export function PaletteLibraryDialog() {
  const { request, open, seq } = usePaletteLibrary()
  if (!request) return null
  return <LibraryDialog key={seq} request={request} open={open} />
}

function LibraryDialog({ request, open }: { request: PaletteLibraryRequest; open: boolean }) {
  const { t } = useTranslation('dialogs')
  const close = usePaletteLibrary((s) => s.close)
  const [editing, setEditing] = useState<ProfileRecord | 'new' | null>(request.view === 'new' ? 'new' : null)
  useEffect(() => useProfileStore.getState().clearError(), [editing])
  const pick: PaletteLibraryRequest['onPick'] = (p) => {
    close()
    request.onPick(p)
  }
  if (editing) {
    return (
      <PaletteEditor
        open={open}
        request={request}
        record={editing === 'new' ? null : editing}
        onClose={close}
        onCancel={() => (request.view === 'new' ? close() : setEditing(null))}
        onSaved={(r) => (editing === 'new' ? pick(r) : setEditing(null))}
      />
    )
  }
  return (
    <Dialog open={open} onOpenChange={(v) => !v && close()} size="xl" anchor="palette-library" title={t('paletteLibrary.titleBrowse')}>
      <PaletteGallery request={request} onPick={pick} onEdit={setEditing} />
    </Dialog>
  )
}

function PaletteGallery({ request, onPick, onEdit }: { request: PaletteLibraryRequest; onPick: PaletteLibraryRequest['onPick']; onEdit: (r: ProfileRecord | 'new') => void }) {
  const { t } = useTranslation('dialogs')
  const records = useProfileStore((s) => s.palettes)
  const error = useProfileStore((s) => s.error)
  const [removed, setRemoved] = useState<ProfileRecord | null>(null)
  const { use, current } = request
  const remove = async (r: ProfileRecord) => {
    if (await useProfileStore.getState().remove('palette', r.id)) setRemoved(r)
  }
  const restore = async (r: ProfileRecord) => {
    if (await useProfileStore.getState().create('palette', r.display_name, paletteData(r))) setRemoved(null)
  }
  // 卡片自带 8px 内边距：往外让出去，色带与标题左缘对齐
  return (
    <div className="-mx-2 flex flex-col gap-5">
      {error && <Notice tone="danger">{error.message}</Notice>}
      <GallerySection
        label={t('paletteLibrary.mine')}
        action={
          removed && (
            <span role="status" className="flex min-w-0 items-center gap-1 text-xs text-ink-3">
              <span className="min-w-0 truncate">{t('paletteLibrary.deleted', { name: removed.display_name })}</span>
              <Button size="sm" variant="ghost" data-palette-restore onClick={() => void restore(removed)}>{t('paletteLibrary.undo')}</Button>
            </span>
          )
        }
      >
        <button
          type="button"
          data-palette-new
          onClick={() => onEdit('new')}
          className="group/new flex flex-col gap-1.5 rounded-lg p-2 text-left outline-none transition-colors hover:bg-surface-hover focus-visible:focus-ring"
        >
          <span className="flex h-10 w-full items-center justify-center rounded-md border border-dashed border-border-strong text-ink-3 transition-colors group-hover/new:text-ink">
            <Plus size={ICON_SIZE.md} aria-hidden />
          </span>
          <span className="flex h-6 items-center text-sm">{t('paletteLibrary.titleNew')}</span>
        </button>
        {userPalettesOf(records, use).map((r) => (
          <PaletteCard
            key={r.id}
            recordId={r.id}
            use={use}
            name={r.display_name}
            colors={paletteData(r).colors}
            discrete={paletteData(r).discrete}
            active={userScheme(r).id === current}
            onPick={() => onPick(r)}
            actions={
              <>
                <IconButton label={t('paletteLibrary.edit')} variant="ghost" iconSize="xs" onClick={() => onEdit(r)}>
                  <Pencil size={ICON_SIZE.sm} />
                </IconButton>
                <IconButton label={t('paletteLibrary.delete')} variant="ghost" iconSize="xs" onClick={() => void remove(r)}>
                  <Trash2 size={ICON_SIZE.sm} />
                </IconButton>
              </>
            }
          />
        ))}
      </GallerySection>
      {request.groups.filter((g) => g.items.length).map((g) => (
        <GallerySection key={g.label} label={g.label}>
          {g.items.map((p) => (
            <PaletteCard key={p.key} use={use} name={p.name} colors={p.colors} discrete={false} active={p.key === current} onPick={() => onPick(p)} />
          ))}
        </GallerySection>
      ))}
    </div>
  )
}

function GallerySection({ label, action, children }: { label: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={label} className="flex flex-col gap-1">
      <div className="flex h-7 items-center justify-between gap-3 px-2">
        <h3 className="shrink-0 text-xs text-ink-3">{label}</h3>
        {action}
      </div>
      <div className="grid grid-cols-4 gap-1">{children}</div>
    </section>
  )
}

function PaletteCard({ recordId, use, name, colors, discrete, active, onPick, actions }: {
  recordId?: string
  use: PaletteUse
  name: string
  colors: readonly string[]
  discrete: boolean
  active: boolean
  onPick: () => void
  actions?: ReactNode
}) {
  return (
    <div data-palette-card={name} data-palette-record={recordId} className={cn('group/card relative rounded-lg transition-colors', active ? 'bg-selected' : 'hover:bg-surface-hover')}>
      <button type="button" aria-pressed={active} aria-label={name} title={name} onClick={onPick} className="flex w-full flex-col gap-1.5 rounded-lg p-2 text-left outline-none focus-visible:focus-ring">
        <PaletteStrip use={use} colors={colors} discrete={discrete} className="h-10" />
        <span className={cn('flex h-6 w-full items-center gap-1 text-sm', actions && 'group-focus-within/card:pr-12 group-hover/card:pr-12')}>
          <span className="min-w-0 truncate">{name}</span>
          {active && <Check size={ICON_SIZE.xs} aria-hidden className="shrink-0" />}
        </span>
      </button>
      {actions && (
        <span className="absolute bottom-2 right-2 flex h-6 items-center gap-1 opacity-0 transition-opacity group-focus-within/card:opacity-100 group-hover/card:opacity-100">
          {actions}
        </span>
      )}
    </div>
  )
}

/** 停在色点上时外圈一层同色的柔光（与画布配色一节的色点同一个手势） */
function Halo({ color, className }: { color: string; className: string }) {
  return (
    <span
      aria-hidden
      className={cn('pointer-events-none absolute inset-0 rounded-full opacity-0 transition-opacity duration-base', className)}
      style={{ boxShadow: `0 0 0 3px color-mix(in srgb, ${color} 30%, transparent)` }}
    />
  )
}

/** 一颗颜色：点开系统取色盘；悬停或聚焦时右上角可以去掉它 */
function ColorDot({ color, label, removeLabel, onChange, onRemove }: { color: string; label: string; removeLabel: string; onChange: (c: string) => void; onRemove?: () => void }) {
  return (
    <span data-palette-dot-edit className="group/dot relative size-7 shrink-0 animate-settle-in">
      <Halo color={color} className="group-hover/dot:opacity-100" />
      <span className="absolute inset-0 rounded-full inset-ring inset-ring-border-strong focus-within:focus-ring" style={{ background: color }}>
        <input
          type="color"
          aria-label={label}
          title={color.toUpperCase()}
          value={color}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (onRemove && (e.key === 'Delete' || e.key === 'Backspace')) {
              e.preventDefault()
              onRemove()
            }
          }}
          className="absolute inset-0 size-full opacity-0"
        />
      </span>
      {onRemove && (
        <button
          type="button"
          tabIndex={-1}
          aria-label={removeLabel}
          onClick={onRemove}
          className="absolute -right-1 -top-1 grid size-4 place-items-center rounded-full border border-border bg-surface text-ink-2 opacity-0 transition-opacity hover:text-ink group-focus-within/dot:opacity-100 group-hover/dot:opacity-100"
        >
          <X size={ICON_SIZE.xs} aria-hidden />
        </button>
      )}
    </span>
  )
}

/** 再加一种：圆里就是将要加上的那种颜色，平时淡、停上去变实，点了落成新的一颗 */
function AddDot({ color, label, onPreview, onAdd }: { color: string; label: string; onPreview: (on: boolean) => void; onAdd: () => void }) {
  return (
    <Tip label={label}>
      <button
        type="button"
        data-palette-add={color}
        aria-label={label}
        onClick={onAdd}
        onPointerEnter={() => onPreview(true)}
        onPointerLeave={() => onPreview(false)}
        onFocus={(e) => onPreview(e.currentTarget.matches(':focus-visible'))}
        onBlur={() => onPreview(false)}
        className="group/add relative grid size-7 shrink-0 place-items-center rounded-full outline-none focus-visible:focus-ring"
      >
        <Halo color={color} className="group-hover/add:opacity-100" />
        <span aria-hidden className="absolute inset-0 rounded-full opacity-35 transition-[opacity,background-color] duration-base group-hover/add:opacity-100 group-focus-visible/add:opacity-100" style={{ background: color }} />
        <Plus size={ICON_SIZE.sm} aria-hidden className={cn('relative text-ink transition-[rotate,color] duration-base ease-spring group-hover/add:rotate-90', contrastRatio(color) < 3 ? 'group-hover/add:text-paper-ink group-focus-visible/add:text-paper-ink' : 'group-hover/add:text-paper group-focus-visible/add:text-paper')} />
      </button>
    </Tip>
  )
}

function PaletteEditor({ open, request, record, onClose, onCancel, onSaved }: {
  open: boolean
  request: PaletteLibraryRequest
  record: ProfileRecord | null
  onClose: () => void
  onCancel: () => void
  onSaved: (r: ProfileRecord) => void
}) {
  const { t } = useTranslation('dialogs')
  const { use } = request
  const initial = record && paletteData(record)
  const [name, setName] = useState(record?.display_name ?? '')
  const [colors, setColors] = useState<string[]>(() => initial?.colors ?? starter(request))
  const [discrete, setDiscrete] = useState(initial?.discrete ?? (use === 'colormap' && !!request.seed?.discrete))
  const [code, setCode] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const next = useMemo(() => nextColor(colors, use), [colors, use])
  const file = useRef<HTMLInputElement>(null)
  const records = useProfileStore((s) => s.palettes)
  const storeError = useProfileStore((s) => s.error)
  // 不起名也能存：给一个不重名的，列表里两套「我的配色」分不出哪套是哪套
  const fallback = useMemo(() => {
    const taken = new Set(records.map((r) => r.display_name))
    const base = t('paletteLibrary.mine')
    let n = 1
    while (taken.has(n === 1 ? base : `${base} ${n}`)) n++
    return n === 1 ? base : `${base} ${n}`
  }, [records, t])

  /** 一串颜色换掉整套（写明了过渡方式的连过渡一起换）；只有一个就添在末尾。返回收下后的样子 */
  const take = (text: string): { colors: string[]; discrete: boolean } | null => {
    const got = parseColors(text)
    if (!got) {
      setProblem(t('paletteLibrary.unreadable'))
      return null
    }
    const whole = got.colors.length >= MIN_COLORS
    const next = {
      colors: whole ? got.colors : [...colors, ...got.colors].slice(0, MAX_COLORS),
      discrete: (whole ? got.discrete : undefined) ?? discrete,
    }
    setProblem(null)
    setCode('')
    setColors(next.colors)
    setDiscrete(next.discrete)
    return next
  }

  const load = async (f: File) => {
    const got = await parseColorFile(f).catch(() => null)
    if (!got || got.colors.length < MIN_COLORS) return setProblem(t('paletteLibrary.fileUnreadable', { name: f.name }))
    setProblem(null)
    setColors(got.colors)
    if (use === 'colormap') setDiscrete(got.discrete ?? false)
    // 用户已经起了名字就不动
    if (got.name) setName((cur) => cur || got.name!)
  }

  const save = async () => {
    // 色号敲在框里还没按回车：先收进来，收不进来就停在这里说明，不悄悄丢掉
    const typed = code.trim() ? take(code) : { colors, discrete }
    if (!typed) return
    const data: UserPaletteData = { use, colors: typed.colors, discrete: use === 'colormap' && typed.discrete }
    const label = name.trim() || record?.display_name || fallback
    const store = useProfileStore.getState()
    if (!record) {
      const made = await store.create('palette', label, data)
      if (made) onSaved(made)
      return
    }
    const saved = await store.save('palette', record.id, data)
    const done = saved && label !== saved.display_name ? await store.rename('palette', record.id, label) : saved
    if (done) onSaved(done)
  }

  const replace = (i: number, c: string) => setColors((cur) => cur.map((x, k) => (k === i ? c : x)))
  const drop = (i: number) => setColors((cur) => cur.filter((_, k) => k !== i))

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => !v && onClose()}
      size="md"
      anchor="palette-editor"
      title={t(record ? 'paletteLibrary.titleEdit' : 'paletteLibrary.titleNew')}
      footer={{
        secondary: <Button size="lg" variant="secondary" onClick={onCancel}>{t('actions.cancel', { ns: 'common' })}</Button>,
        primary: <Button size="lg" variant="primary" data-palette-save onClick={save}>{t(record ? 'paletteLibrary.save' : 'paletteLibrary.saveUse')}</Button>,
      }}
    >
      <div className="flex flex-col gap-4">
        {storeError && <Notice tone="danger">{storeError.message}</Notice>}
        {/* 停在加号上：加了之后的样子淡入盖在现在的上面 */}
        <div className="relative">
          <PaletteStrip use={use} colors={colors} discrete={discrete} className="h-12" />
          {colors.length < MAX_DOTS && (
            <span data-palette-preview={previewing || undefined} className={cn('absolute inset-0 transition-opacity duration-base', previewing ? 'opacity-100' : 'opacity-0')}>
              <PaletteStrip use={use} colors={[...colors, next]} discrete={discrete} className="h-12" />
            </span>
          )}
        </div>
        <div className="flex min-h-7 items-center gap-2">
          {colors.length <= MAX_DOTS ? (
            <div role="group" aria-label={t('paletteLibrary.colors')} className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
              {colors.map((c, i) => (
                <ColorDot
                  key={i}
                  color={c}
                  label={t('paletteLibrary.color', { index: i + 1 })}
                  removeLabel={t('paletteLibrary.removeColor', { index: i + 1 })}
                  onChange={(v) => replace(i, v)}
                  onRemove={colors.length > MIN_COLORS ? () => drop(i) : undefined}
                />
              ))}
              {colors.length < MAX_DOTS && (
                <AddDot
                  color={next}
                  label={t('paletteLibrary.addColor')}
                  onPreview={setPreviewing}
                  onAdd={() => {
                    // 加完先收起预览：不然鼠标还停着，色带接着就演下一种，看着像多加了一个
                    setPreviewing(false)
                    setColors((cur) => [...cur, next])
                  }}
                />
              )}
            </div>
          ) : (
            <span data-palette-count className="min-w-0 flex-1 text-sm text-ink-3">{t('paletteLibrary.count', { count: colors.length })}</span>
          )}
          <IconButton label={t('paletteLibrary.reverse')} variant="ghost" iconSize="sm" data-palette-reverse onClick={() => setColors((cur) => [...cur].reverse())}>
            <ArrowLeftRight size={ICON_SIZE.sm} />
          </IconButton>
        </div>
        <div className="flex items-center gap-2">
          <TextInput aria-label={t('paletteLibrary.name')} data-palette-name-input value={name} maxLength={MAX_PALETTE_NAME} placeholder={record?.display_name ?? fallback} onChange={(e) => setName(e.target.value)} />
          {use === 'colormap' && (
            <Segmented
              compact
              className="w-auto shrink-0"
              ariaLabel={t('paletteLibrary.transition')}
              value={discrete ? 'stepped' : 'smooth'}
              onChange={(v) => setDiscrete(v === 'stepped')}
              items={[
                { value: 'smooth', label: t('paletteLibrary.smooth') },
                { value: 'stepped', label: t('paletteLibrary.stepped') },
              ]}
            />
          )}
        </div>
        <div className="flex flex-col gap-1">
          <div className="relative">
            <TextInput
              className="pr-8"
              aria-label={t('paletteLibrary.paste')}
              data-palette-colors
              spellCheck={false}
              value={code}
              placeholder={t('paletteLibrary.paste')}
              onChange={(e) => {
                setProblem(null)
                setCode(e.target.value)
              }}
              onPaste={(e) => {
                // 单行框会把换行吃掉，一行一个颜色的表就读不出来了：直接拿剪贴板原文
                const text = e.clipboardData.getData('text')
                if (!code && parseColors(text)) {
                  e.preventDefault()
                  take(text)
                }
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing && code.trim()) {
                  e.preventDefault()
                  take(code)
                }
              }}
            />
            <IconButton label={t('paletteLibrary.fromFile')} variant="ghost" iconSize="xs" className="absolute right-1 top-1" onClick={() => file.current?.click()}>
              <FolderOpen size={ICON_SIZE.sm} />
            </IconButton>
            <input
              ref={file}
              type="file"
              accept={PALETTE_FILE_ACCEPT}
              className="hidden"
              aria-hidden="true"
              tabIndex={-1}
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) void load(f)
              }}
            />
          </div>
          {problem && <p role="status" data-palette-status className="type-caption">{problem}</p>}
        </div>
      </div>
    </Dialog>
  )
}
