/**
 * 「需要你确认」那几题此刻的状态（ADR 0178 / 0236 §四）：事实都在后端（候选带 `error`、响应带 `error_confirmed`、`defaults` 里有 `pick_design`），
 * 这里只把它们翻成「哪题待确认、当前取值是什么」。数据页右栏与助手对话里的备选卡片读同一份，判据不各写一遍。
 * 误差线看的是**此刻预览的那一张**；重复测量一旦问过就留着（确认后后端不再问，但那一行要能再改）。
 */
import type { Candidate } from '@/lib/dataFigureAdapter'

export const ERROR_KINDS = ['sd', 'sem', 'ci95'] as const
export const DESIGNS = ['unsure', 'independent', 'repeated'] as const
/** 「两个条件下是不是同一批对象」（`pick_pairing`）的选项：答案键同是 `design`，文案另一组（`confirm.pairingOption`） */
export const PAIRINGS = ['unsure', 'independent', 'paired'] as const
export const isErrorKind = (v: unknown): v is (typeof ERROR_KINDS)[number] => typeof v === 'string' && (ERROR_KINDS as readonly string[]).includes(v)

export interface ConfirmState {
  /** 此刻预览那张的误差线种类；没有误差线 = null */
  errKind: string | null
  /** 多个 y 各配各的现成误差列（> 1 列）时的逐列事实 */
  colFacts: NonNullable<Candidate['error_columns']> | null
  /** 各列种类不一致（顶层没有 `error`） */
  kindsDiffer: boolean
  /** 各列不同、其中有列的含义仍未知：要留在「需要你确认」里 */
  mixedUnsure: boolean
  /** 误差线种类已知（点选过 / 列名自己说明了） */
  errorDone: boolean
  /** 误差线种类待确认 */
  pendingError: boolean
  /** 待确认时触发器上写的当前取值（`mixed` / `unsure` / 种类码） */
  errorNow: string | null
  /** 取自表里现成的列、且列名说明了种类：不让改 */
  errorLocked: boolean
  designDone: boolean
  /** 重复测量问过、还没答 */
  pendingDesign: boolean
  /** 这一行问的是哪一题：重复测量（`design`）还是配对（`pairing`）——行名与选项文案按它取 */
  designTopic: 'design' | 'pairing'
  designOptions: readonly string[]
}

export function confirmStateOf(shown: Candidate | null, answers: Record<string, unknown>, errorConfirmed: boolean, designAsked: boolean | 'paired'): ConfirmState {
  const errKind = shown?.error ?? null
  const colFacts = shown?.error_columns && shown.error_columns.length > 1 ? shown.error_columns : null
  // 多个 y 各配各的误差列：各列都由列名自己说明才算「说明了」（单个 y 看 `error_stated`）
  const statedAll = colFacts ? colFacts.every((c) => c.stated) : shown?.error_stated === true
  const kindsDiffer = errKind == null && colFacts != null
  const mixedUnsure = kindsDiffer && colFacts!.some((c) => c.kind === 'unknown' || (!c.stated && !errorConfirmed))
  // 点选过（`error_confirmed` / `answers.error`）或列名自己说明了（`error_stated`）都算已知；现成的误差列没说明是哪一种（`unknown`）且没点选 = 待确认
  const errorDone = errKind != null && (errorConfirmed || isErrorKind(answers.error) || (statedAll && errKind !== 'unknown'))
  const designDone = answers.design === 'independent' || answers.design === 'repeated' || answers.design === 'paired'
  const pendingError = (errKind != null && !errorDone) || mixedUnsure
  return {
    errKind,
    colFacts,
    kindsDiffer,
    mixedUnsure,
    errorDone,
    pendingError,
    errorNow: pendingError ? (mixedUnsure ? 'mixed' : errKind === 'unknown' ? 'unsure' : errKind) : null,
    errorLocked: shown?.error_source === 'column' && statedAll,
    designDone,
    pendingDesign: designAsked !== false && !designDone,
    designTopic: designAsked === 'paired' ? 'pairing' : 'design',
    designOptions: designAsked === 'paired' ? PAIRINGS : DESIGNS,
  }
}
