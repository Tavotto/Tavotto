import { currentLocale } from '@/i18n'
import { premiumPageUrl } from '@/lib/brand'
import { SUBTLE_LINK_CLASS } from '../ui/subtleLink'
import { cp, useChangePlanAccess } from './changePlanModel'

/**
 * 「了解高级版 ›」行内链接：接在没能照做那一行原因的末尾（不另起一行、不加底色），点了在系统浏览器打开官网高级版介绍页（维护者 2026-11-28）。
 * 授权入口没上线（`PRODUCTION_LIVE = False` 且没设测试端点）时整个不画——与别处高级版入口同一个开关。
 */
export function LearnPremiumLink() {
  const { visible } = useChangePlanAccess()
  if (!visible) return null
  return (
    <button
      type="button"
      className={SUBTLE_LINK_CLASS}
      onClick={() => window.open(premiumPageUrl(currentLocale()), '_blank', 'noopener,noreferrer')}
      data-change-plan-learn-premium
    >
      {cp('dialog.lockLearn')}
    </button>
  )
}
