import { create } from 'zustand'
import {
  ApiError,
  activateLicense,
  fetchLicenseStatus,
  fetchLicenseAccount,
  fetchLicenseUsage,
  fetchReviewQuota,
  licenseCheckout,
  licenseRenewalPortal,
  refreshLicense,
  releaseLicense,
  setLicensePlateName,
  setLicensePlatePublic,
  type LicenseFailureCode,
  type LicenseAccount,
  type LicenseUsage,
  type LicenseStatus,
} from '@/lib/api'
import { currentLocale } from '@/i18n'
import { openAfterFetch } from '@/lib/openAfterFetch'
import { premiumPageUrl } from '@/lib/brand'

/**
 * 高级版授权的前端状态（ADR 0193 §八）。**前端不碰远程**：激活 / 刷新 / 解绑 / 建付款页都是本机引擎做，这里只遥控。
 * `status === null` = 还没问过；`{enabled:false}` = 入口整个不出现（`PRODUCTION_LIVE = False` 且没设测试端点）。
 * 失败只存稳定的码，一码一句话在界面层翻（`license.failure.*`）。
 */
const FAILURE_CODES: ReadonlySet<string> = new Set([
  'invalid_code',
  'device_limit',
  'device_cooldown',
  'revoked',
  'expired',
  'price_unavailable',
  'rate_limited',
  'network',
  'server',
  'local_storage',
  'client_error',
])

/**
 * 失败那一句话下面要不要多一个「联系作者」：只在**重试不会好**，或**重试过一次仍失败**时出现。
 *  - 一上来就出现：`local_storage`（本机写不下授权文件）、`client_error`（客户端 / 未识别的错误）；
 *  - 第二次起出现：`network`、`server`（偶发的先让用户重试）；`failCount` = 连续失败的联网操作数；
 *  - 其余（码不对、名额满、冷却期、限流、已失效 / 到期、价格暂不可用）都有明确的下一步，不出现。
 */
export function contactOffered(failure: LicenseFailureCode | null, failCount: number): boolean {
  if (failure === 'local_storage' || failure === 'client_error') return true
  return (failure === 'network' || failure === 'server') && failCount >= 2
}

/**
 * 「需要联网确认一下授权」（`lapsed`）由前端在后台自己办：载入状态时、联网恢复时静默刷新，失败按退避重试
 * （立即 1 次，之后 3 s / 10 s / 30 s / 2 min，最后每 10 min）；**连续失败 `LAPSED_HINT_AFTER` 次**才让那一句话和
 * 「现在确认」出现。只改调用时机，不碰授权判定与服务端协议。
 */
export const LAPSED_HINT_AFTER = 3
// 引擎对联网刷新有 60 s 节流（`engine/license.py` 的 REFRESH_MIN_S，force 也不绕过）：重试间隔都要跨过它，
// 否则第二、三次只是被节流挡回、并没有联网，却被记成失败、提前露出提示（Codex #3086）
const REFRESH_THROTTLE_MS = 61_000
const LAPSED_BACKOFF_MS = [0, REFRESH_THROTTLE_MS, 120_000, 300_000, 600_000]

/** 在后台办着（还没连续失败到该露出提示）：界面不画那句话与按钮 */
export const lapsedQuiet = (s: LicenseStatus | null, lapsedFails: number): boolean =>
  s?.enabled === true && s.state === 'lapsed' && lapsedFails < LAPSED_HINT_AFTER

function failureOf(e: unknown): LicenseFailureCode {
  const code = e instanceof ApiError ? e.message : ''
  return FAILURE_CODES.has(code) ? (code as LicenseFailureCode) : 'client_error'
}

