import { useLayoutEffect, useRef, useState } from 'react'
import { ellipsize, type EllipsisKind } from '@/lib/middleEllipsis'
import { cn } from '@/lib/utils'

/** 判断「放得下」时容许的亚像素差 */
const SUBPIXEL_SLACK = 0.5

/**
 * 全产品唯一的「长文字中间省略」控件（路径与文件名都用它；算法在 `lib/middleEllipsis`）。
 *
 * 按控件真实可用宽度量字宽（canvas `measureText`，字体取自计算样式，中文 / 等宽 / 比例字体都准）：
 * 放得下就完整显示；放不下保住开头和结尾、中间用「…」，宽度或字体变了（ResizeObserver）重新算。
 * 省略后完整文字放进 `title`；可见段对读屏隐藏，完整文字在 `sr-only`，所以无障碍名字永远是全名。
 * 量不了（无 canvas / 没有宽度 / 无 ResizeObserver）时退回 CSS 尾部省略，仍是完整文字在 DOM 里。
 *
 * 容器要给这个控件一个确定宽度（`min-w-0 flex-1` / `block` 在定宽盒里），它自己不撑大卡片。
 */
export function MiddleEllipsis({
  text,
  kind = 'name',
  tail,
  className,
  title = true,
}: {
  text: string
  /** `path`：按分隔符断开、最后一段完整；`name`（默认）：头 + … + 尾，尾带扩展名 */
  kind?: EllipsisKind
  /** `name` 模式下尾部至少保留的字符数；不给就按扩展名 + 4 */
  tail?: number
  className?: string
  /** 省略后把全文放进 title（外层已经有自己的 title 时传 false） */
  title?: boolean
}) {
  const box = useRef<HTMLSpanElement>(null)
  const [shown, setShown] = useState<string | null>(null)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const fit = () => {
      const client = el.clientWidth
      let ctx: CanvasRenderingContext2D | null = null
      try {
        ctx = document.createElement('canvas').getContext?.('2d') ?? null
      } catch {
        ctx = null
      }
      if (!ctx || client <= 0) return setShown(null)
      const cs = getComputedStyle(el)
      // `clientWidth` 取整：由内容撑宽的盒子（43.03 px）会被读成 43，短名字就被误判成放不下。
      // 用计算样式里带小数的宽度；再让半像素，容下画布量字与浏览器排版之间的微小差。
      const width = Math.max(client, parseFloat(cs.width) || 0) + SUBPIXEL_SLACK
      ctx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`
      const c = ctx
      setShown(ellipsize(text, kind, (s) => c.measureText(s).width, width, tail))
    }
    fit()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(fit)
    ro.observe(el)
    return () => ro.disconnect()
  }, [text, kind, tail, className])
  const cut = shown !== null && shown !== text
  // 外层是单格网格：省略时多一段隐形的全文（不用 data-* 存路径：诊断轨迹会记 data 属性）把外层撑到「放得下全文的宽度」，外层再被
  // flex / 定宽盒收窄——所以放宽后能重新展开（只靠省略后的文字撑宽，变宽时 ResizeObserver 永远不会再来）。
  // 省略时可见段对读屏隐藏、全文放进 sr-only；没省略就是一段普通文字。
  return (
    <span
      data-middle-ellipsis={kind}
      title={title && cut ? text : undefined}
      className={cn(
        // `relative`：`sr-only` 是绝对定位，没有它会以外层对话框为基准、逃出滚动区把对话框撑出滚动
        'relative grid min-w-0 max-w-full grid-cols-[minmax(0,1fr)] overflow-hidden',
        className,
      )}
    >
      <span
        ref={box}
        data-middle-ellipsis-shown
        aria-hidden={cut || undefined}
        className={cn('col-start-1 row-start-1 overflow-hidden whitespace-pre', shown === null && 'text-ellipsis')}
      >
        {shown ?? text}
      </span>
      {cut && (
        <>
          <span aria-hidden="true" className="invisible col-start-1 row-start-1 overflow-hidden whitespace-pre">
            {text}
          </span>
          <span className="sr-only">{text}</span>
        </>
      )}
    </span>
  )
}

const SLOT = '\u0000'

/**
 * 一句话里嵌一条路径（「已保存到 {dir}」）：句子的其余部分原样、路径占剩下的宽度做中间省略。
 * `sentence` 收到占位符，句子由调用方按 i18n 拼（语序、标点各语言自己的）。
 */
export function PathSentence({
  sentence,
  path,
  className,
  pathClassName,
}: {
  sentence: (slot: string) => string
  path: string
  className?: string
  pathClassName?: string
}) {
  const [pre = '', post = ''] = sentence(SLOT).split(SLOT)
  return (
    <span className={cn('flex min-w-0 items-baseline', className)} data-path-sentence>
      {pre && <span className="shrink-0 whitespace-pre">{pre}</span>}
      <MiddleEllipsis text={path} kind="path" className={cn('flex-1', pathClassName)} />
      {post && <span className="shrink-0 whitespace-pre">{post}</span>}
    </span>
  )
}
