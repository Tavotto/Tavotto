import { useContext, useMemo, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocale } from '@/i18n/react'
import { t as translate } from '@/i18n'
import { ChevronRight, CircleCheck, CircleQuestionMark, Info, ShieldCheck } from '@/components/ui/icons'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { Card } from '@/components/ui/Card'
import { Spinner } from '@/components/ui/Spinner'
import { JournalPicker } from '@/components/journal/JournalPicker'
import { journalCatalogUi } from '@/lib/journalUi'
import { drillKey, type ProblemDrill } from '@/lib/problemList'
import { profileOutputName } from '@/lib/profileText'
import { resolveCheckSpec } from '@/lib/specBinding'
import { cn } from '@/lib/utils'
import type { ValidationIssue } from '@/lib/validation'
import { useDocumentStore } from '@/store/documentStore'
import { toCatalog, useProfileStore } from '@/store/profileStore'
import { DrawerModeContext } from './drawerSlots'
import { ProblemTreeContext } from './problemTree'

/** 本组文案在 errors:problems.* 下 */
const pr = (key: string, values?: Record<string, unknown>) =>
  translate(`problems.${key}`, { ns: 'errors', ...(values ?? {}) })

/*
 * 问题面板的分级呈现（检查面板第 1 期，附录 C）：「检查依据」一行 + 「需要处理」+ 其余（建议 / 无法自动检查）。
 * 只改呈现：分级判据在 `lib/problemList.tierOf`，修复集合仍是 `batchable()`，这里不做任何判断。
 *
 * 纵向节奏（CSS px）：摘要行 36（h-9）、段与段之间 20（mt-5）、组外小标题 → 组 8、组 → 脚注 8。
 * 横向基准线：卡片左缘 12（mx-3，与抽屉标题、素材栏搜索框同一条线）、卡片内容起点 24（px-3）、摘要行文字起点 48（图标 16 + 间距 8）、
 * 组外小标题与脚注的文字起点 24（px-6）。分隔线 1px 画在下一行顶边的伪元素上，不占高度。
 */

/** 分组卡片：停靠式抽屉（灰底）用 raised，覆盖式（白底）用 subtle（附录 C §6） */
export function TierCard({ children, className, ...rest }: { children: ReactNode; className?: string } & Record<`data-${string}`, string | undefined>) {
  const mode = useContext(DrawerModeContext)
  return (
    <Card
      appearance={mode === 'overlay' ? 'subtle' : 'raised'}
      padding="none"
      className={cn('mx-3 overflow-hidden', className)}
      {...rest}
    >
      {children}
    </Card>
  )
}

/** 行与行之间的发丝线：画在行的顶边（伪元素、不占高度）；第一行不画 */
export const ROW_DIVIDER =
  'before:absolute before:inset-x-0 before:top-0 before:h-px before:bg-border first:before:hidden'

/** 摘要行的基底：36 高、单行、`items-center`；文字起点 48（24 + 图标 16 + 间距 8） */
const SUMMARY_ROW =
  'relative flex h-9 w-full items-center gap-2 pl-3 pr-2 text-left text-base text-ink outline-none ' +
  'transition-colors duration-fast hover:bg-surface-hover active:bg-surface-active focus-visible:focus-ring-inset ' +
  'disabled:cursor-default disabled:hover:bg-transparent'

/* ------------------------------ 检查依据 ---------------------------------- */

/**
 * 此刻这块画布「按什么在检查」的名字：绑了期刊就是刊名，否则是实际生效的那份规范的名字
 * （第 1 期不改默认规范，所以这里仍是真实依据，不是「通用可读性」——那是第 2 期）。
 */
export function useBasisName(): { name: string; journal: string | null } {
  const specs = useProfileStore((s) => s.specs)
  const binding = useDocumentStore((s) => s.doc.profile)
  const locale = useLocale()
  return useMemo(() => {
    const journal = binding?.journalRef?.label ?? null
    const resolved = resolveCheckSpec(binding, toCatalog(specs))
    const record = resolved.profileId ? specs.find((r) => r.id === resolved.profileId) : undefined
    return { name: journal ?? profileOutputName(resolved.profile, record), journal }
    // 内置规范的名字按调用时的语言成文：换语言要重算
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specs, binding, locale])
}

/**
 * 「检查依据」组：一行 + 脚注。点按打开与设置里同一个期刊选择器（同一条路：写当前画布的绑定，一次提交、可撤销）。
 * 入口关着（`journalCatalogUi()` 假）整组不出现；占位文档与被另一窗口接管的只读排版：禁用。
 */
export function BasisGroup({ blocked }: { blocked: boolean }) {
  useTranslation('errors')
  const { name, journal } = useBasisName()
  if (!journalCatalogUi()) return null
  return (
    // 依据是这份清单的「按什么查」，不是一条结果：不装卡，一行平铺在卡片上方，左右与抽屉标题、卡片外缘同一条线
    <section data-issues-journal data-problem-basis className="mx-3 shrink-0">
        <JournalPicker
          anchor="data-issues-journal-picker"
          disabled={blocked}
          renderTrigger={({ journal: picked, pending, disabled, anchorProps }) => (
            <button
              type="button"
              {...anchorProps}
              disabled={disabled}
              aria-busy={pending ? true : undefined}
              aria-label={pr('basisAria', { name: picked ?? name })}
              // 「按《…》投稿要求检查，每项均注明要求出处」不再在卡片下面单占一行（2026-12-17 维护者：排版杂乱），收进悬停提示
              title={journal ? pr('basisHintJournal', { journal }) : undefined}
              className={cn(SUMMARY_ROW, 'rounded-md pl-0 pr-0 text-ink-2 hover:bg-transparent hover:text-ink active:bg-transparent')}
            >
              <IconSlot>
                <ShieldCheck size={ICON_SIZE.sm} aria-hidden className="text-ink-3" />
              </IconSlot>
              <span className="min-w-0 shrink-0">{pr('basisLabel')}</span>
              <span className={'min-w-0 flex-1 truncate text-right tabular-nums text-ink-3'}>
                {picked ?? name}
              </span>
              {/* 点选之后到取回刊包、写好绑定之间可能要几秒：箭头换成转圈（与设置里的选择器同一个等待态，#2867） */}
              <IconSlot className="w-4">
                {pending ? (
                  <Spinner size={ICON_SIZE.xs} aria-hidden data-basis-pending className="text-ink-3" />
                ) : (
                  <ChevronRight size={ICON_SIZE.xs} aria-hidden className="text-ink-3" />
                )}
              </IconSlot>
            </button>
          )}
        />
    </section>
  )
}

