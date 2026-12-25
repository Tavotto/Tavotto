import { useTranslation } from 'react-i18next'
import type { PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { IconButton } from '../ui/Button'
import { ICON_SIZE } from '../ui/Icon'
import { LayoutGrid, Plus } from '../ui/icons'
import { usePopoverClose } from '../ui/Popover'

/** 两处配色弹层底部的「新建配色」「配色库」：小图标，名字在气泡里 */
export function PaletteLibraryActions({ onOpen }: { onOpen: (view: PaletteLibraryRequest['view']) => void }) {
  const { t } = useTranslation('dialogs')
  const close = usePopoverClose()
  const go = (view: PaletteLibraryRequest['view']) => {
    close?.()
    onOpen(view)
  }
  return (
    <>
      <IconButton data-palette-action="new" variant="ghost" iconSize="sm" label={t('paletteLibrary.titleNew')} onClick={() => go('new')}>
        <Plus size={ICON_SIZE.sm} />
      </IconButton>
      <IconButton data-palette-action="browse" variant="ghost" iconSize="sm" label={t('paletteLibrary.titleBrowse')} onClick={() => go('browse')}>
        <LayoutGrid size={ICON_SIZE.sm} />
      </IconButton>
    </>
  )
}
