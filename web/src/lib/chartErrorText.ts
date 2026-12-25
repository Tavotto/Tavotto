import { ApiError, backendCodedErrorText } from '@/lib/api'
import { t } from '@/i18n'

/** 本地抛出、文字已经按当前语言写好的错误：弹窗原样显示。 */
export class ReadableError extends Error {}

/** 超时、超大小类的码名；只用于 `svg*` 与导入侧的同类码。 */
const OVER_BUDGET = /timeout|too_large|too_many/

/**
 * 「用数据重算这张图」弹窗里的错误句。后端的 `error` 是英文诊断原文，任何情况下都不显示：
 * 有专属文案的码用它；SVG 本身的问题退到 SVG 的两句现成文案；其余一律用弹窗的通用句。
 */
export function chartErrorText(err: unknown): string {
  if (err instanceof ReadableError) return err.message
  const fallback = t('chartBind.dataFallback', { ns: 'workspace' })
  const code = err instanceof ApiError ? err.body.code : undefined
  if (typeof code !== 'string' || !code) return fallback
  const own = backendCodedErrorText(err, '')
  if (own) return own
  if (OVER_BUDGET.test(code)) return t('backend.svg_resource_limit', { ns: 'errors' })
  return code.startsWith('svg') ? t('backend.svg_asset_unsupported', { ns: 'errors' }) : fallback
}
