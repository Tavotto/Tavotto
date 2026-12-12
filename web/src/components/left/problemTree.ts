import { createContext, useEffect, useRef, useState, type FocusEvent } from 'react'
import type { ProblemDrill } from '@/lib/problemList'
import type { ValidationIssue } from '@/lib/validation'
import { useUiStore, type IssueHover } from '@/store/uiStore'

/*
 * 问题树的共用件（行组件在 `ProblemTreeRows.tsx`、分桶节点在 `ProblemCards.tsx`、面板在 `ProblemPanel.tsx`）。
 * 常量、hook 与 context 单独一个文件：与组件同文件会让 fast refresh 整页重载。
 */

/**
 * 一组默认只展开这么多行；再多的收进「显示其余 N 项」。
 * 23 条几乎一样的「字号低于绝对下限」逐条铺开，用户看到的是一面墙，而不是
 * 「一个问题、23 个对象、一颗修复」。
 */
export const PREVIEW_ROWS = 3
/** 一组最多露 {@link PREVIEW_ROWS} 行：只多出 1 行也收成「还有 1 个」，每组的高度有上限 */
export const MIN_HIDDEN_ROWS = 1

/**
 * 尾随格的宽（112px）与名字那一侧给它让出的位置（112 + 行外边距）。
 * 2026-10-16 由 88 加宽：88px 放不下「8.00 pt → 大于 8 pt」，要求值恰恰是被截掉的那半——名字是中间截断的，让名字让位。
 */
export const TRAIL_W = 'w-28'
export const TRAIL_PAD = 'pr-29'

/**
 * 「这一行此刻热不热」：指针在行或尾随格上 / 焦点在两者之内。行按钮与尾随格是兄弟节点（按钮套按钮读不出来），
 * 两个都摊上同一份 props。
 */
export function useHot() {
  const [hover, setHover] = useState(false)
  const [focus, setFocus] = useState(false)
  const bind = {
    onPointerEnter: () => setHover(true),
    onPointerLeave: () => setHover(false),
    onFocus: () => setFocus(true),
    onBlur: (e: FocusEvent) => {
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocus(false)
    },
  }
  return { hot: hover || focus, bind }
}

/**
 * 一行在画布上的悬停轮廓（`uiStore.issueHover`）：`point(目标)` 指上、`point(null)` 撤。
 * 撤一律**比对后再清**——只撤这一行自己写下、且还没被别的行顶掉的那一份。行被修好 / 被筛掉 /
 * 换项目换文档时 React 直接卸载它，不发 pointerleave / blur，所以卸载时再撤一次；面板还挂着，
 * 不靠面板卸载那一道（Codex #832：否则轮廓留在旧 id 上，下一份文档复用这个 id 时描到不相干的对象）。
 */
export function useIssueHover() {
  const owned = useRef<IssueHover | null>(null)
  useEffect(
    () => () => {
      if (owned.current) useUiStore.getState().releaseIssueHover(owned.current)
      owned.current = null
    },
    [],
  )
  return (target: IssueHover | null) => {
    if (target) {
      owned.current = target
      useUiStore.getState().setIssueHover(target)
    } else if (owned.current) {
      useUiStore.getState().releaseIssueHover(owned.current)
      owned.current = null
    }
  }
}

/**
 * 面板把「哪一行开着」交给节点：开合状态、游标、「显示其余」都住在 `ProblemPanel`（要跨节点算），
 * 节点只管自己这一行。
 */
export interface ProblemTreeCtx {
  /** `dflt`：用户没碰过这一行时它开不开 */
  isOpen: (drill: ProblemDrill, dflt: boolean) => boolean
  toggle: (drill: ProblemDrill, dflt: boolean) => void
  activeCanvasId: string
  /** 当前游标指着的那一条（行上画选中底 + 加粗） */
  currentId: string | null
  /** 点一条的定位（`focusIssue` + 落游标） */
  onLocate: (issue: ValidationIssue) => void
  /** 用户点过「显示其余 N 项」的条目（键 = 条目键） */
  expandedRest: ReadonlySet<string>
  expandRest: (itemKey: string) => void
}

export const ProblemTreeContext = createContext<ProblemTreeCtx | null>(null)

