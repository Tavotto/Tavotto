import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { formatDate, formatMonthDay, formatTime } from '@/i18n/format'
import { currentLocale } from '@/i18n'
import { cn } from '@/lib/utils'
import { PRODUCT_NAME, PRO_NAME, premiumPageUrl } from '@/lib/brand'
import { licenseVisible, useLicenseStore } from '@/store/licenseStore'
import type { LicenseUsage } from '@/lib/api'
import { FoundingPlate } from '../license/FoundingPlate'
import { LicenseRow } from '../settings/LicenseRow'
import { ProFeatures } from './ProFeatures'
import { SettingRow, SettingValueRow } from '../settings/SettingRow'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { ICON_SIZE } from '../ui/Icon'
import { ExternalLink } from '../ui/icons'
import { ProgressBar } from '../ui/ProgressBar'

const ps = (key: string, values?: Record<string, unknown>) =>
  translate(`pro.${key}`, { ns: 'dialogs', pro: PRO_NAME, ...(values ?? {}) })

const DAY_MS = 86_400_000
/** 档名 → 文案 key；不认识的档不显示这一行（不臆造名字） */
const TIER_KEYS = new Set(['year', 'season', 'sprint', 'team', 'perpetual'])

/** 80% 起给一行灰字（ADR 0200 §二）；比例是 0–1 的已用量 */
const NEAR_END = 0.8
/** 用量没取到时的补取间隔（毫秒），补四次（约一分钟）就停 */
const USAGE_RETRY_MS = [3000, 8000, 20_000, 45_000]
/** `setTimeout` 的上限；更远的时刻先到这里醒一次，再接着排 */
const MAX_TIMER_MS = 2 ** 31 - 1

/** 手上这份用量的话说到什么时刻为止（毫秒）：今日上限恢复、下次补充 / 可用期末里最早的一个；过了就得重取。没有时间字段是 Infinity */
function usageStaleAt(u: { period?: LicenseUsage['period']; day_reset_at?: number } | null): number {
  const period = u?.period && u.period.kind !== 'daily' ? u.period.at : Infinity
  return Math.min(u?.day_reset_at ?? Infinity, period) * 1000
}

/**
 * Pro 页（维护者 2026-11-24）：一页三块。
 *   1. 创始会员的铭牌（只有创始会员有）；
 *   2. 通行证：第一行是原来设置里那一行（输入激活码 / 购买 / 续费 / 解绑 / 找回；还没激活时打开这页就直接展开激活码格子，
 *      左轨 Pro 与设置里的「Pro 与激活」都落到这里，维护者 2026-11-28），下面补类型、剩余天数、设备名额
 *      （服务端没给就不显示这一行，不臆造）；
 *   3. 用量：内置 AI 一根细进度条（只显示比例，不显示 token 与钱），外部审阅一行字。
 * 未激活时用量两行都写「激活后可用」、不画空进度条；过期写「已到期」。入口没开（`PRODUCTION_LIVE = False`）时整页不存在。
 */
/** 用量下面那一行灰字：这是哪段时间的额度。只说一句，今日用完最先；老服务端没给时间就退回原来那句 */
function usageNote(used: number, period: LicenseUsage['period'], dayResetAt: number | undefined): string | undefined {
  // 恢复时刻已过（页面一直开着、重取还没回来）就不再说「今日用完」
  if (dayResetAt !== undefined && dayResetAt * 1000 > Date.now()) return ps('usage.dayFull', { time: formatTime(dayResetAt * 1000) })
  const near = used >= NEAR_END
  if (!period) return near ? ps('usage.nearEnd') : undefined
  const when =
    period.kind === 'daily'
      ? ps('usage.daily')
      : ps(period.kind === 'refill' ? 'usage.refill' : 'usage.until', { date: formatMonthDay(period.at * 1000) })
  if (near) return ps('usage.nearEndWhen', { when })
  if (period.kind === 'refill' && period.front_days)
    return ps('usage.front', { days: period.front_days, date: formatMonthDay(period.at * 1000) })
  return when
}

/** 用量还在取：一条静态占位短横（与脚本库 / 问题面板的骨架同一种写法），不出文字 */
function UsageSkeleton() {
  return (
    <span aria-hidden data-pro-usage-loading className="flex w-full items-center justify-end" aria-busy="true">
      <span className="h-2.5 w-24 rounded-xs bg-surface-hover opacity-65" />
    </span>
  )
}

