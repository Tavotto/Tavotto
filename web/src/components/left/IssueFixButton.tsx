import { useMemo } from 'react'
import { msg, t as translate, type UiMessage } from '@/i18n'
import { PRODUCT_NAME } from '@/lib/brand'
import { fixOptions, SINGLE_ACTION_RULES } from '@/lib/issueFix'
import { fixLabel } from '@/lib/validationText'
import { resolveCheckSpec } from '@/lib/specBinding'
import { cn } from '@/lib/utils'
import type { ValidationIssue } from '@/lib/validation'
import { deferWhileWindowHeld } from '@/store/documentRestore'
import { useDocumentStore } from '@/store/documentStore'
import {
  applyIssueFix,
  applyIssueFixes,
  isNativePanelIssue,
  batchable,
  type BatchOptions,
  type FixFailure,
  type FixOutcome,
} from '@/store/issueFixActions'
import { toCatalog, useProfileStore } from '@/store/profileStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useUiStore } from '@/store/uiStore'
import { Button } from '../ui/Button'
import type { Variant } from '../ui/buttonClass'
import { Menu, MenuItem } from '../ui/Menu'
import { Tip } from '../ui/Tooltip'

/** 本组文案在 errors:problems.* 下（与问题面板同一个命名空间） */
const pr = (key: string, values?: Record<string, unknown>) =>
  translate(`problems.${key}`, { ns: 'errors', ...(values ?? {}) })

/**
 * 「修复」按钮与它背后的动作——**问题面板与检查器里的就地提示共用同一份**。
 *
 * 从 `ProblemPanel` 里抽出来是因为第二个消费点出现了（审计 T14：落在被选元素
 * 上的问题就地显示，能修的给同一颗按钮）。各写一遍的后果是两处的成功 / 失败
 * 提示、`user_choice` 的菜单、规范的解析方式各自漂移。
 */
export function FixButton({
  issue,
  className,
  variant,
}: {
  issue: ValidationIssue
  className?: string
  /** 问题树的尾随格里是 ghost（与「修复 N」同一副）；检查器的就地提示用默认档 */
  variant?: Variant
}) {
  // **订阅 `specs`，不订阅 `catalog()`**：后者每次调用都新建一个数组，
  // 拿它当 zustand 选择器的返回值 = 每一帧都"变了" = 无限重渲染
  const specs = useProfileStore((s) => s.specs)
  const doc = useDocumentStore((s) => s.doc)
  const profile = useMemo(
    () => resolveCheckSpec(doc.profile, toCatalog(specs)).profile,
    [doc.profile, specs],
  )
  const fixing = useUiStore((s) => s.fixing)
  // 订阅素材档案，档案晚到（`/api/runtime/status` 回来）时按钮跟着变
  const assets = useRuntimeAssetStore((s) => s.byId)
  const native = useMemo(() => isNativePanelIssue(issue, doc, assets), [issue, doc, assets])
  if (issue.fixKind === 'none') return null
  if (native) {
    // 问题照常列出，修复不可用：说一句为什么（只在悬停 / 聚焦时，不常驻）
    return (
      <Tip label={pr('fixNativeUnsupported', { product: PRODUCT_NAME })}>
        <span className={cn('shrink-0', className)} tabIndex={0} data-fix-native-unsupported>
          <Button size="sm" variant={variant} disabled>
            {fixLabel(issue)}
          </Button>
        </span>
      </Tip>
    )
  }
  if (issue.fixKind === 'safe_auto') {
    return (
      <Button
        size="sm"
        variant={variant}
        data-issue-fix="safe"
        className={cn('shrink-0', className)}
        disabled={fixing}
        onClick={() => void runFix(issue)}
      >
        {pr('fix')}
      </Button>
    )
  }
  const options = fixOptions(issue, profile)
  if (options.length === 1 && SINGLE_ACTION_RULES.includes(issue.ruleCode)) {
    // 只有一个动作的单项修复（图例跟随曲线，ADR 0219）：直接一颗按钮写明动作，不出「选择修复」菜单
    const only = options[0]
    return (
      <Button
        size="sm"
        variant={variant}
        data-issue-fix="single"
        className={cn('shrink-0', className)}
        disabled={fixing}
        onClick={() => void runFix(issue, only.choice)}
      >
        {pr(`fixOption.${only.labelKey}`, only.params)}
      </Button>
    )
  }
  return (
    <Menu
      width={180}
      trigger={
        <Button size="sm" variant={variant} data-issue-fix="choose" className={cn('shrink-0', className)} disabled={fixing}>
          {pr('fixChoose')}
        </Button>
      }
    >
      {options.map((o) => (
        <MenuItem key={o.choice} onSelect={() => void runFix(issue, o.choice)}>
          {pr(`fixOption.${o.labelKey}`, o.params)}
        </MenuItem>
      ))}
    </Menu>
  )
}