interface LicenseState {
  status: LicenseStatus | null
  failure: LicenseFailureCode | null
  /** 连续失败的联网操作数（成功清零；清掉失败提示不清零）：「重试过一次仍失败」的判据 */
  failCount: number
  busy: boolean
  /** 后台自动刷新（`lapsed`）连续失败的次数；成功 / 状态不再是 lapsed 清零 */
  lapsedFails: number
  /** 激活链接（ADR 0242）带来的、校验过的码，等 Pro 页的 `LicenseRow` 填进格子（只预填、不提交）；填进去就清空 */
  prefill: string | null
  /** 账户详情（类型 / 设备名额）：null = 还没取 / 取不到（那几行不画） */
  account: Extract<LicenseAccount, { ok: true }> | null
  /** 用量：`null` = 还没取；字段 `null` = 暂时算不准（界面写「用量暂不可用」） */
  usage: { agent_used: number | null; review_new_left: number | null; period?: LicenseUsage['period']; day_reset_at?: number } | null
  loadAccount: () => Promise<void>
  loadUsage: () => Promise<void>
  load: () => Promise<void>
  activate: (code: string) => Promise<boolean>
  refresh: () => Promise<boolean>
  /** 静默刷新一次（失败不报错、不改失败提示）：打开 Pro 页时授权已过期就调一次 */
  refreshQuietly: () => Promise<void>
  release: () => Promise<boolean>
  /** 在系统浏览器打开官网价格页（新购） */
  buy: () => Promise<boolean>
  /** 给本机这一份续费：引擎带设备签名建同档付款页，到期日顺延、激活码不变 */
  renew: () => Promise<boolean>
  /** 打开 Stripe 的管理页面：取消自动续费、换卡（ADR 0193 修订 2026-12-18） */
  manageRenewal: () => Promise<boolean>
  /** 铭牌刻字：写本机（引擎 license/plate.json），不联网；失败就保持原名 */
  setPlateName: (name: string) => Promise<void>
  setPlatePublic: (isPublic: boolean) => Promise<void>
  clearFailure: () => void
  /** `lapsed` 时在后台静默刷新（带退避）；已在排期则不重复。载入状态与联网恢复时调 */
  autoRefreshLapsed: (restart?: boolean) => void
}

