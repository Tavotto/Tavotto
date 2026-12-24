import { useTranslation } from 'react-i18next'
import type { PaletteUse } from '@/lib/palette/userPalettes'
import type { PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { cn } from '@/lib/utils'
import { usePopoverClose } from '../ui/Popover'

/** 配色列表底部的动作行：与列表里的一行同高同缩进 */
export function PaletteActionRow({ label, onClick, ...rest }: { label: string; onClick: () => void; 'data-palette-action': string }) {
  return (
    <button
      type="button"
      {...rest}
      onClick={onClick}
      className={cn('flex h-7 w-full items-center rounded-sm px-2 text-left text-xs text-ink outline-none transition-colors', 'hover:bg-surface-hover focus-visible:focus-ring')}
    >
      <span className="min-w-0 truncate">{label}</span>
    </button>
  )
}

/** 「新建配色…」与「管理我的配色…」：分类配色、数值配色两处选择器共用 */
export function PaletteLibraryRows({ use, hasMine, onOpen }: { use: PaletteUse; hasMine: boolean; onOpen: (view: PaletteLibraryRequest['view']) => void }) {
  const { t } = useTranslation('dialogs')
  const close = usePopoverClose()
  const go = (view: PaletteLibraryRequest['view']) => {
    close?.()
    onOpen(view)
  }
  return (
    <div data-palette-library={use}>
      <PaletteActionRow data-palette-action="new" label={t('paletteLibrary.new')} onClick={() => go('new')} />
      {hasMine && <PaletteActionRow data-palette-action="manage" label={t('paletteLibrary.manage')} onClick={() => go('manage')} />}
    </div>
  )
}
