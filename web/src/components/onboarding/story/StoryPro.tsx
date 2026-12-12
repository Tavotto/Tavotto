import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { refreshCaps } from '@/components/settings/connectAi/useCapsWatch'
import { t as translate } from '@/i18n'
import { PRO_NAME } from '@/lib/brand'
import { useLicenseStore } from '@/store/licenseStore'
import { burstFrom } from '../../license/burst'
import { CODE_LEN, CodeCapsule, formatCode, type CapsulePhase } from '../../license/CodeCapsule'
import { Button } from '../../ui/Button'
import { ICON_SIZE } from '../../ui/Icon'
import { ExternalLink } from '../../ui/icons'

const st = (key: string, values?: Record<string, unknown>) => translate(`settings.license.${key}`, { ns: 'dialogs', pro: PRO_NAME, ...(values ?? {}) })

/**
 * 助手站连接区里「没有 AI：用高级版」那一层：一句说明 + 产品真实的激活码胶囊（`license/CodeCapsule`）+「购买」（系统浏览器打开官网价格页，
 * 应用里不显示价格）。激活、购买都经 `licenseStore`（与设置页 `LicenseRow` 同一份动作）；这里只是更轻的外形——没有设置页的分组底色卡、
 * 铭牌与解绑，失败只换那一句话。这一层只在许可状态可用（`licenseVisible`）时由调用方给出。
 */
export function StoryPro() {
  useTranslation('dialogs')
  const status = useLicenseStore((s) => s.status)
  const failure = useLicenseStore((s) => s.failure)
  const busy = useLicenseStore((s) => s.busy)
  const { activate, buy, clearFailure } = useLicenseStore.getState()
  const [entering, setEntering] = useState(false)
  const [code, setCode] = useState('')
  const [celebrating, setCelebrating] = useState(false)
  const [shakeKey, setShakeKey] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  const timers = useRef<number[]>([])
  const stopBurst = useRef<(() => void) | null>(null)
  useEffect(
    () => () => {
      timers.current.forEach((id) => window.clearTimeout(id))
      stopBurst.current?.()
    },
    [],
  )

  const active = status?.enabled === true && status.state === 'active'
  const submit = async () => {
    if (code.length !== CODE_LEN || busy) return
    if (await activate(formatCode(code))) {
      setCelebrating(true)
      timers.current.push(
        window.setTimeout(() => {
          const el = box.current?.querySelector('[data-license-capsule]')
          if (el) stopBurst.current = burstFrom(el)
        }, 140),
      )
      // 激活之后能力表可能跟着变：重读一次（连接区据此决定是否收成「已连接」）
      void refreshCaps()
    } else if (useLicenseStore.getState().failure === 'invalid_code') {
      setShakeKey((k) => k + 1)
    }
  }
  const phase: CapsulePhase = celebrating || active ? 'done' : !entering ? 'pill' : busy ? 'verifying' : 'entry'
  const hint = translate('onboarding.story.connect.proHint', { ns: 'dialogs', pro: PRO_NAME })
  const done = st('activated', { pro: PRO_NAME })
  const line = failure ? st(`failure.${failure}`, { defaultValue: st('failure.client_error') }) : active ? done : hint

  return (
    <div data-story-pro="" className="flex flex-col gap-3 pt-1">
      <p data-story-pro-line="" className="text-sm leading-[1.5] text-ink-3">
        {line}
      </p>
      <div ref={box} className="flex flex-wrap items-center gap-3">
        <CodeCapsule
          phase={phase}
          value={code}
          onValueChange={(v) => {
            setCode(v)
            if (failure) clearFailure()
          }}
          onOpen={() => {
            clearFailure()
            setEntering(true)
          }}
          onSubmit={() => void submit()}
          onCancel={() => {
            setEntering(false)
            setCode('')
            clearFailure()
          }}
          bad={failure === 'invalid_code'}
          shakeKey={shakeKey}
        />
        {!active && (
          <Button variant="ghost" onClick={() => void buy()} data-license-action="buy">
            {st('action.buy')}
            <ExternalLink size={ICON_SIZE.xs} className="text-ink-2" aria-hidden />
          </Button>
        )}
      </div>
    </div>
  )
}