/* ---------------------------- 需要处理：组外小标题 -------------------------- */

/** 组外小标题：6px 红点（唯一的彩色）+ 「需要处理 N」+ 右侧「全部修复」。数字是 ink-3 的 400 */
export function NeedsHeader({
  count,
  fixAll,
}: {
  count: number
  /** 「全部修复」：只在「需要处理」里至少有一项可自动修复时出现（集合是 `batchable()`，不含建议档） */
  fixAll: ReactNode
}) {
  return (
    <div className="mt-5 flex min-h-4 items-center gap-1.5 px-6 pb-2 text-xs font-medium text-ink-2" data-problem-tier-head="needs">
      <IconSlot className="w-1.5">
        <span aria-hidden className="size-1.5 rounded-full bg-danger" />
      </IconSlot>
      <h3 aria-label={pr('tierNeedsAria', { count })} className="m-0 text-xs font-medium">
        {pr('tierNeeds')} <span className="font-normal tabular-nums text-ink-3">{count}</span>
      </h3>
      <span className="flex-1" />
      {fixAll}
    </div>
  )
}

/**
 * 「需要处理」里没有问题（只有建议 / 无法自动检查）时的一行：结果卡的第一行，与下面的摘要行同一种行（图标槽 + 正文），
 * 不再是两张卡之间一行悬空的灰字（2026-12-17 维护者：问题页排版杂乱）。不可点，没有箭头。
 */
export function NeedsNone() {
  return (
    <li data-problem-needs-none>
        <p className={cn(SUMMARY_ROW, 'm-0 cursor-default text-ink-2 hover:bg-transparent active:bg-transparent')}>
          <IconSlot>
            <CircleCheck size={ICON_SIZE.sm} aria-hidden className="text-ink-3" />
          </IconSlot>
          <span className="min-w-0 flex-1 truncate">{pr('noneNeeds')}</span>
        </p>
    </li>
  )
}

/* ------------------------------ 摘要行（建议 / 无法自动检查） ---------------- */

/**
 * 「其余」组里的一行摘要：`[图标] 建议 ………… 4 ›`，点按就地展开 / 收起（展开的内容是这一支自己的清单）。
 * 开合走树的上下文（`isOpen` / `toggle`），直达与定位撑开的那一支因此也认得出；
 * 「建议」的开合另记进 `inspectorPrefs`（跨会话，默认收起），那一层在面板里接。
 * 机器标识沿用分桶节点的约定：`li[data-problem-card]` 的第一个子元素是展开钮。
 */
export function SummaryTierRow({
  drill,
  tier,
  title,
  issues,
  count = issues?.length ?? 0,
  children,
}: {
  drill: ProblemDrill
  tier: 'suggest' | 'unverifiable' | 'passed'
  title: string
  /** 「已通过」装的是图不是问题：不给 issues，改给 count */
  issues?: readonly ValidationIssue[]
  count?: number
  children?: ReactNode
}) {
  const tree = useContext(ProblemTreeContext)
  if (!tree) throw new Error('ProblemTreeContext missing')
  const open = tree.isOpen(drill, false)
  const Icon = tier === 'suggest' ? Info : tier === 'passed' ? CircleCheck : CircleQuestionMark
  return (
    <li
      data-problem-card={drill.kind}
      data-problem-card-key={drillKey(drill)}
      data-problem-card-count={count}
      data-problem-tier={tier}
      // 摘要行之间的分隔线从文字起点 36 起（附录 C §3）
      className={cn('relative', ROW_DIVIDER, 'before:left-9')}
    >
      <button
        type="button"
        onClick={() => tree.toggle(drill, false)}
        aria-expanded={open}
        aria-label={pr('tierRowAria', { name: title, count })}
        // 「建议与无法自动检查的项目不影响导出」不再在卡片下面单占一行（2026-12-17 维护者），收进这两档的悬停提示
        title={tier === 'passed' ? undefined : pr('tierFootnote')}
        className={SUMMARY_ROW}
      >
        <IconSlot>
          <Icon size={ICON_SIZE.sm} aria-hidden className="text-ink-3" />
        </IconSlot>
        <span className="min-w-0 flex-1 truncate">{title}</span>
        <span aria-hidden className="tabular-nums text-ink-3">
          {count}
        </span>
        <IconSlot className="w-4">
          <ChevronRight
            size={ICON_SIZE.xs}
            aria-hidden
            className={cn('text-ink-3 transition-transform duration-fast', open && 'rotate-90')}
          />
        </IconSlot>
      </button>
      {open && <ul data-problem-tier-body={tier}>{children}</ul>}
    </li>
  )
}
