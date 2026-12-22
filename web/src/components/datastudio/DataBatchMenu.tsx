import { createPortal } from 'react-dom'
import { useCallback, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { MenuButton } from '@/components/ui/Menu'
import { Spinner } from '@/components/ui/Spinner'
import { ICON_SIZE } from '@/components/ui/Icon'
import { useDataBatchStore } from '@/store/dataBatchStore'
import { MAX_MERGE_TABLES, tableKey } from '@/lib/dataFigure'
import { backendCodeMsg } from '@/lib/api'
import { useFormatMessage } from '@/i18n/react'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'

/**
 * 多选之后贴着最后点的那一行弹出的小列表（取代旧的标题行下动作区）：非模态浮层、不抢焦点，用户可以接着 Shift / ⌘ 加选，
 * 数量与位置跟着更新。外观复用菜单的 token（`bg-surface` + `shadow-pop` + `MenuButton` 的行）。
 *
 * 四种内容（同一块浮层，不占抽屉布局）：
 * - 选了 ≥ 2 份：灰字「已选 N 个」+「分别作图」「合并作图」（合并超过上限时置灰、title 是后端那一句）；点「合并作图」收起，点「分别作图」换成进行中；
 * - 进行中：灰字「作图中 d/t」+「停止」；不自动关；
 * - 有没画成的：灰字「已完成 N 张，M 张失败」+「查看素材」（写不进文件夹时换成「换个文件夹」）+「重试」；
 * - 其余不出现。
 * Esc（浮层里）= 清掉选择并把焦点还给那一行；位置夹在清单的可见区里（行滚出视口时贴着边），放不下就翻到行的另一侧，不进底部淡出带。
 * 文件名 / 列名不进 `data-*`。
 */
const OUT_GAP = 8
const MENU_W = 176 // `w-44`

export function DataBatchMenu({
  wrapRef,
  scrollRef,
  rowEl,
  bottomInset,
  hidden = false,
}: {
  /** 浮层的定位父级（清单外那层 `relative`） */
  wrapRef: RefObject<HTMLElement | null>
  /** 清单的滚动容器：滚动时重新定位 */
  scrollRef: RefObject<HTMLElement | null>
  /** 最后点的那一行的元素（按 `tableKey` 在清单里登记的） */
  rowEl: (key: string) => HTMLElement | null | undefined
  /** 底部不能压的高度（淡出带：左下角的 AI 图标 / 胶囊所在的那一带） */
  bottomInset: number
  /** 行的右键菜单开着：先让开（两块浮层挨着会互相压住），菜单关掉后照原样回来 */
  hidden?: boolean
}) {
  const { t } = useTranslation('ai')
  const fm = useFormatMessage()
  const count = useDataBatchStore((s) => s.selection.length)
  const running = useDataBatchStore((s) => s.running)
  const stopRequested = useDataBatchStore((s) => s.stopRequested)
  const progress = useDataBatchStore((s) => s.progress)
  const stop = useDataBatchStore((s) => s.stop)
  const last = useDataBatchStore((s) => s.last)
  const done = useDataBatchStore((s) => Object.values(s.rows).filter((r) => r.state === 'done').length)
  const failed = useDataBatchStore((s) => Object.values(s.rows).filter((r) => r.state === 'failed').length)
  const b = useDataBatchStore.getState
  const phase = running ? 'running' : failed > 0 ? 'partial' : count >= 2 ? 'picked' : null

  const el = useRef<HTMLDivElement>(null)
  const labelId = useId()
  /** `out` = 贴着抽屉右沿外侧、浮在工作区上（fixed，进 body：抽屉自己 overflow-hidden）；`in` = 外面没位置时的退路：清单里贴着那一行（absolute） */
  const [pos, setPos] = useState<{ mode: 'in' | 'out'; top: number; left: number; flip?: boolean } | null>(null)

  const place = useCallback(() => {
    const menu = el.current
    const wrap = wrapRef.current
    const list = scrollRef.current
    if (!menu || !wrap || !list) return
    const w = wrap.getBoundingClientRect()
    const l = list.getBoundingClientRect()
    const h = menu.offsetHeight || 112
    const row = last ? rowEl(tableKey(last))?.getBoundingClientRect() : undefined
    // 外侧：抽屉右沿外 8px、与被点的那一行同高（行滚出视口时夹在清单可见高度里）；右边放不下（窄窗口）才退回清单里
    if (l.right + OUT_GAP + MENU_W + OUT_GAP <= window.innerWidth) {
      const floorOut = l.bottom - 8
      const rowTop = row ? row.top : l.top
      const topOut = Math.min(Math.max(rowTop - 4, l.top + 4), Math.max(l.top + 4, floorOut - h))
      setPos({ mode: 'out', top: Math.round(topOut), left: Math.round(l.right + OUT_GAP) })
      return
    }
    // 行滚出视口：夹在清单的可见区里（贴着上 / 下边）；还没有这一行（清单重读中）就贴着可见区顶
    const floor = l.bottom - bottomInset
    const rt = row ? Math.min(Math.max(row.top, l.top), floor - 28) : l.top
    const rb = rt + (row ? Math.min(row.height, 28) : 28)
    const below = rb + 4
    // 优先放行的下方；下方放不下（会压进淡出带）、或行本身在可见区的下半时翻到上方——后面要接着点的行多半在下面
    const flip = below + h > floor || (row ? rt > l.top + (floor - l.top) / 2 : false)
    const raw = flip ? rt - h - 4 : below
    const clamped = Math.min(Math.max(raw, l.top + 4), Math.max(l.top + 4, floor - h))
    setPos({ mode: 'in', top: Math.round(clamped - w.top), left: 0, flip })
  }, [wrapRef, scrollRef, rowEl, last, bottomInset])

  useLayoutEffect(() => {
    if (!phase || hidden) return
    place()
  }, [phase, hidden, count, done, failed, running, progress.done, place])
  useLayoutEffect(() => {
    const list = scrollRef.current
    if (!phase || !list) return
    list.addEventListener('scroll', place, { passive: true })
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(place)
    ro?.observe(list)
    window.addEventListener('resize', place)
    return () => {
      list.removeEventListener('scroll', place)
      ro?.disconnect()
      window.removeEventListener('resize', place)
    }
  }, [phase, scrollRef, place])

  if (!phase || hidden) return null

  const line =
    phase === 'running'
      ? t('dataFigureV2.batch.progress', { done: Math.min(progress.done + 1, progress.total), total: progress.total })
      : phase === 'partial'
        ? t('dataFigureV2.batch.partial', { done, failed })
        : t('dataFigureV2.batch.selected', { count })

  const overLimit = count > MAX_MERGE_TABLES
  const limitText = fm(backendCodeMsg('tables_limit_exceeded', { max: MAX_MERGE_TABLES }, ''))
  const items = (): React.ReactNode => {
    if (phase === 'running')
      return (
        <MenuButton role="menuitem" data-studio-batch-stop disabled={stopRequested} className="disabled:opacity-40" onClick={() => b().stopRun()}>
          {t('dataFigureV2.batch.stop')}
        </MenuButton>
      )
    if (phase === 'partial')
      return (
        <>
          {stop === 'unwritable' ? (
            <MenuButton role="menuitem" data-studio-batch-folder onClick={() => useProjectStore.getState().showPicker()}>
              {t('dataFigureV2.problem.otherFolder')}
            </MenuButton>
          ) : (
            <MenuButton role="menuitem" data-studio-batch-assets disabled={done === 0} className="disabled:opacity-40" onClick={() => useUiStore.getState().setLeftTab('assets')}>
              {t('dataFigureV2.batch.showDone')}
            </MenuButton>
          )}
          <MenuButton role="menuitem" data-studio-batch-retry onClick={() => void b().run(stop === 'unwritable' ? 'all' : 'failed')}>
            {t('dataFigureV2.batch.retry')}
          </MenuButton>
        </>
      )
    return (
      <>
        <MenuButton role="menuitem" data-studio-batch-run onClick={() => void b().run('all')}>
          {t('dataFigureV2.batch.draw')}
        </MenuButton>
        <MenuButton
          role="menuitem"
          data-studio-batch-merge
          disabled={overLimit}
          // 只淡动作名、不淡原因：整项一起淡，深色下那句「为什么不行」就看不见了
          className="disabled:hover:bg-transparent"
          // 超过上限：置灰，title 用后端那一句（errors 里 `tables_limit_exceeded`，带 max）
          title={overLimit ? limitText : undefined}
          onClick={() => b().merge()}
        >
          <span className="flex min-w-0 flex-1 flex-col">
            <span className={cn('truncate', overLimit && 'opacity-40')}>{t('dataFigureV2.batch.merge')}</span>
            {overLimit && <span className="text-xs leading-4 text-ink-2">{limitText}</span>}
          </span>
        </MenuButton>
      </>
    )
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      // 清掉选择（进行中只清新点的，这一批的出口是「停止」），焦点还给最后点的那一行
      e.preventDefault()
      e.stopPropagation()
      const row = last ? rowEl(tableKey(last)) : null
      b().clearSelection()
      row?.focus()
      return
    }
    if (e.key === 'Tab' && e.shiftKey) {
      // 浮层在外侧时不在清单之后的 Tab 顺序里：Shift+Tab 从第一项退回最后点的那一行
      const first = e.currentTarget.querySelector<HTMLButtonElement>('button:not(:disabled)')
      const row = last ? rowEl(tableKey(last)) : null
      if (first && document.activeElement === first && row) {
        e.preventDefault()
        row.focus()
      }
      return
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
    const btns = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')]
    if (btns.length === 0) return
    e.preventDefault()
    const at = btns.indexOf(document.activeElement as HTMLButtonElement)
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? btns.length - 1 : (at + (e.key === 'ArrowDown' ? 1 : -1) + btns.length) % btns.length
    btns[next]?.focus()
  }

  const node = (
    <div
      ref={el}
      role="menu"
      aria-labelledby={labelId}
      data-studio-batch-menu
      data-phase={phase}
      // 展开方位：抽屉外侧 = 在行的右边；清单里 = 行的下方，放不下翻到上方。入场从那一侧、那一角出来
      data-side={pos?.mode === 'out' ? 'right' : pos?.flip ? 'top' : 'bottom'}
      onKeyDown={onKeyDown}
      style={pos?.mode === 'out' ? { top: pos.top, left: pos.left } : { top: pos?.top ?? 0, visibility: pos === null ? 'hidden' : undefined }}
      className={`${pos?.mode === 'out' ? 'fixed' : 'absolute right-2'} ${pos?.mode === 'out' ? 'origin-top-left' : pos?.flip ? 'origin-bottom-right' : 'origin-top-right'} z-popover w-44 rounded-lg bg-surface p-1 shadow-pop animate-pop-in`}
    >
      <div id={labelId} role="presentation" className="flex items-center gap-1.5 px-2 py-1 text-xs tabular-nums text-ink-3">
        {phase === 'running' && <Spinner size={ICON_SIZE.xs} />}
        <span className="truncate">{line}</span>
      </div>
      {items()}
    </div>
  )
  return pos?.mode === 'out' ? createPortal(node, document.body) : node
}