export function ProPage() {
  useTranslation('dialogs')
  const status = useLicenseStore((s) => s.status)
  const usage = useLicenseStore((s) => s.usage)
  const account = useLicenseStore((s) => s.account)
  const loadAccount = useLicenseStore((s) => s.loadAccount)
  const load = useLicenseStore((s) => s.load)
  const loadUsage = useLicenseStore((s) => s.loadUsage)
  const state = licenseVisible(status) ? status.state : 'none'

  useEffect(() => {
    if (status === null) void load()
  }, [status, load])
  const refreshQuietly = useLicenseStore((s) => s.refreshQuietly)
  const openedExpired = state === 'expired'
  useEffect(() => {
    // 已过期：后台过期 30 天后不再每天刷新，续费之后打开这一页就刷新一次拿到新授权
    if (openedExpired) void refreshQuietly()
  }, [openedExpired, refreshQuietly])
  useEffect(() => {
    if (state === 'active' || state === 'expired' || state === 'perpetual') void loadAccount()
    if (state !== 'active') return
    // 刚激活时服务端可能还给不出用量（`remaining: null`，账上的金额没补齐，要等到第一次用内置 AI 才补），
    // 这时取一次就不再有人去取，要关掉再打开才好。没取到就按退避间隔再取（约一分钟后停）；窗口重新回到前台时仍没取到就再取一次。
    // 取到、状态变化或离开这一页就停。
    // 取到的话有时限（今日上限恢复、下次补充）：到点重取一次；睡眠期间定时器可能没按时走，回到前台时过了时限也重取
    let cancelled = false
    let timer: number | undefined
    let expiry: number | undefined
    const known = () => {
      const u = useLicenseStore.getState().usage
      return !!u && u.agent_used !== null && u.review_new_left !== null
    }
    const staleAt = () => usageStaleAt(useLicenseStore.getState().usage)
    const load = async () => {
      await loadUsage()
      if (cancelled) return
      window.clearTimeout(expiry)
      const wait = staleAt() - Date.now()
      // 已经过了的时限不排：服务端照旧回它时不能原地打转
      if (wait > 0 && Number.isFinite(wait))
        expiry = window.setTimeout(() => void attempt(0), Math.min(wait + 1000, MAX_TIMER_MS))
    }
    const attempt = async (n: number) => {
      window.clearTimeout(timer)
      await load()
      if (cancelled || known() || n >= USAGE_RETRY_MS.length) return
      timer = window.setTimeout(() => void attempt(n + 1), USAGE_RETRY_MS[n])
    }
    const onBack = () => {
      if (document.visibilityState === 'hidden' || (known() && staleAt() > Date.now())) return
      // 额外取一次，不动已排着的退避重试（取消它会让剩下的自动重试全丢）
      void load()
    }
    void attempt(0)
    document.addEventListener('visibilitychange', onBack)
    window.addEventListener('focus', onBack)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      window.clearTimeout(expiry)
      document.removeEventListener('visibilitychange', onBack)
      window.removeEventListener('focus', onBack)
    }
  }, [state, loadAccount, loadUsage])

  // 从 Stripe 管理页面回来：重读账户，取消之后「下次扣款」随即消失
  const renewing = account?.auto_renew !== undefined
  useEffect(() => {
    if (!renewing) return
    const again = () => void loadAccount()
    window.addEventListener('focus', again)
    return () => window.removeEventListener('focus', again)
  }, [renewing, loadAccount])

  if (!licenseVisible(status)) return null
  const active = state === 'active'
  const expired = state === 'expired'
  // 买断（ADR 0230）：在线期内照 active 显示、剩余天数指在线服务；在线期过后是 perpetual：本地功能照用，在线服务回到免费套餐——
  // 「在线服务已到期」只在通行证那一句里说一次，不出用量段（agy 审：三处复读、且「已到期」会被读成功能停用）
  const perpetual = state === 'perpetual'
  const buyout = status.perpetual !== undefined
  const shown = active || expired || perpetual
  const daysLeft = status.exp ? Math.max(0, Math.ceil((status.exp * 1000 - Date.now()) / DAY_MS)) : null

  // 没有在用的授权：这一页是介绍，去官网的链接跟在功能表标题右侧
  const intro = state === 'none' || state === 'revoked' || state === 'lapsed'
  // 自动续费开着：通行证那一句改说下次扣款日，「剩余天数」没有意义（会再续），不显示；本期没扣成（next_at 为 null）则照常显示有效期与剩余天数，按钮仍是管理（换卡）
  const autoRenew = shown ? account?.auto_renew : undefined
  const tierName = shown && account && TIER_KEYS.has(account.tier.key) ? ps(`tier.${account.tier.key}`) : undefined
  const rows: ReactNode[] = []
  if (active && daysLeft !== null && !autoRenew?.next_at) {
    rows.push(
      <SettingValueRow
        key="days"
        data-pro-row="days"
        label={ps(buyout ? 'days.onlineLabel' : 'days.label')}
        value={ps('days.value', { count: daysLeft })}
      />,
    )
  }
  if (shown && account) {
    rows.push(
      <SettingValueRow
        key="devices"
        data-pro-row="devices"
        label={ps('devices.label')}
        value={ps('devices.value', { used: account.devices.used, limit: account.devices.limit })}
      />,
    )
  }

  const agentName = `${PRODUCT_NAME} Agent`
  const used = usage?.agent_used ?? null
  const note = used === null ? undefined : usageNote(used, usage?.period, usage?.day_reset_at)
  const reviewLeft = usage?.review_new_left ?? null
  // 还没取回来（usage 为 null）≠ 取不到：前者画占位短横，只有请求真的结束且没有值才写「暂不可用」
  const loadingUsage = usage === null

  return (
    <div className="flex flex-col gap-6" data-pro-page data-pro-state={state}>
      {status.founding && (
        <FoundingPlate
          no={status.founding.no}
          since={status.founding.since}
          name={status.founding.name}
          onName={(n) => void useLicenseStore.getState().setPlateName(n)}
          isPublic={status.founding.public === true}
          onPublic={(v) => void useLicenseStore.getState().setPlatePublic(v)}
        />
      )}
      <LicenseRow
        plate={false}
        title={state === 'none' ? undefined : ps('pass')}
        label={tierName ?? (state === 'none' ? ps('pass') : undefined)}
        renewable={active && !buyout}
        autoEnter
        nextChargeAt={autoRenew?.next_at}
        extra={rows.length ? rows : undefined}
      />
      {intro || perpetual ? null : (
      <FormSection title={ps('usage.title')}>
        <FieldGroup>
          <SettingRow
            label={agentName}
            description={
              !active ? (
                <span data-pro-usage-note>{ps('usage.expired')}</span>
              ) : loadingUsage || used === null ? undefined : note ? (
                <span data-pro-usage-note>{note}</span>
              ) : undefined
            }
            data-pro-usage="agent"
            control="auto"
          >
            {active && loadingUsage && <UsageSkeleton />}
            {active && !loadingUsage && used === null && (
              <span className="text-sm text-ink-2" data-pro-usage-note>
                {ps('usage.unknown')}
              </span>
            )}
            {active && used !== null && (
              <div className="flex w-full items-center justify-end gap-3">
                <ProgressBar className="w-36 shrink-0" pct={Math.round(used * 100)} label={ps('usage.agentBar', { name: agentName })} />
                <span className={cn('shrink-0 text-sm tabular-nums', used >= NEAR_END ? 'font-medium text-ink' : 'text-ink-2')} data-pro-usage-pct>
                  {ps('usage.used', { pct: Math.round(used * 100) })}
                </span>
              </div>
            )}
          </SettingRow>
          <SettingRow
            label={ps('review.label')}
            description={!active ? <span data-pro-usage-note>{ps('usage.expired')}</span> : undefined}
            data-pro-usage="review"
          >
            {active && loadingUsage && <UsageSkeleton />}
            {active && !loadingUsage && (
              <span className="block w-full text-right text-sm tabular-nums text-ink-2" data-pro-usage-note>
                {reviewLeft !== null ? ps('review.left', { count: reviewLeft }) : ps('usage.unknown')}
              </span>
            )}
          </SettingRow>
        </FieldGroup>
      </FormSection>
      )}
      {/* Pro 包含什么：五项功能一张表，有演示的悬停浮出动画（2026-12-17 用户：买了不知道买到了什么）。
          还没激活 / 已过期时同一张表是介绍；买断过了在线期，在线的两项（内置 AI、审阅加量）由 `licenseHas` 判出不在，只淡下去、
          不再另说一遍「已到期」（那句只在通行证里说一次） */}
      {/* 逐项有没有只在「在用」的两态问（active / 买断）：已过期、吊销、没激活时列表是介绍，不把五行都写成「没有」 */}
      <ProFeatures
        status={status}
        owned={active || perpetual}
        action={intro && (
          <span className="type-caption" data-pro-learn>
            <button
              type="button"
              onClick={() => window.open(premiumPageUrl(currentLocale()), '_blank', 'noopener,noreferrer')}
              className="rounded-sm text-ink-2 underline decoration-current/35 underline-offset-[3px] hover:text-ink hover:decoration-current focus-visible:focus-ring outline-none"
            >
              {ps('learn.link', { pro: PRO_NAME })}
              <ExternalLink size={ICON_SIZE.xs} className="ml-1 inline" aria-hidden />
            </button>
          </span>
        )}
      />
      {/* 到期日只在通行证那一块里说；这里不重复 */}
      {active && status.exp ? <span className="sr-only">{formatDate(status.exp * 1000)}</span> : null}
    </div>
  )
}
