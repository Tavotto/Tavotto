import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { ProfileRecord } from '@/lib/api'
import { MAX_PALETTE_NAME, MIN_COLORS } from '@/lib/palette/colormapValue'
import { PALETTE_FILE_ACCEPT, parseColorFile, parseColors } from '@/lib/palette/parseColors'
import { paletteData, userPalettesOf, type PaletteUse, type UserPaletteData } from '@/lib/palette/userPalettes'
import { usePaletteLibrary, type PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { useProfileStore } from '@/store/profileStore'
import { gradientOfStops } from '../inspector/controls/colormapStops'
import { Button, IconButton } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { ICON_SIZE } from '../ui/Icon'
import { Pencil, Trash2 } from '../ui/icons'
import { TextArea, TextInput } from '../ui/Input'
import { Notice } from '../ui/Notice'
import { Segmented } from '../ui/Segmented'

/** 一套配色的样子：数值配色是一条渐变 / 分段，分类配色是并排的色块 */
function PaletteStrip({ use, colors, discrete, className }: { use: PaletteUse; colors: readonly string[]; discrete: boolean; className: string }) {
  return (
    <span
      aria-hidden
      data-palette-strip={use}
      className={`block overflow-hidden rounded-sm inset-ring inset-ring-border ${className}`}
      style={{ background: gradientOfStops(colors, use === 'categorical' || discrete) ?? undefined }}
    />
  )
}

/**
 * 自建 / 导入配色（ADR 0210 修订 2026-12-24，#1487）。分类配色与数值配色共用一个对话框，用途由打开它的地方定。
 * 新建：粘贴或选文件 → 当场看到识别出的颜色 → 保存并用上；管理：改名、改颜色、删除（不影响已经用着的图，图里存的是颜色本身）。
 */
export function PaletteLibraryDialog() {
  const request = usePaletteLibrary((s) => s.request)
  if (!request) return null
  return <LibraryDialog request={request} />
}

function LibraryDialog({ request }: { request: PaletteLibraryRequest }) {
  const { t } = useTranslation('dialogs')
  const close = usePaletteLibrary((s) => s.close)
  const [editing, setEditing] = useState<ProfileRecord | 'new' | null>(request.view === 'new' ? 'new' : null)
  useEffect(() => useProfileStore.getState().clearError(), [])
  if (editing) {
    return (
      <PaletteEditor
        use={request.use}
        record={editing === 'new' ? null : editing}
        onCancel={() => (request.view === 'new' ? close() : setEditing(null))}
        onSaved={(r) => {
          if (request.view === 'new') {
            close()
            request.onCreated?.(r)
          } else setEditing(null)
        }}
      />
    )
  }
  return (
    <Dialog open onOpenChange={(v) => !v && close()} size="sm" title={t('paletteLibrary.titleManage')}>
      <PaletteList use={request.use} onEdit={setEditing} />
    </Dialog>
  )
}

function PaletteList({ use, onEdit }: { use: PaletteUse; onEdit: (r: ProfileRecord) => void }) {
  const { t } = useTranslation('dialogs')
  const records = useProfileStore((s) => s.palettes)
  const error = useProfileStore((s) => s.error)
  const mine = userPalettesOf(records, use)
  return (
    <div className="flex flex-col gap-2">
      {error && <Notice tone="danger">{error.message}</Notice>}
      {!mine.length && <p className="text-sm text-ink-3">{t('paletteLibrary.empty')}</p>}
      <ul className="flex flex-col">
        {mine.map((r) => (
          <li key={r.id} data-palette-record={r.id} className="flex h-9 items-center gap-2">
            <PaletteStrip use={use} colors={paletteData(r).colors} discrete={paletteData(r).discrete} className="h-4 w-24 shrink-0" />
            <span className="min-w-0 flex-1 truncate text-sm" title={r.display_name}>{r.display_name}</span>
            <IconButton label={t('paletteLibrary.edit')} iconSize="sm" onClick={() => onEdit(r)}>
              <Pencil size={ICON_SIZE.sm} />
            </IconButton>
            <IconButton label={t('paletteLibrary.delete')} iconSize="sm" onClick={() => void useProfileStore.getState().remove('palette', r.id)}>
              <Trash2 size={ICON_SIZE.sm} />
            </IconButton>
          </li>
        ))}
      </ul>
    </div>
  )
}

function PaletteEditor({ use, record, onCancel, onSaved }: {
  use: PaletteUse
  record: ProfileRecord | null
  onCancel: () => void
  onSaved: (r: ProfileRecord) => void
}) {
  const { t } = useTranslation('dialogs')
  const initial = record && paletteData(record)
  const [name, setName] = useState(record?.display_name ?? '')
  const [text, setText] = useState(initial?.colors.join(', ') ?? '')
  const [discrete, setDiscrete] = useState(initial?.discrete ?? false)
  const [fileError, setFileError] = useState<string | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const storeError = useProfileStore((s) => s.error)
  const parsed = useMemo(() => parseColors(text), [text])
  const colors = parsed?.colors ?? []
  const enough = colors.length >= MIN_COLORS

  const load = async (f: File) => {
    const got = await parseColorFile(f).catch(() => null)
    if (!got) return setFileError(t('paletteLibrary.fileUnreadable', { name: f.name }))
    setFileError(null)
    setText(got.colors.join(', '))
    setDiscrete(got.discrete ?? false)
    // 用户已经起了名字就不动
    if (got.name) setName((cur) => cur || got.name!)
  }

  const save = async () => {
    const data: UserPaletteData = { use, colors, discrete: use === 'colormap' && discrete }
    const label = name.trim() || t('paletteLibrary.defaultName')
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

  const status = !text.trim()
    ? t('paletteLibrary.hint')
    : !parsed
      ? t('paletteLibrary.unreadable')
      : enough
        ? t('paletteLibrary.count', { count: colors.length })
        : t('paletteLibrary.tooFew')

  return (
    <Dialog
      open
      onOpenChange={(v) => !v && onCancel()}
      size="sm"
      title={t(record ? 'paletteLibrary.titleEdit' : 'paletteLibrary.titleNew')}
      footer={{
        secondary: <Button size="lg" variant="secondary" onClick={onCancel}>{t('actions.cancel', { ns: 'common' })}</Button>,
        primary: (
          <Button size="lg" variant="primary" disabled={!enough} disabledReason={t('paletteLibrary.tooFew')} data-palette-save onClick={save}>
            {t(record ? 'paletteLibrary.save' : 'paletteLibrary.saveUse')}
          </Button>
        ),
      }}
    >
      <div className="flex flex-col gap-3">
        {storeError && <Notice tone="danger">{storeError.message}</Notice>}
        <label className="flex flex-col gap-1 text-sm">
          {t('paletteLibrary.name')}
          <TextInput value={name} maxLength={MAX_PALETTE_NAME} placeholder={t('paletteLibrary.defaultName')} onChange={(e) => setName(e.target.value)} />
        </label>
        <div className="flex flex-col gap-1 text-sm">
          <div className="flex items-center justify-between">
            <span id="palette-colors-label">{t('paletteLibrary.colors')}</span>
            <Button size="sm" variant="secondary" onClick={() => file.current?.click()}>{t('paletteLibrary.fromFile')}</Button>
          </div>
          <TextArea
            aria-labelledby="palette-colors-label"
            data-palette-colors
            className="font-mono text-xs"
            rows={3}
            maxRows={6}
            spellCheck={false}
            value={text}
            placeholder={t('paletteLibrary.placeholder')}
            onChange={(e) => {
              setFileError(null)
              setText(e.target.value)
            }}
          />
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
          <p role="status" data-palette-status className="type-caption">{fileError ?? status}</p>
        </div>
        {/* 高度常驻：识别出颜色时对话框不跳 */}
        <div className="flex h-7 items-center gap-2" aria-label={t('paletteLibrary.preview')} role="group">
          {colors.length > 0 && (
            <>
              <PaletteStrip use={use} colors={colors} discrete={discrete} className="h-5 min-w-0 flex-1" />
              {use === 'colormap' && (
                <>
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
                  <Button size="sm" variant="secondary" className="shrink-0" onClick={() => setText([...colors].reverse().join(', '))}>
                    {t('paletteLibrary.reverse')}
                  </Button>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </Dialog>
  )
}
