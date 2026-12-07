import { cn } from '@/lib/utils'
import { Button } from '../ui/Button'
import { cp } from './changePlanModel'

/**
 * 「图文件与脚本当前的输出不一致」的选择（改图方案与审阅分享共用，一处出文案与版式）：
 * 一句话 + 并排两张缩略图（图文件 / 脚本输出）+ 两个选项。不撑大卡片、不堆文案（解释放 `title`），
 * 不带底色的状态块、不画左侧竖线。两个选项的含义：
 * - 按脚本当前输出：本次以脚本此刻的输出为基础，之后不再就同一对（文件摘要 + 脚本摘要）提示；
 * - 先运行脚本：重跑脚本更新图文件，跑完再继续。
 */
export function SourceDiffersChoice({
  fileSrc,
  scriptSrc,
  useLabel,
  busy,
  onUseScript,
  onRunScript,
  className,
}: {
  fileSrc: string
  scriptSrc: string
  /** 第一个选项的字：改图方案「按脚本当前输出修改」/ 审阅分享「按脚本当前输出发送」 */
  useLabel?: string
  /** 正在运行脚本：两个选项都停用，第二个换成进行中的字 */
  busy?: boolean
  onUseScript: () => void
  onRunScript: () => void
  className?: string
}) {
  return (
    <div className={cn('flex flex-col gap-2', className)} data-source-differs>
      <span className="text-sm text-ink-3" title={cp('sourceDiffers.titleHint')}>{cp('sourceDiffers.title')}</span>
      <div className="grid grid-cols-2 gap-2">
        {(
          [
            ['file', fileSrc],
            ['script', scriptSrc],
          ] as const
        ).map(([name, src]) => (
          <div key={name} className="flex min-w-0 flex-col gap-1" data-source-differs-thumb={name}>
            <span className="block w-full rounded-lg bg-surface p-0.5 inset-ring inset-ring-border">
              <span className="relative block w-full" style={{ aspectRatio: 1 }}>
                <span className="absolute inset-0 rounded-md bg-paper" />
                <img src={src} alt={cp(`sourceDiffers.${name}`)} draggable={false} className="absolute inset-0 size-full rounded-md object-contain opacity-90" />
              </span>
            </span>
            <span className="type-meta truncate">{cp(`sourceDiffers.${name}`)}</span>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <Button variant="primary" size="sm" className="rounded-full" disabled={busy} title={cp('sourceDiffers.runScriptTitle')} onClick={onRunScript} data-source-differs-run-script>
          {busy ? cp('sourceDiffers.running') : cp('sourceDiffers.runScript')}
        </Button>
        <Button variant="secondary" size="sm" className="rounded-full" disabled={busy} title={cp('sourceDiffers.useScriptTitle')} onClick={onUseScript} data-source-differs-use-script>
          {useLabel ?? cp('sourceDiffers.useScript')}
        </Button>
      </div>
    </div>
  )
}
