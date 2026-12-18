import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowUpRight,
  Braces,
  ChevronDown,
  Circle,
  Diamond,
  Hexagon,
  Maximize2,
  MousePointerClick,
  Shapes,
  Slash,
  Pencil2,
  Spline,
  Square,
  Tags,
  Triangle,
  Type,
  Star,
  Arc,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { addSubLabelsWhenReady, useSubLabelStore } from '@/store/subLabelActions'
import { keyOf, type KeyId } from '@/lib/keymap'
import { cn } from '@/lib/utils'
import { isRightOverlay, useUiStore } from '@/store/uiStore'
import { NOTICE_FIT_ROOM, TOOLBAR_FIT_CLEARANCE, useViewportStore } from '@/store/viewportStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import { fitStage } from '@/store/zoomToSelection'
import { PresetsDialog } from './PresetsDialog'
import { QuickLayoutButton } from './QuickLayoutButton'
import { Button } from './ui/Button'
import { Menu, MenuItem, MenuRadioGroup, MenuRadioItem, MenuSeparator } from './ui/Menu'
import { Tip } from './ui/Tooltip'

/**
 * 画布底部的浮动工具条（2026-09-30 重设计 A1）：〔选择 / 文字 / 标注 ▾〕| 〔序号 / 适应〕——前一组是工具
 * （模式，32 圆形图标钮），后一组是一次性动作（28 带字 ghost 钮），2026-10-07 设计审计 §10.1 起用竖线分开。
 * 它们此前住在顶栏中段与右段；搬家不改行为：快捷键（V / T / A / R / O / L / ⌘1）、`data-tool`、
 * `data-fit-canvas` 这些钩子都跟着元素走。
 *
 * 单图编辑与多图排版都出现（2026-10-21：单图编辑的舞台也画这张画布上的标注 / 文字 / 形状，可以画、可以选）。
 */

/**
 * 浮动工具条此刻是否显示；底部的 toast / HUD 据此抬高自己（工具条占掉画布底边 12 + 40 = 52，
 * 再留 12 的缝：抬到 bottom-16）
 */
export function useCanvasToolbarVisible(): boolean {
  return true
}

/**
 * 标注形状收进一个菜单：**一张列表、一种属性**——八种都是「拖着画出来」的工具（单击不拖 = 落一个默认尺寸，
 * 见 `canvas/interactions.startDraw` 的 `DEFAULT_DRAW`）。2026-11-14 之前三角形 / 菱形 / 多边形 / 大括号单列在
 * 「插入形状」一段、点一下在画布中心落一个，与上面的拖画工具是两种行为，用户说「层级非常不明晰」，合成一段。
 * 名字走 common:objectType / common:shape，这里只留图标与快捷键（有键位的才有）。
 * 钢笔不在这里：它画的是自由路径（多次点击的状态机），与形状不是一种东西，工具条上单独一格。
 */
type MarkTool = 'arrow' | 'line' | 'rect' | 'ellipse' | 'triangle' | 'diamond' | 'polygon' | 'star' | 'brace' | 'arc'

const MARK_TOOLS: { tool: MarkTool; icon: typeof Type; key?: KeyId }[] = [
  { tool: 'arrow', icon: ArrowUpRight, key: 'toolArrow' },
  { tool: 'line', icon: Slash, key: 'toolLine' },
  { tool: 'rect', icon: Square, key: 'toolRect' },
  { tool: 'ellipse', icon: Circle, key: 'toolEllipse' },
  { tool: 'triangle', icon: Triangle },
  { tool: 'diamond', icon: Diamond },
  { tool: 'polygon', icon: Hexagon },
  { tool: 'star', icon: Star },
  { tool: 'brace', icon: Braces },
  { tool: 'arc', icon: Arc },
]

/**
 * 画布工具的显示名：箭头是对象类型，其余是形状。
 *
 * 两个分支各自收窄成自己的字面量联合——模板 key 的静态展开按参数类型走，
 * 混在一个 `Exclude<Tool,'select'>` 里会让提取器要求 `shape.arrow`、
 * `objectType.rect` 这类不存在的条目。
 */
const markToolKey = (tool: MarkTool): string => (tool === 'arrow' ? objectTypeKey(tool) : shapeKey(tool))

const objectTypeKey = (tool: 'arrow') => `common:objectType.${tool}`
const shapeKey = (tool: Exclude<MarkTool, 'arrow'>) => `common:shape.${tool}`