export const useLicenseStore = create<LicenseState>((set, get) => {
  let lapsedTimer: ReturnType<typeof setTimeout> | null = null
  const stopLapsed = () => {
    if (lapsedTimer !== null) clearTimeout(lapsedTimer)
    lapsedTimer = null
  }
  const isLapsed = () => {
    const st = get().status
    return st?.enabled === true && st.state === 'lapsed'
  }
  const lapsedAttempt = async (): Promise<void> => {
    lapsedTimer = null
    if (!isLapsed()) return
    if (get().busy) return schedule()
    try {
      const before = licenseHas(get().status, 'hosted-ai')
      const next = await refreshLicense()
      const stillLapsed = next?.enabled === true && next.state === 'lapsed'
      // `refreshed: false` 且仍 lapsed = 被引擎节流挡回、这次没有联网：不算一次失败，跨过节流再试
      const throttled = stillLapsed && (next as { refreshed?: boolean } | null)?.refreshed === false
      set({ status: next, lapsedFails: stillLapsed && !throttled ? get().lapsedFails + 1 : stillLapsed ? get().lapsedFails : 0 })
      if (throttled) {
        lapsedTimer = setTimeout(() => void lapsedAttempt(), REFRESH_THROTTLE_MS)
        return
      }
      if (licenseHas(next, 'hosted-ai') !== before) {
        void import('./aiStore').then((m) => m.useAiStore.getState().loadCaps(true))
      }
      if (stillLapsed) schedule()
    } catch (e) {
      const code = failureOf(e)
      // 已吊销 / 已到期：重试没有用，直接露出提示（走原来的手动路径）
      if (code === 'revoked' || code === 'expired') {
        set({ lapsedFails: LAPSED_HINT_AFTER })
        return
      }
      set({ lapsedFails: get().lapsedFails + 1 })
      schedule()
    }
  }
  const schedule = () => {
    if (lapsedTimer !== null || !isLapsed()) return
    const delay = LAPSED_BACKOFF_MS[Math.min(get().lapsedFails, LAPSED_BACKOFF_MS.length - 1)]
    lapsedTimer = setTimeout(() => void lapsedAttempt(), delay)
  }
  if (typeof window !== 'undefined') {
    // 网络恢复：从头来过（立即一次）
    window.addEventListener('online', () => get().autoRefreshLapsed(true))
  }
  const run = async (fn: () => Promise<LicenseStatus | null>): Promise<boolean> => {
    if (get().busy) return false
    set({ busy: true, failure: null })
    try {
      const before = licenseHas(get().status, 'hosted-ai')
      const next = await fn()
      set(next ? { status: next, busy: false, failCount: 0, lapsedFails: 0 } : { busy: false, failCount: 0 })
      // 「Tavotto Agent」那一行 / 连接随授权出现或消失：授权变了就重读连接视图（动态引入，免得与 aiStore 连成环）
      if (next && licenseHas(next, 'hosted-ai') !== before) {
        void import('./aiStore').then((m) => m.useAiStore.getState().loadCaps(true))
      }
      return true
    } catch (e) {
      set((s) => ({ busy: false, failure: failureOf(e), failCount: s.failCount + 1 }))
      return false
    }
  }
  return {
    status: null,
    failure: null,
    failCount: 0,
    busy: false,
    lapsedFails: 0,
    prefill: null,
    account: null,
    usage: null,
    loadAccount: async () => {
      try {
        const a = await fetchLicenseAccount()
        set({ account: a.ok ? a : null })
      } catch {
        set({ account: null })
      }
      // 引擎在 `/v1/me` 回「已作废」时会把本机令牌标为 revoked：取完账户再读一次本机状态（纯本机、不联网），页面才跟着变
      try {
        set({ status: await fetchLicenseStatus() })
      } catch {
        /* 读不到就保持现状 */
      }
    },
    loadUsage: async () => {
      // 两个来源互不拖累：任何一个失败都只是那一项「暂不可用」
      const [agent, review] = await Promise.allSettled([fetchLicenseUsage(), fetchReviewQuota()])
      const used = agent.status === 'fulfilled' ? agent.value.agent_used : null
      const left = review.status === 'fulfilled' ? review.value.new_left : null
      set({
        usage: {
          agent_used: typeof used === 'number' && Number.isFinite(used) ? Math.min(1, Math.max(0, used)) : null,
          review_new_left: typeof left === 'number' ? left : null,
          ...(agent.status === 'fulfilled' ? { period: agent.value.period, day_reset_at: agent.value.day_reset_at } : {}),
        },
      })
    },
    autoRefreshLapsed: (restart = false) => {
      if (!isLapsed()) {
        stopLapsed()
        return
      }
      if (restart) {
        stopLapsed()
        set({ lapsedFails: 0 })
      }
      schedule()
    },
    load: async () => {
      try {
        set({ status: await fetchLicenseStatus() })
        get().autoRefreshLapsed()
      } catch {
        // 老后端没有这个接口 / 暂时取不到：当作没有入口，不报错
        set({ status: { enabled: false } })
      }
    },
    activate: (code) => run(() => activateLicense(code.trim())),
    refresh: () => run(() => refreshLicense()),
    refreshQuietly: async () => {
      // 打开 Pro 页时、授权已过期：补一次刷新（后台过期 30 天后不再每天刷新，续费后靠这一次生效）。失败不打扰
      try {
        const before = licenseHas(get().status, 'hosted-ai')
        const next = await refreshLicense()
        set({ status: next })
        // 续费后静默拿回「Tavotto Agent」：与 `run()` 同一条通知，重读连接视图
        if (licenseHas(next, 'hosted-ai') !== before) {
          void import('./aiStore').then((m) => m.useAiStore.getState().loadCaps(true))
        }
      } catch {
        /* 断网 / 服务端失败：保持原状，用户仍可手动刷新 */
      }
    },
    release: () => run(() => releaseLicense()),
    buy: async () => {
      // 档位在官网价格页选，应用里不指定某一档；点了才出网，由系统浏览器打开
      window.open(premiumPageUrl(currentLocale()), '_blank', 'noopener,noreferrer')
      return true
    },
    renew: async () => {
      // 不能去官网价格页：那里的购买一律另开一份新授权与新码，不顺延原来的（ADR 0193 §三）。
      // 档位由服务端按这一份最近一笔购买定（`renew_<币种>`）；本机没有授权可续时才退回新购
      const st = get().status
      if (!st?.enabled || st.state === 'none' || st.state === 'revoked') return get().buy()
      const locale = currentLocale()
      return run(async () => {
        await openAfterFetch(async () => (await licenseCheckout(locale === 'zh-CN' ? 'renew_cny' : 'renew_usd', locale, true)).url)
        return null
      })
    },
    manageRenewal: () =>
      run(async () => {
        await openAfterFetch(async () => (await licenseRenewalPortal(currentLocale())).url)
        return null
      }),
    setPlateName: async (name) => {
      try {
        set({ status: await setLicensePlateName(name) })
      } catch {
        /* 刻不上就保持原名，不打扰 */
      }
    },
    setPlatePublic: async (isPublic) => {
      // 先勾上（引擎那头要联网同步，可能要几秒）；引擎回来以它为准，失败就退回原状
      const before = get().status
      if (before && 'founding' in before && before.founding)
        set({ status: { ...before, founding: { ...before.founding, public: isPublic } } })
      try {
        set({ status: await setLicensePlatePublic(isPublic) })
      } catch {
        set({ status: before })
      }
    },
    clearFailure: () => set({ failure: null }),
  }
})

/** 授权入口是否出现：能力开着才有；没问过 / 关着都当没有 */
export const licenseVisible = (s: LicenseStatus | null): s is Extract<LicenseStatus, { enabled: true }> =>
  s?.enabled === true

/** 某个功能键此刻是否解锁（付费功能的灰态判据；真正的权益判断在服务端，这里只决定画法） */
export const licenseHas = (s: LicenseStatus | null, feature: string): boolean =>
  s?.enabled === true && s.licensed && s.features.includes(feature)