/** 修一条；结果用问题面板同一套措辞报出来。 */
export function runFix(issue: ValidationIssue, choice?: string): Promise<void> {
  // 只读窗口（ADR 0181）：修复的结果要写进文档，会被门挡住、后端热态却已经变了——记住，选完再做
  if (deferWhileWindowHeld(() => void runFix(issue, choice))) return Promise.resolve()
  return withBusy(() => applyIssueFix(issue, choice))
}

/**
 * 组件里拿批量集合用这个：订阅文档与素材档案（native 图的档案晚到时按钮跟着变），
 * 判据仍只有 `batchable` 一份。
 */
export function useBatchable(
  issues: ValidationIssue[],
  activeCanvasId: string,
  opts: BatchOptions = {},
): ValidationIssue[] {
  const doc = useDocumentStore((s) => s.doc)
  const assets = useRuntimeAssetStore((s) => s.byId)
  const withSuggestions = !!opts.includeSuggestions
  return useMemo(
    () => batchable(issues, activeCanvasId, { includeSuggestions: withSuggestions }, { doc, assets }),
    [issues, activeCanvasId, withSuggestions, doc, assets],
  )
}

/**
 * 批量修：只修当前画布；「全部处理」不含建议档，组头的「全部修复」修的就是那一组
 * （集合由 `batchable()` 定，与计数同一份）。
 */
export function runBatchFix(issues: ValidationIssue[], opts?: BatchOptions): Promise<void> {
  if (deferWhileWindowHeld(() => void runBatchFix(issues, opts))) return Promise.resolve()
  return withBusy(() => applyIssueFixes(issues, opts))
}

async function withBusy(job: () => Promise<FixOutcome>): Promise<void> {
  const ui = useUiStore.getState()
  // 后端事务要真实渲染一两遍，几秒钟：先说一声，免得用户以为没点上又点一次
  ui.setFixing(true)
  ui.setStatus({ key: 'problems.fixing', ns: 'errors' }, 'progress')
  try {
    reportFix(await job())
  } finally {
    useUiStore.getState().setFixing(false)
  }
}

const fixFailedText = (f: FixFailure): UiMessage =>
  msg(
    `problems.fixFailed.${f.reason}`,
    { product: PRODUCT_NAME, ...(f.font ? { font: f.font } : {}) },
    'errors',
  )

/** 部分修成那句提示停留的时长 */
export const FIX_PARTIAL_DISMISS_MS = 10_000

/**
 * 结果怎么说。**图动没动要说清楚**：没修成的那几条永远是「没改」，不是「改了一半」
 * ——后端裁决不过时整张图一个字不动。
 */
export function reportFix(res: FixOutcome): void {
  const ui = useUiStore.getState()
  const failedCount = res.failed.reduce((n, f) => n + f.count, 0)
  if (!res.ok) {
    ui.setStatus(fixFailedText(res.failed[0] ?? { reason: res.reason, count: 0 }), 'error')
    return
  }
  if (!failedCount) {
    ui.setStatus(msg('problems.fixed', { count: res.applied }, 'errors'), 'done')
    return
  }
  ui.setStatus(
    msg(
      'problems.fixedPartial',
      { count: res.applied, failed: failedCount, why: fixFailedText(res.failed[0]) },
      'errors',
    ),
    'info',
    // 「另有 N 项没改」带着原因，4.5 秒读不完
    { dismissMs: FIX_PARTIAL_DISMISS_MS },
  )
}