export function CanvasToolbar() {
  const visible = useCanvasToolbarVisible()
  // 单图编辑的取景铺满舞台，底边还要给通知轨留一行（见 `NOTICE_FIT_ROOM`）；排版里页面居中，不用
  const single = useWorkspaceStore((s) => s.mode === 'fast_edit')
  // 适应取景据此给底部让位：与显示判据是同一个值，不另判
  useEffect(() => {
    useViewportStore
      .getState()
      .setFitBottomClear(visible ? TOOLBAR_FIT_CLEARANCE + (single ? NOTICE_FIT_ROOM : 0) : 0)
    return () => useViewportStore.getState().setFitBottomClear(0)
  }, [visible, single])
  return visible ? <Bar /> : null
}

function Bar() {
  const { t } = useTranslation(['workspace', 'common'])
  const subLabelBusy = useSubLabelStore((s) => s.busy)
  const tool = useUiStore((s) => s.tool)
  const setTool = useUiStore((s) => s.setTool)
  const [presetsOpen, setPresetsOpen] = useState(false)
  const activeMark = MARK_TOOLS.find((m) => m.tool === tool)
  // 属性栏以覆盖层开着（< 1280 且没固定）时盖住画布右边一段：工具条在剩下看得见的那段里居中、宽度也只用那段，
  // 否则工具一多（钢笔）右端的「适应画布」就钻到属性栏底下点不着
  const coveredRight = useUiStore((s) => (s.rightOpen && isRightOverlay(s) ? s.rightWidth : 0))
  // 钢笔 / 铅笔那一格：正在用哪一把；都没在用时显示上次用的（快捷键切过去的也算）
  const [lastPathTool, setLastPathTool] = useState<'pen' | 'pencil'>('pen')
  const pathTool = tool === 'pen' || tool === 'pencil' ? tool : null
  useEffect(() => {
    if (pathTool) setLastPathTool(pathTool)
  }, [pathTool])
  const shownPathTool = pathTool ?? lastPathTool
  const ActiveMark = activeMark?.icon

  // 动作按钮的字窄于 900 收成只有图标（名字仍在 aria-label 与读屏里）：画布窄时工具条不许比画布还宽。
  // 窗口够宽、但看得见的那段画布放不下带字的整条时（属性栏覆盖层开着、高级版多了「一键排版」、字体偏宽）
  // 同样收成图标——按工具条**实际**放不放得下判断，不只看窗口宽度；否则右端几颗钻到属性栏底下点不着。
  const barRef = useRef<HTMLDivElement>(null)
  const [compact, setCompact] = useState(false)
  const compactRef = useRef(false)
  /** 带字时整条的自然宽度：收起后用它判断能不能再展开（不来回跳） */
  const fullWidth = useRef(0)
  useLayoutEffect(() => {
    const bar = barRef.current
    const host = bar?.parentElement
    if (!bar || !host) return
    const set = (v: boolean) => {
      compactRef.current = v
      setCompact(v)
    }
    const check = () => {
      if (!compactRef.current) {
        if (bar.scrollWidth > bar.clientWidth + 0.5) {
          fullWidth.current = bar.scrollWidth
          set(true)
        }
      } else if (host.clientWidth - coveredRight - 24 >= fullWidth.current) {
        set(false)
      }
    }
    check()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(check)
    ro.observe(host)
    ro.observe(bar)
    // 授权状态晚到时「一键排版」才出现：条被 max-width 卡住、自身尺寸不变，只能看子树变化
    const mo = new MutationObserver(check)
    mo.observe(bar, { childList: true, subtree: true })
    return () => {
      ro.disconnect()
      mo.disconnect()
    }
  }, [coveredRight])
  // `data-toolbar-label`：动作钮名字那层的稳定锚点（测试量收起状态用；值 = 当前是否收成图标）
  const label = (text: string) => (
    <span data-toolbar-label={compact ? 'compact' : 'full'} className={compact ? 'sr-only' : 'max-[899px]:sr-only'}>
      {text}
    </span>
  )

  /**
   * 工具条的方向键（ARIA toolbar 模式，2026-10-07 设计审计 §10.1）：焦点在条里时 ←/→/Home/End 在按钮之间挪，
   * 不冒到全局（`preventDefault` = `arrowOwnedByWidget` 认领，不推画布上的选中对象）。
   * 鼠标点工具**不拿焦点**（`onMouseDown` 拦默认）：点完「选择」接着按方向键是在微调对象，不是在条里漫游。
   */
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return
    const items = [...e.currentTarget.querySelectorAll<HTMLElement>('[data-toolbar-item]:not(:disabled)')]
    const i = items.indexOf(document.activeElement as HTMLElement)
    if (i < 0) return
    const next =
      e.key === 'Home'
        ? 0
        : e.key === 'End'
          ? items.length - 1
          : (i + (e.key === 'ArrowLeft' ? -1 : 1) + items.length) % items.length
    e.preventDefault()
    items[next].focus()
  }
  const noFocusOnPointer = (e: MouseEvent) => e.preventDefault()

  return (
    <div
      // `data-canvas-toolbar`：浮动工具条的稳定机器标识（e2e 量它的盒子，不认 role / 文案）
      data-canvas-toolbar
      ref={barRef}
      role="toolbar"
      aria-label={t('workspace:canvasTools.label')}
      aria-orientation="horizontal"
      onKeyDown={onKeyDown}
      // 底边居中角位，12px 内距（四个角位同一档，2026-10-07 设计审计 §10.1）。工具钮 32 + p-1 = 40 高，
      // 顶边离舞台底边 52——与 TOOLBAR_FIT_CLEARANCE（52 + 8 的缝）对上
      style={
        coveredRight
          ? { left: `calc((100% - ${coveredRight}px) / 2)`, maxWidth: `calc(100% - ${coveredRight}px - 1.5rem)` }
          : undefined
      }
      data-capsule
      className="pointer-events-auto absolute bottom-3 left-1/2 z-canvas-chrome flex max-w-[calc(100%-1.5rem)] -translate-x-1/2 items-center gap-0.5 rounded-full glass-chrome p-1 shadow-pop"
    >
      {/* 工具（模式）：32 圆形图标钮，名字在气泡与读屏里；激活 = 墨色实底 + 实心图标 + aria-pressed
          （2026-10-07 设计审计 §10.1）。此前与一次性动作同为 28 的带字钮、激活只是一层 10% 灰 */}
      <Tip label={t('workspace:canvasTools.select')} shortcut={keyOf('toolSelect')}>
        <Button
          size="icon-lg"
          active={tool === 'select'}
          aria-pressed={tool === 'select'}
          data-tool="select"
          data-toolbar-item
          onMouseDown={noFocusOnPointer}
          onClick={() => setTool('select')}
          aria-label={t('workspace:canvasTools.select')}
          className={toolClass(tool === 'select')}
        >
          <MousePointerClick size={ICON_SIZE.md} filled={tool === 'select'} />
        </Button>
      </Tip>

      <Tip label={t('common:objectType.text')} shortcut={keyOf('toolText')}>
        <Button
          size="icon-lg"
          active={tool === 'text'}
          aria-pressed={tool === 'text'}
          // 稳定定位（e2e / 引导）：不认 aria-label 文案
          data-tool="text"
          data-toolbar-item
          onMouseDown={noFocusOnPointer}
          onClick={() => setTool(tool === 'text' ? 'select' : 'text')}
          aria-label={t('common:objectType.text')}
          className={toolClass(tool === 'text')}
        >
          <Type size={ICON_SIZE.md} filled={tool === 'text'} />
        </Button>
      </Tip>

      <Menu
        width={188}
        align="center"
        // 鼠标打开、点了「插入形状」：焦点留在打开前那里，不落回这颗钮上——否则接着按 ← / → 是在工具条里
        // 换焦点，推不动刚插入的形状（Codex #833）。键盘打开的照旧回到这颗钮
        pointerKeepsFocus
        trigger={
          <Button
            size="icon-lg"
            active={!!activeMark}
            aria-pressed={!!activeMark}
            data-toolbar-item
            data-tool-menu="annotate"
            onMouseDown={noFocusOnPointer}
            aria-label={t('workspace:topbar.annotate')}
            // 带一个下拉记号，比纯图标钮宽一点；仍是 32 高的圆端
            className={cn('w-auto gap-0.5 px-2', toolClass(!!activeMark))}
          >
            {ActiveMark ? <ActiveMark size={ICON_SIZE.md} filled /> : <Shapes size={ICON_SIZE.md} />}
            <ChevronDown size={ICON_SIZE.xs} className={activeMark ? undefined : 'text-ink-3'} />
          </Button>
        }
      >
        {/* 四把工具是一组互斥取值：当前那把带勾（MenuRadioGroup），不再靠图标换个颜色
            说「选中的是我」——同一张菜单里图标的深浅还要兼职表示别的（2026-09-15 打磨 T6）。
            图标走 `MenuItem.icon` 这个唯一出处，不手写 span + 自定色 */}
        <MenuRadioGroup
          value={activeMark?.tool ?? ''}
          onValueChange={(v) => setTool(tool === v ? 'select' : (v as MarkTool))}
        >
          {MARK_TOOLS.map(({ tool: mark, icon: Icon, key }) => (
            <MenuRadioItem key={mark} value={mark} icon={Icon} shortcut={key ? keyOf(key) : undefined} data-mark-tool={mark}>
              {t(markToolKey(mark))}
            </MenuRadioItem>
          ))}
        </MenuRadioGroup>
        <MenuSeparator />
        <MenuItem data-perf-open-presets onSelect={() => setPresetsOpen(true)}>{t('workspace:topbar.presets')}</MenuItem>
      </Menu>
      <PresetsDialog open={presetsOpen} onClose={() => setPresetsOpen(false)} />

      {/*
        钢笔与铅笔（ADR 0185 M1 / M8）：画自由路径的两把工具收在同一格（与「标注 ▾」同一个做法，不多一颗一级按钮）。
        格子上显示正在用的那把；都没在用时显示上次用的（缺省钢笔）
      */}
      <Menu
        width={188}
        align="center"
        pointerKeepsFocus
        trigger={
          <Button
            size="icon-lg"
            active={pathTool === 'pen' || pathTool === 'pencil'}
            aria-pressed={tool === 'pen' || tool === 'pencil'}
            data-toolbar-item
            data-tool-menu="path"
            data-tool={shownPathTool}
            onMouseDown={noFocusOnPointer}
            aria-label={t('workspace:canvasTools.pathTools')}
            className={cn('w-auto gap-0.5 px-2', toolClass(tool === 'pen' || tool === 'pencil'))}
          >
            {shownPathTool === 'pencil' ? (
              <Pencil2 size={ICON_SIZE.md} filled={tool === 'pencil'} />
            ) : (
              <Spline size={ICON_SIZE.md} filled={tool === 'pen'} />
            )}
            <ChevronDown size={ICON_SIZE.xs} className={tool === 'pen' || tool === 'pencil' ? undefined : 'text-ink-3'} />
          </Button>
        }
      >
        <MenuRadioGroup
          value={tool === 'pen' || tool === 'pencil' ? tool : ''}
          onValueChange={(v) => {
            const next = v as 'pen' | 'pencil'
            setLastPathTool(next)
            setTool(tool === next ? 'select' : next)
          }}
        >
          <MenuRadioItem value="pen" icon={Spline} shortcut={keyOf('toolPen')} data-path-tool="pen">
            {t('workspace:canvasTools.pen')}
          </MenuRadioItem>
          <MenuRadioItem value="pencil" icon={Pencil2} shortcut={keyOf('toolPencil')} data-path-tool="pencil">
            {t('workspace:canvasTools.pencil')}
          </MenuRadioItem>
        </MenuRadioGroup>
      </Menu>

      {/* 工具（模式）与一次性动作之间一道竖线：前者按下去「换了一种状态」，后者「做一件事就完」 */}
      <span aria-hidden className="mx-1 h-5 w-px shrink-0 bg-border" />

      {/* 一次性动作：28 高的带字 ghost 钮 */}
      <Tip label={t('workspace:topbar.subLabelsTip')}>
        <Button
          size="md"
          data-toolbar-item
          data-sub-labels
          onMouseDown={noFocusOnPointer}
          loading={subLabelBusy}
          disabled={subLabelBusy}
          onClick={() => void addSubLabelsWhenReady()}
          aria-label={t('workspace:topbar.addSubLabels')}
        >
          <Tags size={ICON_SIZE.sm} />
          {label(t('workspace:canvasTools.subLabels'))}
        </Button>
      </Tip>

      <QuickLayoutButton label={label} noFocusOnPointer={noFocusOnPointer} />

      <Tip label={t('workspace:topbar.fitCanvas')} shortcut={keyOf('zoomFit')}>
        <Button
          size="md"
          data-toolbar-item
          onMouseDown={noFocusOnPointer}
          onClick={fitStage}
          aria-label={t('workspace:topbar.fitCanvas')}
          // e2e 的稳定锚点（选择器不认 aria-label / 文案，web/AGENTS.md）
          data-fit-canvas
        >
          <Maximize2 size={ICON_SIZE.sm} />
          {label(t('workspace:canvasTools.fit'))}
        </Button>
      </Tip>
    </div>
  )
}

/** 工具钮的激活态：墨色实底 + surface 字（与主按钮同一对颜色），盖过 `active` 那层 10% 灰 */
const toolClass = (on: boolean) => (on ? 'bg-ink text-surface hover:bg-ink/90' : 'text-ink-2 hover:text-ink')
