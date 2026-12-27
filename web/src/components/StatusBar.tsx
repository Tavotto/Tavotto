import { Fragment, useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { perfCount } from '@/perf/core'
import { useTranslation } from 'react-i18next'
import { Check, CircleAlert, Copy, Info, Lightbulb, MessageSquare, X } from '@/components/ui/icons'
import { Button } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Spinner } from '@/components/ui/Spinner'
import { SwapText } from '@/components/ui/SwapText'
import { MiddleEllipsis, PathSentence } from '@/components/ui/MiddleEllipsis'
import { runUndoRedo } from '@/hooks/useKeyboard'
import { ANCHORED_HINTS, hintDismissTimer, isCardHint, useHintStore } from '@/lib/onboarding/hints'
import { literal, msg, t as translate, type UiMessage } from '@/i18n'
import { useFormatMessage } from '@/i18n/react'
import type { DismissTimer } from '@/lib/dismissTimer'
import { DURATION, usePresence } from '@/lib/motion'
import { ALT, MOD, cn } from '@/lib/utils'
import { useCanvasToolbarVisible } from './CanvasToolbar'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { adoptedDismissTimer, useEnvStore, type AdoptedEnvironment, type ManagedInstallNotice } from '@/store/envStore'
import { listJoin } from '@/i18n/format'
import {
  autofillDismissTimer,
  useScriptInputStore,
  type AutofillNotice,
} from '@/store/scriptInputStore'
import { isRightOverlay, statusDismissTimer, useUiStore, type StatusTone } from '@/store/uiStore'
import { userEnvironmentName } from '@/lib/userEnvironmentText'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useWorkspaceStore } from '@/store/workspace'
import { useExitNoticeStore } from '@/store/exitNoticeStore'
import { useNoticeRailStore } from '@/store/noticeRailStore'
import { useRailClearance } from './railClearance'
import { stackOrder, useToastStack } from './toastStack'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { restartEngineFromCard } from '@/lib/exitNotices'
import { useContactStore } from '@/store/contactStore'
import { useReviewStore } from '@/store/reviewStore'
import { openReviewShare } from '@/store/reviewNav'
import { reviewCapsuleShown } from '@/lib/reviewPlacement'

/**
 * 底部不再有常驻状态栏。这里是两块按需出现的浮层：
 * - CanvasHud：左下角，**只有工具提示**（非选择工具激活时）。拖动中的几何读数（W × H / X, Y / Δ）
 *   2026-10-07 起贴着选区画（`canvas/MeasureChip`），不在左下角——此前移动时这里报的还是指针坐标；
 * - NotificationRail：状态 / 操作提示 / 「刚为编辑加入」等几种通知同一条轨（二审 D1）；带 aria-live。
 * 两者都挂在画布列内部，不占布局高度。
 */

/** 通知轨同时在屏的条数上限（UI 2.0 规格：最多 3 条） */
const RAIL_MAX = 3

/**
 * 工具提示：落在画布上就是浮层——单行浮动条 = 胶囊 + `shadow-pop`、不画实色边（浮动外观三档，
 * 2026-10-07 设计审计 §10.1；此前是圆角 10 的方盒，与同一角落的 toast 两种浮盒）。
 */
const HUD_BOX =
  'inline-flex min-h-7 max-w-full items-center rounded-full glass-chrome px-3 py-1 text-sm text-ink-2 shadow-pop'

/** 工具提示与它上方 / 下方那条通知之间留的缝（px） */
export const HUD_NOTICE_GAP = 12

/**
 * 工具提示要不要为底部通知轨让位、让多少：轨上有在场通知（`noticeTop` = 最上面那条的顶边，窗口坐标）时，提示整块抬到
 * 那条通知的上方——两者同在画布底边、都居中，不让位就叠在一起
 * （2026-11-14 实测：文字工具 300px、钢笔 388px 的提示在 708px 宽的画布里都被「问题」提示卡压住）。
 * 回的是 `bottom`（px，相对提示所在的定位容器）；没有通知 / 量不到容器 = null（按工具条位置的缺省落）。纯函数，用例直接喂数。
 */
export function hudLift(noticeTop: number | null, containerBottom: number | null): number | null {
  if (noticeTop == null || containerBottom == null) return null
  return Math.max(0, containerBottom - noticeTop + HUD_NOTICE_GAP)
}

