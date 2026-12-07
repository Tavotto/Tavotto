import { useAiStore } from '@/store/aiStore'
import type { AiAgentId, AiConnection, AiVendor } from '@/lib/api'
import { ChevronRight } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button } from '../../ui/Button'
import { BrandLogo } from '../BrandLogo'
import { AgentStepAction } from './AgentStepAction'
import { cx } from './copy'
import { loginAgentOf, methodsOf } from './vendors'
import { useLoginAfterInstall } from './useAgentInstall'
import { useLoginFlow } from './useLoginFlow'
import { useSiwcLogin } from './useSiwcLogin'

/** ChatGPT 订阅那一家：有「Continue with ChatGPT」（SIWC）的优先，否则是订阅登录里指向 codex 的；后端没给 = 找不到，首屏退回完整列表 */
export function chatgptVendorOf(vendors: AiVendor[]): AiVendor | undefined {
  return (
    vendors.find((v) => methodsOf(v).some((m) => m.kind === 'siwc')) ??
    vendors.find((v) => methodsOf(v).some((m) => m.kind === 'login' && loginAgentOf(v, m) === 'codex'))
  )
}

/** 新手首屏三行前面的图标（可选）：不传时保持原样——订阅那一行是厂商标志，另两行没有图标 */
export interface StarterIcons {
  subscription?: React.ReactNode
  key?: React.ReactNode
  other?: React.ReactNode
}

/** 订阅那一行：给了图标就换掉厂商标志，提示行与标签对齐；没给原样 */
function SubscriptionRow({
  vendor,
  icon,
  label = cx('starter.subscription'),
  button,
  hint,
}: {
  vendor: AiVendor
  icon?: React.ReactNode
  label?: string
  button: React.ReactNode
  hint: React.ReactNode
}) {
  if (icon == null)
    return (
      <li data-connect-starter="subscription" className="flex flex-col px-4 py-2">
        <div className="flex min-h-9 items-center gap-3">
          <BrandLogo logo={vendor.logo} size={24} />
          <span className="min-w-0 flex-1 text-base font-medium text-balance text-ink">{label}</span>
          <span className="flex shrink-0 items-center gap-2">{button}</span>
        </div>
        {hint && <div className="pl-9 pt-1">{hint}</div>}
      </li>
    )
  return (
    <li data-connect-starter="subscription" className="flex gap-3 px-4 py-2 [[data-story-compact]_&]:py-1">
      <span aria-hidden className="flex min-h-9 shrink-0 items-center">
        {icon}
      </span>
      <div className="flex min-w-0 flex-1 flex-col">
        {/* 一行放不下「短句 + 按钮」时按钮换到第二行、与短句起点左对齐；短句与按钮文字都不改、不折。
            短句按自身宽度占位（不按 0 宽起算），放不下才会真的换行，而不是被按钮盖住 */}
        <div className="flex min-h-9 flex-wrap items-center gap-x-3 gap-y-1">
          <span data-connect-starter-label="" className="flex-[1_0_auto] text-[length:var(--connect-row-text,var(--text-base))] font-medium whitespace-nowrap text-ink">
            {label}
          </span>
          <span data-connect-starter-action="" className="flex shrink-0 items-center gap-2">
            {button}
          </span>
        </div>
        {hint && <div className="pt-1">{hint}</div>}
      </div>
    </li>
  )
}

/** 「有订阅」一行的 ChatGPT 登录（SIWC）：浏览器里授权，不需要装任何命令行 AI */
function SiwcStarterRow({ vendor, onConnected, icon, label }: { vendor: AiVendor; onConnected: (c: AiConnection) => void; icon?: React.ReactNode; label?: string }) {
  const method = methodsOf(vendor).find((m) => m.kind === 'siwc')!
  const flow = useSiwcLogin(vendor, method, onConnected)
  return <SubscriptionRow vendor={vendor} icon={icon} label={label} button={flow.button} hint={flow.hint} />
}

