import { currentLocale } from '@/i18n'

/**
 * 外部审阅的托管线路（ADR 0233）：界面语言是中文（`zh*`）→ `cn`，其余一律 `global`。
 * **前端决定、引擎只执行**——引擎不看系统语言。这是整个前端里唯一的映射；界面上不显示线路也不显示主机。
 */
export type ReviewLine = 'cn' | 'global'

export const reviewLineFor = (locale: string | null | undefined): ReviewLine =>
  /^zh(?:[-_]|$)/i.test((locale ?? '').trim()) ? 'cn' : 'global'

/** 此刻界面语言对应的线路 */
export const currentReviewLine = (): ReviewLine => reviewLineFor(currentLocale())
