import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { listJoin } from '@/i18n/format'
import { PRIVACY_DOC_URL, PRO_NAME } from '@/lib/brand'
import { useTelemetryStore } from '@/store/telemetryStore'
import { ConsentArt, type ConsentArtId } from './telemetry/ConsentArt'
import { Button } from './ui/Button'
import { Dialog } from './ui/Dialog'

/** 本对话框的文案在 dialogs:telemetry.* 下 */
const tt = (key: string, values?: Record<string, unknown>) =>
  translate(`telemetry.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 三套卡片：**只换插画和第一句话**（`lead`），其余事实句、清单、按钮全部共用同一组 i18n 键。
 * 加第四套时别在这里夹带别的文案——测试钉着「三套事实键相同」。
 */
export const CONSENT_VARIANTS: Record<ConsentArtId, { lead: string }> = {
  A: { lead: 'leadA' },
  B: { lead: 'leadB' },
  C: { lead: 'leadC' },
}
const VARIANT_IDS = Object.keys(CONSENT_VARIANTS) as ConsentArtId[]

/** 随机挑一套；随机源可注入（测试传固定值）。 */
export function pickConsentVariant(random: () => number = Math.random): ConsentArtId {
  const i = Math.min(VARIANT_IDS.length - 1, Math.floor(random() * VARIANT_IDS.length))
  return VARIANT_IDS[i]
}

/** 同意书从这一版起，重新同意只比上次多一项（`pro_feature_result` 多三项功能，CONSENT_VERSION 9）：上次同意的版本 >= 它就只讲这一项。 */
const ONE_NEW_ITEM_FROM_VERSION = 8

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
 */
export function TelemetryConsentDialog() {
  useTranslation('dialogs')
  const askOpen = useTelemetryStore((s) => s.askOpen)
  const choose = useTelemetryStore((s) => s.choose)
  const reconsent = useTelemetryStore((s) => s.settings?.needs_reconsent === true)
  // 上次同意的是 8 的人只多了一项（Pro 功能结果新增的三项功能）；更早的要看四项
  const onlyOneNew = useTelemetryStore((s) => (s.settings?.saved_consent_version ?? 0) >= ONE_NEW_ITEM_FROM_VERSION)
  const [detailsOpen, setDetailsOpen] = useState(false)
  const [variant, setVariant] = useState<ConsentArtId>(() => pickConsentVariant())
  const [wasOpen, setWasOpen] = useState(askOpen)
  // 每次从关到开重新抽一次、并把详情收回去；用「渲染期调整 state」而不是 effect，
  // 不会先画一帧旧的再跳。退场动画期间（askOpen 已为假）保持原样，不闪。
  if (askOpen !== wasOpen) {
    setWasOpen(askOpen)
    if (askOpen) {
      setVariant(pickConsentVariant())
      setDetailsOpen(false)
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
      title={tt('title')}
      description={tt(CONSENT_VARIANTS[variant].lead)}
      size="lg"
      anchor="telemetry-consent"
      footer={{
        // 主次可分、同尺寸同一行：「同意」是黑底白字的 primary；「暂不」是 secondary 再加一圈 border-strong
        // 描边——灰底胶囊在深色面板上偏淡，加描边才「同样醒目」（11-04 用户裁决）
        secondary: (
          <Button
            data-telemetry-decline
            variant="secondary"
            size="lg"
            className="inset-ring inset-ring-border-strong"
            onClick={() => void choose('disabled', 'first_run')}
          >
            {tt('decline')}
          </Button>
        ),
        primary: (
          <Button
            data-telemetry-allow
            variant="primary"
            size="lg"
            onClick={() => void choose('enabled', 'first_run')}
          >
            {tt(reconsent ? 'allowReconsent' : 'allow')}
          </Button>
        ),
      }}
    >
      <div className="flex min-h-0 flex-col" data-telemetry-variant={variant}>
        <ConsentArt id={variant} />
        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto px-7 pb-3 pt-5">
          <div className="flex flex-col gap-1.5">
            <h2 className="type-heading">{tt('title')}</h2>
            <p data-telemetry-lead className="text-sm leading-relaxed text-ink-2">
              {tt(CONSENT_VARIANTS[variant].lead)}
            </p>
            <p data-telemetry-fact className="text-sm leading-relaxed text-ink-2">
              {tt('fact')}
            </p>
          </div>
          <div className="flex items-center justify-between gap-2 border-t border-border pt-2.5 type-meta">
            <span className="text-ink-3">{tt('later')}</span>
            <button
              type="button"
              data-telemetry-details-toggle
              aria-expanded={detailsOpen}
              onClick={() => setDetailsOpen((v) => !v)}
              className="shrink-0 font-medium text-ink-2 underline underline-offset-2 hover:text-ink"
            >
              {tt(reconsent ? 'detailsReconsent' : 'details')}
            </button>
          </div>
          {detailsOpen && (
            <div data-telemetry-details className="flex flex-col gap-3 pb-1">
              {/* 重新同意（升版后）：「比上次多了什么」放成清晰的层次卡片，按句分行 */}
              {reconsent && (
                <div
                  data-telemetry-reconsent-delta
                  className="flex flex-col divide-y divide-border/70 rounded-md border border-border bg-surface px-3.5 py-1.5 text-xs leading-relaxed text-ink-2"
                >
                  {(onlyOneNew ? tt('reconsentDeltaOne', { pro: PRO_NAME }) : tt('reconsentDelta', { pro: PRO_NAME }))
                    .split(/(?<=[：；])|(?<=[;:]\s)/)
                    .filter(Boolean)
                    .map((line, i) => (
                      <span
                        key={i}
                        className={i === 0 ? 'py-1 font-medium text-ink' : 'py-1.5 text-ink-2'}
                      >
                        {line}
                      </span>
                    ))}
                </div>
              )}
              {/* 发什么 / 绝不发什么：双列 hairline 表格；标签列随文字宽（subgrid 对齐两行），西文标签比中文长得多 */}
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 divide-y divide-border/70 rounded-md bg-surface-hover px-3.5 py-1 type-meta">
                <div className="col-span-2 grid grid-cols-subgrid py-2">
                  <dt className="font-medium text-ink-2">{tt('sendsTitle')}</dt>
                  <dd data-telemetry-sends className="leading-relaxed text-ink-3">
                    {listJoin([tt('sendsVersion'), tt('sendsPlatform'), tt('sendsFeatures'), tt('sendsOutcome'), tt('sendsErrorSummary')])}
                  </dd>
                </div>
                <div className="col-span-2 grid grid-cols-subgrid py-2">
                  <dt className="font-medium text-ink-2">{tt('neverTitle')}</dt>
                  <dd data-telemetry-never className="leading-relaxed text-ink-2">
                    {listJoin([tt('neverFigures'), tt('neverScripts'), tt('neverPaths'), tt('neverData'), tt('neverPrompts')])}
                    {' · '}
                    <a
                      href={PRIVACY_DOC_URL}
                      target="_blank"
                      rel="noreferrer"
                      className="text-ink-3 underline underline-offset-2 hover:text-ink"
                    >
                      {tt('policy')}
                    </a>
                  </dd>
                </div>
              </dl>
            </div>
          )}
        </div>
      </div>
    </Dialog>
  )
}
