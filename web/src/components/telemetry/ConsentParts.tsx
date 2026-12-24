import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { listJoin } from '@/i18n/format'
import { PRIVACY_DOC_URL, PRO_NAME } from '@/lib/brand'
import { cn } from '@/lib/utils'
import { useTelemetryStore } from '@/store/telemetryStore'
import { Button } from '../ui/Button'
import { ConsentArt, type ConsentArtId } from './ConsentArt'

/**
 * 匿名统计询问的内容与两颗按钮，**两处共用同一份**：独立弹窗（`TelemetryConsentDialog`）与「新功能」卡的最后一页（ADR 0254）。
 * 文案、事实清单、两颗按钮同尺寸同一行这些规矩只在这里改。
 */

/** 文案在 dialogs:telemetry.* 下 */
export const consentText = (key: string, values?: Record<string, unknown>) =>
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

/** `inset`：左右内边距，跟着外壳走 */
export function ConsentBody({ variant, inset = 'px-7' }: { variant: ConsentArtId; inset?: string }) {
  useTranslation('dialogs')
  const reconsent = useTelemetryStore((s) => s.settings?.needs_reconsent === true)
  // 上次同意的是 8 的人只多了一项（Pro 功能结果新增的三项功能）；更早的要看四项
  const onlyOneNew = useTelemetryStore((s) => (s.settings?.saved_consent_version ?? 0) >= ONE_NEW_ITEM_FROM_VERSION)
  const [detailsOpen, setDetailsOpen] = useState(false)
  return (
    <div className="flex min-h-0 flex-col" data-telemetry-variant={variant}>
      <ConsentArt id={variant} />
      <div className={cn('flex min-h-0 flex-col gap-3 overflow-y-auto pb-3 pt-5', inset)}>
        <div className="flex flex-col gap-1.5">
          <h2 className="type-heading">{consentText('title')}</h2>
          <p data-telemetry-lead className="text-sm leading-relaxed text-ink-2">
            {consentText(CONSENT_VARIANTS[variant].lead)}
          </p>
          <p data-telemetry-fact className="text-sm leading-relaxed text-ink-2">
            {consentText('fact')}
          </p>
        </div>
        <div className="flex items-center justify-between gap-2 border-t border-border pt-2.5 type-meta">
          <span className="text-ink-3">{consentText('later')}</span>
          <button
            type="button"
            data-telemetry-details-toggle
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen((v) => !v)}
            className="shrink-0 font-medium text-ink-2 underline underline-offset-2 hover:text-ink"
          >
            {consentText(reconsent ? 'detailsReconsent' : 'details')}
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
                {(onlyOneNew ? consentText('reconsentDeltaOne', { pro: PRO_NAME }) : consentText('reconsentDelta', { pro: PRO_NAME }))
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
                <dt className="font-medium text-ink-2">{consentText('sendsTitle')}</dt>
                <dd data-telemetry-sends className="leading-relaxed text-ink-3">
                  {listJoin([consentText('sendsVersion'), consentText('sendsPlatform'), consentText('sendsFeatures'), consentText('sendsOutcome'), consentText('sendsErrorSummary')])}
                </dd>
              </div>
              <div className="col-span-2 grid grid-cols-subgrid py-2">
                <dt className="font-medium text-ink-2">{consentText('neverTitle')}</dt>
                <dd data-telemetry-never className="leading-relaxed text-ink-2">
                  {listJoin([consentText('neverFigures'), consentText('neverScripts'), consentText('neverPaths'), consentText('neverData'), consentText('neverPrompts')])}
                  {' · '}
                  <a
                    href={PRIVACY_DOC_URL}
                    target="_blank"
                    rel="noreferrer"
                    className="text-ink-3 underline underline-offset-2 hover:text-ink"
                  >
                    {consentText('policy')}
                  </a>
                </dd>
              </div>
            </dl>
          </div>
        )}
      </div>
    </div>
  )
}

/** 主次可分、同尺寸同一行：「同意」是黑底白字的 primary；「暂不」是 secondary 再加一圈 border-strong 描边（11-04 用户裁决） */
export function ConsentDecline({ onChosen }: { onChosen?: () => void }) {
  useTranslation('dialogs')
  const choose = useTelemetryStore((s) => s.choose)
  return (
    <Button
      data-telemetry-decline
      variant="secondary"
      size="lg"
      className="inset-ring inset-ring-border-strong"
      onClick={() => {
        onChosen?.()
        void choose('disabled', 'first_run')
      }}
    >
      {consentText('decline')}
    </Button>
  )
}

export function ConsentAllow({ onChosen }: { onChosen?: () => void }) {
  useTranslation('dialogs')
  const choose = useTelemetryStore((s) => s.choose)
  const reconsent = useTelemetryStore((s) => s.settings?.needs_reconsent === true)
  return (
    <Button
      data-telemetry-allow
      variant="primary"
      size="lg"
      onClick={() => {
        onChosen?.()
        void choose('enabled', 'first_run')
      }}
    >
      {consentText(reconsent ? 'allowReconsent' : 'allow')}
    </Button>
  )
}
