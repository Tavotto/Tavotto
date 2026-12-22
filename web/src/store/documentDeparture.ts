import { msg, t } from '@/i18n'
import { askConfirm } from './uiStore'

/**
 * 快照失败时才会走到的确认——正常路径永远静默。
 * 文案要说清影响范围：不是「可能丢失」，而是「切走后取不回来」。
 */
export const confirmLoss = () =>
  askConfirm({
    title: msg('confirm.docLossTitle', undefined, 'workspace'),
    body: msg('confirm.docLossBody', undefined, 'workspace'),
    confirmLabel: msg('confirm.docLossConfirm', undefined, 'workspace'),
    danger: true,
  })

/** 取消切换要打断依赖新项目的后续动作，不能被当成目录不存在。 */
export class ProjectSwitchCancelled extends Error {
  constructor() {
    super(t('actions.cancel'))
  }
}
