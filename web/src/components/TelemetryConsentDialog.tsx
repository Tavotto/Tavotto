import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useTelemetryStore } from '@/store/telemetryStore'
import type { ConsentArtId } from './telemetry/ConsentArt'
import { CONSENT_VARIANTS, ConsentAllow, ConsentBody, ConsentDecline, consentText, pickConsentVariant } from './telemetry/ConsentParts'
import { Dialog } from './ui/Dialog'

/**
 * 首启的一次性询问：只在同意态还是 `unset` 时出现一次（升版后重新询问同样用它）。
 *
 * 为什么需要它——只放在设置里的开关几乎收不到数据（绝大多数人不会去翻设置），
 * 而「默认打开、想关自己找」与本项目的本地优先承诺是冲突的。折中就是这个框：
 * **问一次，说清楚发什么、不发什么，两个选项一样好点**。
 *
 * 三条纪律，别改：
 *   ① 它出现之前一个事件都没发过（后端在 unset 时连 install_id 都不生成）；
 *   ② 「暂不」写的是 `disabled`，不是留在 unset —— 留着等于每次启动再问一遍，
 *      那是骚扰，不是征求同意；
 *   ③ 主次可分，但两个选项同样醒目、同样好点：同尺寸（lg）、同一行、都是真按钮；
 *      拒绝写 disabled 不再问。「同意」用 primary，「暂不」绝不做成文字链接、也不缩小。
 *
 * 每次弹出随机挑一套插画 + 第一句话；同一次打开里固定，不随重渲染变。
 *
 * 老用户升级后需要重新同意、又正好有「新功能」卡时，询问并进那张卡的最后一页（`telemetryStore.askInCard`），这里不出。
 */
export function TelemetryConsentDialog() {
  useTranslation('dialogs')
  const askOpen = useTelemetryStore((s) => s.askOpen)
  const [variant, setVariant] = useState<ConsentArtId>(() => pickConsentVariant())
  const [asked, setAsked] = useState(0)
  const [wasOpen, setWasOpen] = useState(askOpen)
  // 每次从关到开重新抽一次、并把详情收回去（换 key 重挂）；用「渲染期调整 state」而不是 effect，
  // 不会先画一帧旧的再跳。退场动画期间（askOpen 已为假）保持原样，不闪。
  if (askOpen !== wasOpen) {
    setWasOpen(askOpen)
    if (askOpen) {
      setVariant(pickConsentVariant())
      setAsked((n) => n + 1)
    }
  }

  return (
    <Dialog
      // 常驻挂载（Dialog 的常驻写法）：作答后有退场动画，不是瞬间消失
      open={askOpen}
      // 必须表态的询问：两颗按钮是仅有的出口。blockDismiss 把 × 去掉、Esc / 点外面吞掉——
      // 没有「看起来能关其实关不掉」的控件（2026-10-07 设计审计 §10.2 P0）。
      onOpenChange={() => {}}
      blockDismiss
      // split：标题 / 说明只给读屏，正文不带内边距——顶部插画要通到边
      chrome="split"
      title={consentText('title')}
      description={consentText(CONSENT_VARIANTS[variant].lead)}
      size="lg"
      anchor="telemetry-consent"
      footer={{ secondary: <ConsentDecline />, primary: <ConsentAllow /> }}
    >
      <ConsentBody key={asked} variant={variant} />
    </Dialog>
  )
}
