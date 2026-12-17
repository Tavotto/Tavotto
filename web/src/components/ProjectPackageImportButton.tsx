import { useTranslation } from 'react-i18next'
import { pickPackageFile } from '@/lib/packageImport'
import { openPackageWithRetry } from '@/store/packageActions'
import { useProjectStore } from '@/store/projectStore'
import { cn } from '@/lib/utils'
import { Button, type ButtonProps } from './ui/Button'
import { ICON_SIZE } from './ui/Icon'
import { Download } from './ui/icons'

/** `variant` / `className` 只给「全部项目」搜索框右端那一截用（`FIELD_ACTION`）；主页上不传，DOM 不变 */
export function ProjectPackageImportButton({
  labelClassName,
  variant,
  className,
}: {
  labelClassName?: string
  variant?: ButtonProps['variant']
  className?: string
}) {
  const { t } = useTranslation('dialogs')
  const switching = useProjectStore((s) => s.switching)

  return (
    <Button
      size="md"
      variant={variant}
      className={cn('text-ink-2', className)}
      disabled={switching}
      data-install-project-package
      onClick={() => pickPackageFile((file) => void openPackageWithRetry(file, 0))}
    >
      <Download size={ICON_SIZE.md} aria-hidden />
      <span className={labelClassName}>{t('packageInstall.importEntry')}</span>
    </Button>
  )
}