export function CanvasHud() {
  perfCount('render.CanvasHud')
  const { t } = useTranslation('workspace')
  const kind = useInteractionStore((s) => s.kind)
  const nudge = useInteractionStore((s) => s.nudge)
  const tool = useUiStore((s) => s.tool)
  const toolbarUp = useCanvasToolbarVisible()
  const noticeTop = useNoticeRailStore((s) => s.top)
  const ref = useRef<HTMLDivElement>(null)
  // 定位容器的底边（窗口坐标）：通知轨的顶边是窗口坐标，换成相对容器的 bottom 要它。窗口尺寸变了重量
  const [containerBottom, setContainerBottom] = useState<number | null>(null)

  // 拖动 / 微调进行中不说工具提示：那时读数在选区旁边（MeasureChip），底部安静
  const interacting = kind !== 'none' || !!nudge
  const hint = !interacting && tool !== 'select' ? t(`toolHint.${tool}`, { alt: ALT, mod: MOD }) : null

  useLayoutEffect(() => {
    const measure = () => {
      const parent = ref.current?.offsetParent
      setContainerBottom(parent ? Math.round(parent.getBoundingClientRect().bottom) : null)
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [hint, noticeTop])

  if (!hint) return null
  const lift = hudLift(noticeTop, containerBottom)

  return (
    <div
      ref={ref}
      data-canvas-hud
      data-hud-lifted={lift != null || undefined}
      // 与底部工具条、通知轨同一条中线；画布底部有浮动工具条时抬到它上面去（读数 / 提示与工具条同在底边会叠在一起）；
      // 底部通知轨有通知时再抬到通知上方（`hudLift`）。窄画布里长提示折行，不越过画布右边
      className={cn(
        'pointer-events-none absolute inset-x-3 z-sticky flex flex-col items-center',
        lift == null && (toolbarUp ? 'bottom-16' : 'bottom-3'),
      )}
      style={lift != null ? { bottom: lift } : undefined}
      aria-hidden
    >
      <p className={HUD_BOX}>{hint}</p>
    </div>
  )
}

/**
 * 一条通知的形态。几种来源共用（二审 D1）：
 *   - 普通的（状态 / 提示 / 加入说明……）：图标 + 一句话 + 至多一个动作 / 关闭，**胶囊**（单行浮动条，
 *     浮动外观三档，2026-10-07 设计审计 §10.1）；
 *   - 错误：**也是胶囊**（2026-10-13，用户：「这个弹窗好丑，也要做成胶囊形状的」）——danger 图标 +
 *     「这一步没有完成：」+ 原因一行（放不下就截断，全文在 title）+「复制详情」图标钮 + 关闭。
 *     报错原文常常很长（路径、后端给的句子），读全文靠悬停与复制，不再把面板撑成三四行。
 *     此前（2026-10-07 设计审计 §10.1）是圆角 12 的多行面板 + 左侧一道红色竖条。
 *
 * 会自己走的那几种带着各自的 `timer`：指针停在上面、焦点落在它的按钮上就不走表
 * （宪法第二十三节）。按住的原因记在 ref 里，**卸载时一并放开**——用户点 × 把它关掉时指针还在
 * 上面，pointerleave 不会再来一次，不放开的话下一条状态永远不走。
 */
function Toast({
  tone,
  icon,
  text,
  copyDetail,
  action,
  secondaryAction,
  onClose,
  closeLabel,
  state,
  timer,
  order,
  passing,
  plain,
  note,
  subline,
  details,
  file,
  ...rest
}: {
  tone: 'info' | 'error' | 'hint'
  icon: ReactNode
  text: string
  /** 错误胶囊「复制详情」在句子后多带的一行 */
  copyDetail?: string
  action?: { label: string; onClick: () => void; loading?: boolean }
  /** 排在 action 后面的第二个动作（同一种幽灵按钮） */
  secondaryAction?: { label: string; onClick: () => void }
  onClose?: () => void
  closeLabel?: string
  state: 'open' | 'closed'
  /** 自动收起的计时器；不自己走的那种（错误、加入说明）不传 */
  timer?: DismissTimer
  /** 出现的先后（越新越大）；与 `passing` / 语气一起定谁在最前面（`stackOrder`） */
  order: number
  /** 到时自己走、没有动作钮的提示（普通状态、操作提示）：可以短暂排在错误前面 */
  passing?: boolean
  /** error 语气但正文是一句固定的话（没有「这一步没有完成：原因」，没有复制详情）——引擎修复卡用 */
  plain?: boolean
  /** 折叠的补充一句：默认不占位，悬停（title）与读屏可得——卡片默认只露一句话 + 一个主按钮 */
  note?: string
  /** 主句下面一行灰字（一键排版的补充说明）：同一枚胶囊里，不另起一块 */
  subline?: string | { sentence: (slot: string) => string; path: string }
  /** 「详情」：第二行点不下的整张清单，点开后在同一张卡里一项一行 */
  details?: { label: string; items: string[]; open: boolean; onToggle: () => void }
  /** 主句里的文件名：带清单的卡片里不从名字中间折行 */
  file?: string
} & Record<`data-${string}`, string | undefined>) {
  const held = useRef(new Set<string>())
  const grip = (reason: string) => {
    if (!timer) return
    held.current.add(reason)
    timer.hold(reason)
  }
  const drop = (reason: string) => {
    if (!timer) return
    held.current.delete(reason)
    timer.release(reason)
  }
  useEffect(
    () => () => {
      for (const reason of held.current) timer?.release(reason)
      held.current.clear()
    },
    [timer],
  )
  const error = tone === 'error'
  // 带第二行的错误提示（「怎么做」必须读得全）：两行都折行不截断，四个操作同一条中线，窄窗口整组落到下一行
  const tall = error && !plain && typeof subline === 'string'
  const listed = !!details?.open
  // 一句一行的几句提示，或带清单：排成多行卡片，不做成大胶囊
  const stacked = !error && (text.includes('\n') || (typeof subline === 'string' && subline.includes('\n')))
  // 带清单的提示收起和展开是同一张卡：首行钉住，展开只往下长
  const card = !!details || stacked
  const row = (
    <>
      {tall ? (
        <div className="flex min-w-0 flex-1 basis-72 items-center gap-2">
          <span className="flex shrink-0">{icon}</span>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5 [overflow-wrap:anywhere]">
            {/* 全角引号自带半个字的左侧空白：往外挪半格，两行的笔画才对齐（WebKit 没有 text-spacing-trim） */}
            <SwapText
              className={cn('min-w-0 text-balance [text-spacing-trim:space-all]', text.startsWith('「') && '[text-indent:-0.5em]')}
              text={text}
            />
            <span data-toast-subline="" className="min-w-0 text-balance text-xs leading-4 text-ink-2">
              <Sentences text={subline} />
            </span>
          </div>
        </div>
      ) : (
        <span className="flex shrink-0">{icon}</span>
      )}
      {tall ? (
        <CopyDetailsButton text={`${text}\n${subline}`} copyDetail={copyDetail} />
      ) : error && !plain ? (
        <ErrorBody text={text} copyDetail={copyDetail} />
      ) : (
        /* 同一条 toast 换文字时原位换（旧字退、新字进），不硬切 */
        subline || details ? (
          <div className="flex min-w-0 flex-1 flex-col py-0.5">
            <SwapText className="min-w-0" text={text} keep={details ? file : undefined} />
            {subline && (
              <span data-toast-subline="" className={cn('min-w-0 whitespace-pre-line text-xs leading-4 text-ink-2', (details || stacked) && 'text-pretty')}>
                {typeof subline === 'string' ? subline : <PathSentence sentence={subline.sentence} path={subline.path} />}
              </span>
            )}
          </div>
        ) : (
          // 几条提示合成一条时一句一行
          <SwapText className={cn('min-w-0 flex-1', text.includes('\n') && 'whitespace-pre-line')} text={text} />
        )
      )}
      {details && (
        <Button
          variant="ghost"
          size="sm"
          className="shrink-0 text-ink"
          data-toast-details=""
          aria-expanded={details.open}
          onClick={details.onToggle}
        >
          {details.label}
        </Button>
      )}
      {action && (
        <Button
          variant="ghost"
          size="sm"
          className="shrink-0 text-ink"
          data-toast-action=""
          onClick={action.onClick}
          loading={action.loading}
        >
          {action.label}
        </Button>
      )}
      {action && secondaryAction && (
        <Button
          variant="ghost"
          size="sm"
          className="shrink-0 text-ink"
          data-toast-action-secondary=""
          onClick={secondaryAction.onClick}
        >
          {secondaryAction.label}
        </Button>
      )}
      {onClose && (
        <Button
          size="icon-xs"
          onClick={onClose}
          aria-label={closeLabel}
          className="shrink-0 text-ink-3 hover:text-ink"
        >
          <X size={ICON_SIZE.sm} />
        </Button>
      )}
    </>
  )
  return (
    <div
      {...rest}
      data-state={state}
      // 退场保活期间不可点 / 不可聚焦（旧 toast 的动作还会触发回调）
      inert={state === 'closed'}
      data-toast-layout="pill"
      data-toast-tone={tone}
      title={note}
      onPointerEnter={() => grip('pointer')}
      onPointerLeave={() => drop('pointer')}
      onFocus={() => grip('focus')}
      onBlur={(e: FocusEvent<HTMLDivElement>) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) drop('focus')
      }}
      style={{ order: stackOrder(order, { passing, urgent: error && plain, error }) }}
      // 胶囊里的动作钮跟着取全圆（buttonClass 的 in-data-capsule），内外同心
      data-capsule
      className={cn(
        // 浮层不画实色 border（宪法第一节）：环在 shadow-pop 里。字 12 / ink（2026-09-15 打磨 N2）。
        // 一种高度 36：带动作的那条由 28 的按钮 + py 4 撑到 36，不带动作的靠 min-h 补齐（N3）
        'pointer-events-auto relative flex min-h-9 min-w-0 max-w-[min(560px,100%)] items-center gap-2 rounded-full py-1 pl-3.5 text-sm text-ink shadow-pop',
        // 右侧留白按最后一件算，看上去与左边的 14 相等：文字 14；× 的图形在 20 的钮里已缩进 4；动作钮自带内边距
        onClose ? 'pr-2.5' : action ? 'pr-1' : 'pr-3.5',
        tall && 'max-w-[min(640px,100%)] flex-wrap justify-end gap-y-0.5 rounded-panel py-2',
        // 多行卡片：圆角按卡片走，图标与按钮钉在第一行的中线上（展开清单时它们不挪位）
        stacked && 'max-w-[min(640px,100%)]',
        card && 'rounded-panel py-2',
        stacked &&
          !details &&
          'items-start [&>[aria-label]]:mt-0.5 [&>[data-toast-action]]:-mt-0.5 [&>[data-toast-details]]:-mt-0.5 [&>span:first-child]:mt-1',
        details && 'flex-col items-stretch gap-0',
        'toast-stack',
        // 画布浮层玻璃（宪法第二十二节）；错误 toast 常驻到用户关掉、要完整读完，保持实底
        error ? 'bg-surface' : 'glass-chrome',
        'data-[state=open]:animate-rise-in data-[state=closed]:animate-rise-out',
      )}
    >
      {details ? (
        // 首行自成一行：清单出现与否都不参与它的排版。图标、按钮与首行文字同一条中线
        // （文字中线 = py 2 + 行高 16 / 2；28 的钮上下各收 4（不撑高单行的卡）、20 的 × 不偏移、图标装进同样高的盒子）
        <div
          data-toast-row=""
          className="flex items-start gap-2 [&>[aria-label]]:mt-0 [&>[data-toast-action]]:-my-1 [&>[data-toast-details]]:-my-1 [&>span:first-child]:mt-0.5 [&>span:first-child]:h-4 [&>span:first-child]:items-center"
        >
          {row}
        </div>
      ) : (
        row
      )}
      {listed && (
        // 清单占满卡片内容宽度（左缘与正文对齐）。contain 只管内容不管外边距：边距放在里层，长名字和清单都不撑宽卡片
        <div className="[contain:inline-size]">
          <ul data-toast-list="" className="mt-2 mr-1 ml-6 max-h-40 overflow-y-auto border-t border-line pt-1.5 text-xs leading-5 text-ink-2">
            {details!.items.map((item) => (
              <li key={item} className="flex min-w-0">
                <MiddleEllipsis text={item} className="flex-1" />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

/** 错误 toast 的正文（胶囊里的一行）：只有原因那一句，不加前缀（红色图标已经说了「没成」）；放不下才截断，全文在 title 与「复制详情」里 */
function ErrorBody({ text, copyDetail }: { text: string; copyDetail?: string }) {
  return (
    <div className="flex min-w-0 flex-1 items-center gap-1.5">
      {/* 截断落在里层且是块级：行内的 span 上 overflow / text-overflow 不生效，长路径会穿到按钮底下（Codex #995） */}
      <SwapText className="min-w-0 flex-1" textClassName="block truncate text-ink-2" text={text} title={text} />
      <CopyDetailsButton text={text} copyDetail={copyDetail} />
    </div>
  )
}

/** 按整句换行：一句放得下就不从句中折。单句仍交给外层均衡断行；不用后行断言（旧版 WebKit 不认）。 */
function Sentences({ text }: { text: string }) {
  const parts = text.match(/.+?(?:。|[.!?](?=\s|$)|$)\s*/gs)
  if (!parts || parts.length < 2) return text
  return parts.map((part, i) => (
    <Fragment key={i}>
      <span className="inline-block text-pretty">{part.trimEnd()}</span>
      {part.slice(part.trimEnd().length)}
    </Fragment>
  ))
}

function CopyDetailsButton({ text, copyDetail }: { text: string; copyDetail?: string }) {
  const { t } = useTranslation('workspace')
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const id = setTimeout(() => setCopied(false), 1500)
    return () => clearTimeout(id)
  }, [copied])
  return (
    <Button
      size="icon-xs"
      aria-label={t(copied ? 'status.copiedDetails' : 'status.copyDetails')}
      title={t(copied ? 'status.copiedDetails' : 'status.copyDetails')}
      data-copy-details
      className="shrink-0 text-ink-3 hover:text-ink"
      onClick={() => {
        void navigator.clipboard?.writeText(copyDetail ? `${text}\n${copyDetail}` : text).then(
          () => setCopied(true),
          () => {},
        )
      }}
    >
      {copied ? <Check playIn size={ICON_SIZE.sm} aria-hidden /> : <Copy size={ICON_SIZE.sm} aria-hidden />}
    </Button>
  )
}

/**
 * 状态 toast 的图标按语气取（`StatusTone`，2026-10-07 审计 P0）：只有报告「做成了」的那句打 ✓，
 * 进行中的转圈（与 `Button` 忙碌态同一个 Spinner），其余中性的一句给 Info——此前
 * 「正在构建…」也打勾。颜色除错误外都是 ink-3：图标只分语气，不抢字的戏；错误用 danger 锚点。
 */
function StatusIcon({ tone }: { tone: StatusTone }) {
  if (tone === 'error') return <CircleAlert playIn size={ICON_SIZE.sm} className="shrink-0 text-danger" aria-hidden />
  if (tone === 'done') return <Check playIn size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />
  if (tone === 'progress')
    return <Spinner size={ICON_SIZE.sm} className="text-ink-3" aria-hidden />
  return <Info playIn size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />
}

/**
 * 通知轨里每条的「出现先后」（越新越大）：轨按它排（CSS `order`，DOM 顺序不动——读屏区与退场动画都不受影响），
 * **最新的一条最靠近底边**（2026-10-07 设计审计 §10.1；此前按来源写死顺序，新来的状态有时排在旧提示上面）。
 * 身份变了（新的一条状态 / 新的提示 token）才算新的一条；同一条换字不挪位置。
 */
function useArrivalOrder() {
  const seq = useRef(0)
  const seen = useRef(new Map<string, { id: unknown; n: number }>())
  return (slot: string, id: unknown): number => {
    if (id == null || id === false) return 0
    const cur = seen.current.get(slot)
    if (cur && cur.id === id) return cur.n
    const n = ++seq.current
    seen.current.set(slot, { id, n })
    return n
  }
}

/**
 * 通知轨：底部居中一列，宽 ≤ 360，**最多三条**叠着（新的在下、靠近底边；旧的顺延到上面；2026-10-16 UI 2.0 由两条放宽到三条），
 * 三种来源同一种盒子（2026-09-14 二审 D1）：
 *   - 状态（`uiStore.status`）：普通状态 4.5s 自己走，错误保留到用户关闭；
 *   - 操作提示（`useHintStore`）：可关、到时自己走；
 *   （「自己走」的表在指针停在上面、焦点在它的按钮上、页面不可见时都停——`lib/dismissTimer`）
 *   - 「刚为编辑加入本文档」：带「撤销」动作，加进来的那一次显示、离开快速编辑即消失。
 * 此前三者各占一条轨（状态居中、提示右下、加入说明常驻在上下文栏第二行）——那行常驻说明
 * 存在的理由正是「toast 只有一个槽位、会被『渲染完成』盖掉」。HUD 留在左下：它是读数不是消息。
 * aria-live 的契约不变：状态区 `data-status-live`（e2e 认它，不认 role=status）、错误 assertive；
 * 提示区只有 aria-live 没有 role（`role=status` 全产品只留状态区那一个）。
 */
/**
 * `announceRole`：两个 assertive 播报区默认带 `role="alert"`（工作区里一直如此）。项目选择页另挂一份（引擎退出 /
 * 上次没正常退出的卡片不能等打开项目才看得见），那里传 `null`：只留 `aria-live="assertive"`（读屏照样立刻播报），
 * 不再算作 alert——选择页自己的报错是页面上唯一的 alert（e2e 与读屏的「当前错误」都按它认）。
 */
export function NotificationRail({
  announceRole = 'alert',
  besideInspector = false,
  onPicker = false,
}: {
  announceRole?: 'alert' | null
  /** 挂在项目列表上：画布的「已在新画布里打开 · 撤销」不在这里说 */
  onPicker?: boolean
  /** 挂在工作面板的画布列里（属性栏就在右边）：属性栏以覆盖层开着时让开它盖住的那段 */
  besideInspector?: boolean
} = {}) {
  const railRef = useRef<HTMLDivElement>(null)
  // 每次渲染后量一次在场通知（退场中的不算）最上面那条的顶边，浮动胶囊据此避让（见 `noticeRailStore`）
  // 有模态对话框开着：通知移进 body 的 toast 层压在对话框上面（见 `dialogLayerStore`），不再是画布列里的那一条轨。
  // 压上去的只有对话框自己动作的结果（状态 / 引擎退出 / 带一次性出口的环境与答案提示）；背景性的几条
  // （加入说明、操作提示、作者回信胶囊）在模态期间不画——它们与对话框里的事无关，浮在遮罩上只会打岔，关掉对话框后照常回来
  const overModal = useDialogLayerStore((s) => s.open > 0)
  const modalEpoch = useDialogLayerStore((s) => s.epoch)
  const measureRailTop = () => {
    const tops = [...(overModal ? [] : (railRef.current?.querySelectorAll('[data-toast-layout][data-state="open"]') ?? []))].map((e) =>
      Math.round(e.getBoundingClientRect().top),
    )
    useNoticeRailStore.getState().setTop(tops.length ? Math.min(...tops) : null)
  }
  const underRef = useRef<HTMLDivElement>(null)
  const { stackProps } = useToastStack(railRef, underRef)
  // 「详情」展开的是哪一张清单：放在排叠放的这一层，卡片一变高叠里的几条跟着重排
  const [openList, setOpenList] = useState<string[] | null>(null)
  useEffect(measureRailTop)
  // 顶边是窗口坐标：窗口变高 / 变矮时通知跟着 CSS 底边锚走，渲染却不一定重来——只在渲染后量会留下旧值，
  // 读它的浮动胶囊（工具提示、上下文栏、拖动读数、提示卡）就按旧位置避让、又叠上去。尺寸一变就重量
  const measureRef = useRef(measureRailTop)
  measureRef.current = measureRailTop
  useEffect(() => {
    const onResize = () => measureRef.current()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  useEffect(() => () => useNoticeRailStore.getState().setTop(null), [])
  const { t } = useTranslation('workspace')
  const fmt = useFormatMessage()
  const status = useUiStore((s) => s.status)
  const tone = useUiStore((s) => s.statusTone)
  const statusAction = useUiStore((s) => s.statusAction)
  const statusSecondary = useUiStore((s) => s.statusSecondaryAction)
  const statusCopyDetail = useUiStore((s) => s.statusCopyDetail)
  const statusSubline = useUiStore((s) => s.statusSubline)
  const statusSublinePath = useUiStore((s) => s.statusSublinePath)
  const statusList = useUiStore((s) => s.statusList)
  const statusModalEpoch = useUiStore((s) => s.statusModalEpoch)
  const statusSticky = useUiStore((s) => s.statusSticky)
  // 被最新一条挤开、仍要留在轨上的那一条（`uiStore.besideAfter`）；退场时留最后一份播完
  const beside = useUiStore((s) => s.statusBeside)
  const lastBeside = useRef(beside)
  if (beside) lastBeside.current = beside
  const besidePresence = usePresence(!!beside, DURATION.fast)
  // 退场那 90ms 里 status 已经是 null 了，得把最后一条文案留着播完，
  // 否则会看到一个空壳滑下去。留的是**描述符**，不是翻好的字符串：
  // 退场期间切语言也跟着换。
  const last = useRef<{ status: UiMessage | null; tone: typeof tone; action: typeof statusAction; secondary: typeof statusSecondary; modalEpoch: number; detail: string | null; subline: UiMessage | null; sublinePath: string | null; list: string[] | null; sticky: boolean }>({
    status: null,
    tone: 'info',
    action: null,
    secondary: null,
    modalEpoch: 0,
    detail: null,
    subline: null,
    sublinePath: null,
    list: null,
    sticky: false,
  })
  useEffect(() => {
    if (status) last.current = { status, tone, action: statusAction, secondary: statusSecondary, modalEpoch: statusModalEpoch, detail: statusCopyDetail, subline: statusSubline, sublinePath: statusSublinePath, list: statusList, sticky: statusSticky }
  }, [status, tone, statusAction, statusSecondary, statusModalEpoch, statusCopyDetail, statusSubline, statusSublinePath, statusSticky])
  const shown = status ? { status, tone, action: statusAction, secondary: statusSecondary, modalEpoch: statusModalEpoch, detail: statusCopyDetail, subline: statusSubline, sublinePath: statusSublinePath, list: statusList, sticky: statusSticky } : last.current
  const statusPresence = usePresence(!!status, DURATION.fast)
  // 读屏两区：普通的那句取最新一条；错误那句不论在最新槽还是旁边槽都留在 assertive 区（挪位置不重播）
  const politeStatus = status && tone !== 'error' ? status : null
  const liveError = fmt(status && tone === 'error' ? status : beside?.statusTone === 'error' ? beside.status : null)

  // 带锚点的提示（`ANCHORED_HINTS`）由锚点所在组件自己画，不进这条轨；它仍占 current 的槽位
  // live region 仍取 current（锚点提示的画面由锚点组件画，但读屏照样要听见；锚点组件自己不加 aria-live，免得播两遍）
  const current = useHintStore((s) => s.current)
  // 动画卡（ADR 0177）同理：由 `components/hints/HintCard` 画，轨上不出，活动区照播
  const hint = current && (ANCHORED_HINTS.has(current) || isCardHint(current)) ? null : current
  const hintToken = useHintStore((s) => s.token)
  const dismissHint = useHintStore((s) => s.dismiss)
  const hintText = hint ? t(`hints.${hint}`) : ''
  const liveHintText = current ? t(`hints.${current}`, { alt: ALT, mod: MOD }) : ''
  const toolbarUp = useCanvasToolbarVisible()
  // 属性栏以覆盖层开着（窄窗口 / 中等宽度没固定）时盖住画布右边一段：通知轨与浮动工具条同一个做法
  // （`CanvasToolbar` 的 `coveredRight`），只在看得见的那段里居中。否则 1024 宽的窗口里通知卡右半截
  // 连同「重建」之类的按钮钻到属性栏底下，点不着（nightly QA-WIN-22 实测）
  const coveredRight = useUiStore((s) =>
    besideInspector && s.rightOpen && isRightOverlay(s) ? s.rightWidth : 0,
  )

  // 右下角的准备引导卡 / 角标在场时通知轨让开它（QA 1207 P2-1）：右边界收到卡的左边，放不下就整条抬到卡上方
  const clearance = useRailClearance(!overModal, railRef)
  const railRight = Math.max(coveredRight, clearance && 'right' in clearance ? clearance.right : 0)
  const railBottom = clearance && 'bottom' in clearance ? clearance.bottom : undefined
  const railStyle =
    railRight || railBottom !== undefined
      ? { ...(railRight ? { right: railRight } : {}), ...(railBottom !== undefined ? { bottom: railBottom } : {}) }
      : undefined

  // 「编辑原图」这一次把图加进了文档（此前不在）：说出口，并给撤销；回排版 / 撤销即消失
  // 刚用「数据」画出来的图：说明与「撤销」都并进画布上的那枚「换个画法」胶囊（`RedrawPill`），这里不再弹
  const fromData = useDataFigureStore((s) => s.fresh !== null)
  const justAdded = useWorkspaceStore(
    (s) => s.addedForEdit !== null && s.addedForEdit === s.activePanelId && !fromData && !onPicker,
  )
  // 「撤销」= 撤销加入那一步；只在撤销栈还停在加入那一刻时给（之后再改了别的，撤销撤的就是
  // 别的了）。用户 2026-10-31 拍板写「撤销」（行为与顶栏撤销同一条栈，按钮在提示条里、靠 data 钩子认）
  const addedDepth = useWorkspaceStore((s) => s.addedForEditDepth)
  const historyDepth = useDocumentStore((s) => s.past.length)
  const canvasName = useDocumentStore((s) => s.canvases.find((c) => c.id === s.activeCanvasId)?.name ?? '')
  const canRemoveAdded = justAdded && historyDepth === addedDepth

  /**
   * **最多三条**（二审 D1 定的两条，UI 2.0 放宽到三条：`RAIL_MAX`）。三种来源此前各自 `usePresence`、互不让位，双击素材卡进
   * 快速编辑时实测三条同时在屏（加入说明 + 操作提示 + 「正在构建…」）。
   *
   * 让位顺序：加入说明最高（它带着「移除」这个一次性出口，错过就找不回来），状态次之
   * （它报告的是刚发生的事），**操作提示第一个让**——提示本来就会重来（`hints` 有 seen
   * 记录，没被看见的那条下次还会出），少说一次不丢信息。让位只是不渲染，不调 `dismiss`：
   * 状态那条走完之后提示自己就回来了。
   */
  // 「已改用你的环境」（ADR 0079）：与加入说明同一档——它带着「改回」这个一次性出口。
  // 退场那 90ms 里载荷已经清掉了，留最后一份播完（同 status 那条）
  const adopted = useEnvStore((s) => s.adoptedEnvironment)
  const lastAdopted = useRef<AdoptedEnvironment | null>(null)
  if (adopted) lastAdopted.current = adopted
  // 「出了点意外」与「上次没有正常退出」两张反馈卡不在这条轨里：它们是窗口右下角的 `FeedbackCorner`（2026-10-19）。
  // 引擎意外退出的修复卡（ADR 0129）：引擎没了，这是唯一能做的事，所以与状态一样从不让位；
  // 不受发送开关控制（只有「重新启动」，没有发送入口）
  const engineExit = useExitNoticeStore((s) => s.engineExit)
  const restarting = useExitNoticeStore((s) => s.restarting)
  const enginePresence = usePresence(!!engineExit, DURATION.fast)
  const lastEngineExit = useRef(engineExit)
  if (engineExit) lastEngineExit.current = engineExit
  // 引擎退出、最新状态、旁边留着的那条三者同时在时，加入说明让位（它过后还会回来），轨上仍不超过三条
  const addedHasSlot = !(engineExit && status && beside)
  const addedPresence = usePresence(justAdded && addedHasSlot, DURATION.fast)
  const higherThanNotices = [!!engineExit, justAdded && addedHasSlot, !!status, !!beside].filter(Boolean).length
  const adoptedHasSlot = higherThanNotices < RAIL_MAX
  const adoptedPresence = usePresence(!!adopted && adoptedHasSlot, DURATION.fast)
  const adoptedShown = adopted ?? lastAdopted.current
  const adoptedText = adoptedShown
    ? translate('engine.userEnvAdopted', {
        ns: 'errors',
        name: userEnvironmentName(adoptedShown),
      })
    : ''
  const revertAdopted = () => {
    void useEnvStore
      .getState()
      .revertAdoptedEnvironment()
      .then((error) =>
        useUiStore
          .getState()
          .setStatus(
            error ? literal(error) : msg('engine.userEnvReverted', undefined, 'errors'),
            error ? 'error' : 'done',
          ),
      )
  }

  // 「已为本次运行安装 …」+「撤销」（ADR 0239 D4-3）：与「已改用你的环境」同一档、同样带一次性出口，但**常驻**——
  // 撤销入口在后端 30 分钟窗口内一直在，用户关闭 / 撤销 / 窗口期满才走，不被后续状态顶掉（没有走表的 timer）
  const managedNotice = useEnvStore((s) => s.managedInstallNotice)
  const lastManagedNotice = useRef<ManagedInstallNotice | null>(null)
  if (managedNotice) lastManagedNotice.current = managedNotice
  const managedHasSlot = higherThanNotices < RAIL_MAX
  const managedPresence = usePresence(!!managedNotice && managedHasSlot, DURATION.fast)
  const managedShown = managedNotice ?? lastManagedNotice.current
  const managedText = managedShown
    ? translate('engine.managedInstallDone', { ns: 'errors', names: listJoin(managedShown.names) })
    : ''
  const undoManaged = () => {
    const names = listJoin(managedShown?.names ?? [])
    void useEnvStore
      .getState()
      .undoManagedInstall()
      .then((error) => {
        const ui = useUiStore.getState()
        if (error) ui.setStatus(literal(error), 'error')
        else ui.setStatus(msg('engine.managedInstallUndone', { names }, 'errors'), 'done')
      })
  }

  // 「已用上次的答案：…（修改）」（ADR 0099 §四）：与「已改用你的环境」同一档——带一个一次性出口。
  // 两条同时在时让它让位（最多三条的规则），它 12 秒就走，环境那条更重要
  const autofilled = useScriptInputStore((s) => s.autofilled)
  const lastAutofilled = useRef<AutofillNotice | null>(null)
  if (autofilled) lastAutofilled.current = autofilled
  const autofillHasSlot = !adopted && higherThanNotices < RAIL_MAX
  const autofillPresence = usePresence(!!autofilled && autofillHasSlot, DURATION.fast)
  const autofillShown = autofilled ?? lastAutofilled.current
  const autofillText = autofillShown
    ? autofillShown.answer == null
      ? translate('scriptInput.autofilledPrivate', { ns: 'dialogs' })
      : translate('scriptInput.autofilled', { ns: 'dialogs', answer: autofillShown.answer })
    : ''
  const changeAutofilled = () => {
    const script = autofillShown?.script
    useScriptInputStore.getState().dismissAutofilled()
    if (script) {
      void useScriptInputStore.getState().loadAnswers()
      useScriptInputStore.getState().openManager(script)
    }
  }

  const hintHasSlot =
    [!!engineExit, justAdded, !!adopted || !!autofilled, !!status, !!beside].filter(Boolean).length < RAIL_MAX
  const hintPresence = usePresence(!!hint && hintHasSlot, DURATION.fast)

  // 「作者回信了」胶囊（ADR 0145）：有未读回信、窗口没开着时出现，带「查看」；× 收起后只有未读数再增加才重新出现。
  // 与操作提示同一档的让位（最多三条，状态 / 加入说明 / 环境那几条更重要）；它不自己走，要用户点「查看」或 ×
  const contactUnread = useContactStore((s) => (s.capability ? s.unread : 0))
  const contactDismissedAt = useContactStore((s) => s.capsuleDismissedAt)
  const contactOpen = useContactStore((s) => s.open)
  const contactSlots = [!!engineExit, justAdded, !!adopted || !!autofilled, !!status, !!beside, !!hint].filter(Boolean).length
  const contactPresence = usePresence(
    contactUnread > 0 && contactUnread > contactDismissedAt && !contactOpen && contactSlots < RAIL_MAX,
    DURATION.fast,
  )
  const lastContactUnread = useRef(0)
  if (contactUnread > 0) lastContactUnread.current = contactUnread

  // 「审阅者留了意见」胶囊（ADR 0187）：同一套规则——有未读、没被 × 掉过更大的数、分享弹窗没开着、轨上有位置才出现；
  // 点「查看」切到那张图 / 排版并打开「审阅」页签；× 之后只有未读总数再增加才重现
  const reviewEnabled = useReviewStore((s) => s.enabled)
  const reviewUnread = useReviewStore((s) => s.unread)
  const reviewDismissedAt = useReviewStore((s) => s.capsuleDismissedAt)
  const reviewDialogOpen = useReviewStore((s) => s.dialogOpen)
  const reviewSlots =
    [!!engineExit, justAdded, !!adopted || !!autofilled, !!status, !!beside, !!hint, contactPresence.mounted].filter(Boolean).length < RAIL_MAX
  const reviewPresence = usePresence(
    reviewCapsuleShown({
      enabled: reviewEnabled,
      total: reviewUnread.total,
      dismissedAt: reviewDismissedAt,
      dialogOpen: reviewDialogOpen,
      slotsFree: reviewSlots && !!reviewUnread.latest,
    }),
    DURATION.fast,
  )
  const lastReviewUnread = useRef<NonNullable<typeof reviewUnread.latest> & { total: number } | null>(null)
  if (reviewUnread.latest) lastReviewUnread.current = { ...reviewUnread.latest, total: reviewUnread.total }

  // 出现的先后：最新的一条最靠近底边（见 useArrivalOrder）
  const arrival = useArrivalOrder()
  const contactOrder = arrival('contact', contactPresence.mounted && lastContactUnread.current)
  const reviewOrder = arrival('review', reviewPresence.mounted && lastReviewUnread.current?.total)
  const addedOrder = arrival('added', addedPresence.mounted && `added:${addedDepth}`)
  const adoptedOrder = arrival('adopted', adoptedPresence.mounted && adoptedShown?.token)
  const managedOrder = arrival('managed-install', managedPresence.mounted && managedShown?.token)
  const autofillOrder = arrival('autofill', autofillPresence.mounted && autofillShown?.token)
  const engineOrder = arrival('engine', enginePresence.mounted && lastEngineExit.current)
  const hintOrder = arrival('hint', hintPresence.mounted && hint && hintToken)
  // 旁边那条是先来的：在最新状态之前登记先后，排在它上面
  const besideEntry = beside ?? lastBeside.current
  const besideOrder = arrival('status-beside', besidePresence.mounted && besideEntry)
  const statusOrder = arrival('status', statusPresence.mounted && shown.status)

  const statusToast = (slot: 'main' | 'beside', entry: typeof shown, order: number, state: 'open' | 'closed') => (
    <Toast
      key={`status-${slot}`}
      order={order}
      passing={slot === 'main' && entry.tone !== 'error' && !entry.action && !entry.sticky}
      tone={entry.tone === 'error' ? 'error' : 'info'}
      state={state}
      // 旁边那条是常驻的，不走表
      timer={slot === 'main' ? statusDismissTimer : undefined}
      // 语气认这个钩子（用例 / e2e），不认图标的类名
      data-status-tone={entry.tone}
      data-status-slot={slot}
      icon={<StatusIcon tone={entry.tone} />}
      text={fmt(entry.status)}
      file={typeof entry.status?.values?.file === 'string' ? entry.status.values.file : undefined}
      copyDetail={entry.detail ?? undefined}
      subline={
        entry.subline
          ? entry.sublinePath
            ? { sentence: (at) => fmt({ ...entry.subline!, values: { ...entry.subline!.values, dir: at } }), path: entry.sublinePath }
            : fmt(entry.subline)
          : undefined
      }
      action={
        entry.action
          ? {
              label: fmt(entry.action.label),
              onClick: () => {
                entry.action!.run()
                // 挤开留着的提示（非错误）：按钮点过就收掉，后续结果由最新那条说
                const still = useUiStore.getState().statusBeside?.statusAction === entry.action
                if (slot === 'beside' && entry.tone !== 'error' && still) useUiStore.getState().dismissStatus('beside')
              },
            }
          : undefined
      }
      secondaryAction={entry.secondary ? { label: fmt(entry.secondary.label), onClick: entry.secondary.run } : undefined}
      details={
        entry.list
          ? {
              label: openList === entry.list ? translate('dataFigureV2.draft.collapse', { ns: 'ai' }) : translate('notice.details'),
              items: entry.list,
              open: openList === entry.list,
              onToggle: () => setOpenList(openList === entry.list ? null : entry.list),
            }
          : undefined
      }
      onClose={
        entry.tone === 'error' || entry.action || entry.sticky
          ? () => useUiStore.getState().dismissStatus(slot)
          : undefined
      }
      closeLabel={entry.tone !== 'error' && entry.sticky ? translate('actions.close') : t('status.dismissError')}
    />
  )
  // 弹窗打开之前画布上遗留的普通提示留在遮罩之下；错误与弹窗期间新触发的才升进 toast 层
  const inModalLayer = (entry: typeof shown) => !overModal || entry.tone === 'error' || entry.modalEpoch >= modalEpoch
  const statusToastNode = statusPresence.mounted ? statusToast('main', shown, statusOrder, statusPresence.state) : null
  const besideShown: typeof shown | null = besideEntry
    ? {
        status: besideEntry.status,
        tone: besideEntry.statusTone,
        action: besideEntry.statusAction,
        secondary: besideEntry.statusSecondaryAction,
        modalEpoch: besideEntry.statusModalEpoch,
        detail: besideEntry.statusCopyDetail,
        subline: besideEntry.statusSubline,
        sublinePath: besideEntry.statusSublinePath,
        list: besideEntry.statusList,
        sticky: besideEntry.statusSticky,
      }
    : null
  const besideToastNode =
    besidePresence.mounted && besideShown ? statusToast('beside', besideShown, besideOrder, besidePresence.state) : null

  const toasts = (
    <>
      {/* 显示顺序 = 出现的先后（`order`），最新的最靠近底边；DOM 顺序固定 */}
      {!overModal && addedPresence.mounted && (
        <Toast
          order={addedOrder}
          tone="info"
          state={addedPresence.state}
          data-fast-edit-added-note=""
          icon={<Info size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={t('fastEdit.addedForEdit', { name: canvasName })}
          action={canRemoveAdded ? { label: t('fastEdit.removeAdded'), onClick: () => runUndoRedo(false) } : undefined}
        />
      )}
      {adoptedPresence.mounted && adoptedShown && (
        <Toast
          key={adoptedShown.token}
          order={adoptedOrder}
          tone="info"
          state={adoptedPresence.state}
          data-environment-adopted={adoptedShown.source}
          timer={adoptedDismissTimer}
          icon={<Info size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={adoptedText}
          action={{ label: translate('engine.userEnvRevert', { ns: 'errors' }), onClick: revertAdopted }}
          onClose={() => useEnvStore.getState().dismissAdoptedEnvironment()}
          closeLabel={translate('actions.close')}
        />
      )}
      {managedPresence.mounted && managedShown && (
        <Toast
          key={`managed-install-${managedShown.token}`}
          order={managedOrder}
          tone="info"
          state={managedPresence.state}
          data-managed-install={managedShown.id}
          icon={<Info size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={managedText}
          action={{ label: translate('engine.managedInstallUndo', { ns: 'errors' }), onClick: undoManaged }}
          onClose={() => useEnvStore.getState().dismissManagedInstallNotice()}
          closeLabel={translate('actions.close')}
        />
      )}
      {autofillPresence.mounted && autofillShown && (
        <Toast
          key={`autofill-${autofillShown.token}`}
          order={autofillOrder}
          tone="info"
          state={autofillPresence.state}
          data-script-input-autofilled=""
          timer={autofillDismissTimer}
          icon={<Info size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={autofillText}
          action={{ label: translate('scriptInput.autofilledAction', { ns: 'dialogs' }), onClick: changeAutofilled }}
          onClose={() => useScriptInputStore.getState().dismissAutofilled()}
          closeLabel={translate('actions.close')}
        />
      )}
      {enginePresence.mounted && (
        <Toast
          order={engineOrder}
          tone="error"
          state={enginePresence.state}
          plain
          data-engine-exited-card={lastEngineExit.current ?? undefined}
          icon={<StatusIcon tone="error" />}
          text={translate('exitNotice.engine.text', { ns: 'workspace' })}
          note={translate('exitNotice.engine.note', { ns: 'workspace' })}
          action={{
            label: translate('exitNotice.engine.restart', { ns: 'workspace' }),
            onClick: () => void restartEngineFromCard(),
            loading: restarting,
          }}
        />
      )}
      {!overModal && contactPresence.mounted && (
        <Toast
          order={contactOrder}
          tone="info"
          state={contactPresence.state}
          data-contact-capsule={String(lastContactUnread.current)}
          icon={<Info size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={translate('contact.capsule', { ns: 'dialogs' })}
          action={{
            label: translate('contact.capsuleOpen', { ns: 'dialogs' }),
            onClick: () => useContactStore.getState().setOpen(true, 'letters'),
          }}
          onClose={() => useContactStore.getState().dismissCapsule()}
          closeLabel={translate('contact.capsuleClose', { ns: 'dialogs' })}
        />
      )}
      {!overModal && reviewPresence.mounted && lastReviewUnread.current && (
        <Toast
          order={reviewOrder}
          tone="info"
          state={reviewPresence.state}
          data-review-capsule={String(lastReviewUnread.current.total)}
          icon={<MessageSquare size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={translate('review.capsule', {
            ns: 'dialogs',
            author: lastReviewUnread.current.author,
            count: lastReviewUnread.current.count,
          })}
          action={{
            label: translate('review.capsuleOpen', { ns: 'dialogs' }),
            onClick: () => {
              const id = lastReviewUnread.current?.share_id
              if (id) void openReviewShare(id)
            },
          }}
          onClose={() => useReviewStore.getState().dismissCapsule()}
          closeLabel={translate('review.capsuleClose', { ns: 'dialogs' })}
        />
      )}
      {!overModal && hintPresence.mounted && hint && (
        <Toast
          key={hintToken}
          order={hintOrder}
          passing
          tone="hint"
          state={hintPresence.state}
          data-onboarding-hint={hint}
          timer={hintDismissTimer}
          icon={<Lightbulb size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />}
          text={hintText}
          onClose={dismissHint}
          closeLabel={translate('actions.close')}
        />
      )}
      {besideShown && inModalLayer(besideShown) && besideToastNode}
      {inModalLayer(shown) && statusToastNode}
    </>
  )
  return (
    <div
      ref={overModal ? underRef : railRef}
      data-notification-rail
      {...stackProps}
      // 展开 / 收拢停稳后再量一次顶边（途中量到的是起点）
      onTransitionEnd={measureRailTop}
      // 画布底部有浮动工具条时整列抬到它上面去（toast 居中、工具条也居中，不抬就叠在一起）
      className={cn(
        'pointer-events-none absolute inset-x-0 z-canvas-chrome grid grid-cols-1 items-end justify-items-center px-4',
        // 刚用「数据」画出图时工具条上方多一枚「换个画法」胶囊：通知再往上让一格，不压在它上面
        toolbarUp ? (fromData ? 'bottom-24' : 'bottom-16') : 'bottom-3',
      )}
      style={railStyle}
    >
      {/* aria-live 常驻在 DOM 里，读屏器才能捕捉内容变化。
          `data-status-live` 是这块播报区的**稳定机器标识**：`role="status"` 全产品有十几个
          产出点（快速编辑那行常驻说明、素材库、导出面板、问题面板……），所以
          `[role="status"]` 取第一个拿到的是「文档里排在最前的那个 status」，不是
          「应用刚说了什么」。要问后者的（e2e）一律认这个属性，见 `web/AGENTS.md`。 */}
      {/* `data-status-key`：刚说的那句话的消息键（e2e 认它，不认译文——换语言照样判得了） */}
      <div
        aria-live="polite"
        role="status"
        data-status-live
        data-status-key={politeStatus?.key}
        className="sr-only"
      >
        {fmt(politeStatus)}
      </div>
      <div aria-live="assertive" role={announceRole ?? undefined} className="sr-only">
        {liveError}
      </div>
      <div aria-live="polite" className="sr-only">
        {liveHintText}
      </div>
      <div aria-live="polite" className="sr-only">
        {adopted ? adoptedText : ''}
      </div>
      <div aria-live="polite" className="sr-only">
        {autofilled ? autofillText : ''}
      </div>
      <div aria-live="assertive" role={announceRole ?? undefined} className="sr-only">
        {engineExit ? translate('exitNotice.engine.text', { ns: 'workspace' }) : ''}
      </div>
      {overModal ? (
        <>
          {besideShown && !inModalLayer(besideShown) && besideToastNode}
          {!inModalLayer(shown) && statusToastNode}
          {createPortal(
            <div
              ref={railRef}
              data-notification-rail
              className={cn(
                'pointer-events-none fixed inset-x-0 z-toast grid grid-cols-1 items-end justify-items-center px-4',
                // 画布底部的浮动工具栏在模态后面也在：胶囊停在它上方，不压住它
                toolbarUp ? 'bottom-16' : 'bottom-6',
              )}
            >
              {toasts}
            </div>,
            document.body,
          )}
        </>
      ) : (
        toasts
      )}
    </div>
  )
}