/** 「有订阅」一行：ChatGPT 账号登录（codex 登录；没装则先应用内安装再登录） */
function ChatgptRow({ vendor, onConnected, icon, label }: { vendor: AiVendor; onConnected: (c: AiConnection) => void; icon?: React.ReactNode; label?: string }) {
  const method = methodsOf(vendor).find((m) => m.kind === 'login' && loginAgentOf(vendor, m) === 'codex')!
  const flow = useLoginFlow(vendor, method, onConnected)
  const owner = `starter:${vendor.id}`
  useLoginAfterInstall(loginAgentOf(vendor, method) as AiAgentId, owner, flow.begin)
  const agent = useAiStore((s) => s.caps?.agents.find((a) => a.id === loginAgentOf(vendor, method)))
  return (
    <SubscriptionRow
      vendor={vendor}
      icon={icon}
      label={label}
      button={method.available || !agent ? flow.button : <AgentStepAction agent={agent} owner={owner} />}
      hint={flow.hint}
    />
  )
}

/**
 * 「有订阅」那一行（`<li data-connect-starter="subscription">`）：有「Continue with ChatGPT」的走 SIWC，否则走 codex 登录。
 * 首屏三行里的第一行就是它；新手引导左栏的分层连接（`LayeredConnect`）也直接用这一行，不另写一份登录逻辑。
 * `label`：左侧那句话（不给 = 弹窗里的原文「有 ChatGPT 订阅：用 ChatGPT 账号登录」；分层编排给更短的一句，右边按钮已写明 ChatGPT）。
 */
export function SubscriptionStarterRow({
  vendor,
  onConnected,
  icon,
  label,
}: {
  vendor: AiVendor
  onConnected: (c: AiConnection) => void
  icon?: React.ReactNode
  label?: string
}) {
  return methodsOf(vendor).some((m) => m.kind === 'siwc') ? (
    <SiwcStarterRow vendor={vendor} onConnected={onConnected} icon={icon} label={label} />
  ) : (
    <ChatgptRow vendor={vendor} onConnected={onConnected} icon={icon} label={label} />
  )
}

/**
 * 新手首屏（还没有任何连接）：只有两条路——有 ChatGPT 订阅就登录；没有订阅就填一个 Key（点开才展开 Key 类厂商）。
 * 其余（Claude、兼容接口、账号登录…）收进「其他方式」。
 */
export function StarterChoices({
  chatgpt,
  keyVendors,
  keysOpen,
  onToggleKeys,
  onOther,
  onConnected,
  renderKeyRow,
  renderHostedRow,
  icons,
}: {
  chatgpt: AiVendor
  keyVendors: AiVendor[]
  keysOpen: boolean
  onToggleKeys: () => void
  onOther: () => void
  onConnected: (c: AiConnection) => void
  renderKeyRow: (v: AiVendor) => React.ReactNode
  /** 「Tavotto Agent」没有授权时的开通入口那一行（可选；没有 = 不画）。排在最前，与完整列表同序 */
  renderHostedRow?: () => React.ReactNode
  /** 三行前面的图标（可选，见 `StarterIcons`） */
  icons?: StarterIcons
}) {
  return (
    <>
      <ul className="-mx-4 flex flex-col">
        {renderHostedRow?.()}
        <SubscriptionStarterRow vendor={chatgpt} onConnected={onConnected} icon={icons?.subscription} />
        <li data-connect-starter="key" className="flex flex-col px-4 py-2">
          <div className="flex min-h-9 items-center gap-3">
            {icons?.key != null && (
              <span aria-hidden className="flex shrink-0 items-center">
                {icons.key}
              </span>
            )}
            <span className="min-w-0 flex-1 text-base font-medium text-ink">{cx('starter.key')}</span>
            <Button
              variant="secondary"
              size="sm"
              data-connect-starter-key
              aria-expanded={keysOpen}
              onClick={onToggleKeys}
            >
              {keysOpen ? <ChevronRight size={ICON_SIZE.xs} aria-hidden className="rotate-90" /> : cx('connect')}
            </Button>
          </div>
        </li>
        {keysOpen && keyVendors.map(renderKeyRow)}
      </ul>
      <div>
        <Button variant="ghost" size="sm" data-connect-starter-other onClick={onOther}>
          {icons?.other != null && (
            <span aria-hidden className="flex shrink-0 items-center">
              {icons.other}
            </span>
          )}
          {cx('starter.other')}
        </Button>
      </div>
    </>
  )
}

