import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { currentLocale, t as translate } from '@/i18n'
import { fetchBuildVersion, type TelemetrySettings } from '@/lib/api'
import { PRO_NAME, PRODUCT_NAME, REPO_URL, privacyDocUrl, supportPageUrl } from '@/lib/brand'
import { paletteSource } from '@/lib/palette/catalog'
import { paletteUi } from '@/lib/paletteUi'
import { TELEMETRY_DISCLOSED_EVENTS } from '@/lib/telemetryDisclosure'
import { useContactStore } from '@/store/contactStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useUpdateStore } from '@/store/updateStore'
import { BrandMark } from '../ui/BrandMark'
import { buttonClass } from '../ui/buttonClass'
import { ICON_SIZE } from '../ui/Icon'
import { ExternalLink, Heart } from '../ui/icons'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { Toggle } from '../ui/Toggle'
import { DiagnosticDisclosure, SettingRow } from './SettingRow'
import { ProLinkRow } from './ProLinkRow'
import { UpdateSettings } from './UpdateSettings'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`settings.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 隐私、诊断与 About。
 *
 * 修改前这一页同时承担品牌、隐私长文、遥测说明、许可证、渲染环境（含**完整
 * 解释器绝对路径**）、CLI 状态和五条诊断项，全部平铺在首屏
 * （before/zh-1440-settings-about.png）。
 *
 * 现在这一页是三块（导航 id 仍是 `about`，不动 schema；2026-09-30 并进了「更新」）：
 *   1. 产品与版本（页首：标志 + 名字 + 版本 + 许可；右侧一颗「支持 Tavotto」，去官网的支持页）；
 *   2. 更新（`UpdateSettings`：自动检查 / 检查更新 / 有新版本时一条 accent Notice + 32px 主按钮）；
 *   3. 隐私与数据——**最短摘要常驻**，逐条数据清单进默认折叠的
 *      「会发送哪些数据」（审计 T49；此前那两段清单在小问号里，且已经与
 *      后端 `EVENTS` 表漂开了九条事件）。
 *
 * 渲染环境、健康检查、诊断包在 Session 19 起搬到了独立的「诊断」分区
 * （`DiagnosticsSettings.tsx`，ADR 0038）；内置包版本搬到了「包管理」。
 * 不许被折叠的：遥测开关本身、硬开关生效时的那句话。
 */
export function PrivacyAboutSettings() {
  useTranslation('dialogs')
  const statusVersion = useUpdateStore((s) => s.status?.current)
  const statusName = useUpdateStore((s) => s.status?.app_name)
  // 更新接口失败时 status 取不到——那时恰恰最需要看到版本号（排错、报 bug）。
  // 退回 `/api/version`（后端同一个 `current_version()`），status 取到之后仍以它为准
  const [fallback, setFallback] = useState<{ version?: string; app_name?: string }>({})
  useEffect(() => {
    if (statusVersion) return
    let live = true
    fetchBuildVersion()
      .then((r) => live && setFallback(r))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [statusVersion])
  const version = statusVersion ?? fallback.version
  const name = statusName ?? fallback.app_name ?? PRODUCT_NAME
  // 分区之间的间距由外壳统一给（`display: contents`）
  return (
    <div className="contents">
      <ProductBlock name={name} version={version} />
      {/* Pro：一行链接（内容在 Pro 页）；入口没开（PRODUCTION_LIVE = False）时整块不渲染（ADR 0193 §八） */}
      <ProLinkRow />
      {/* 「更新」并进这一页（2026-09-30）：版本在上、检查更新紧随其后，再是隐私 */}
      <UpdateSettings />
      <PrivacyBlock />
      {/* 第三方致谢：页面最底部、默认收起（用户实测：一大段挤在版本下面太乱）；内容原样保留 */}
      {paletteUi() && <CreditsFold />}
      <LicenseFooter />
    </div>
  )
}

function ProductBlock({ name, version }: { name: string; version?: string }) {
  // 「关于」是牌面（2026-12-17 用户：删掉不必要的说明文字，干净有质感）：居中的一块——标志、名字、版本、支持。
  // 一句话的产品描述去掉；许可与源代码链接移到页底一行小字（`LicenseFooter`），不删
  return (
    <div className="flex flex-col items-center gap-3 pb-2 pt-4 text-center" data-settings-anchor="about.support">
      <div className="flex flex-col items-center gap-2" data-about-product>
        {/* About 是标志唯一允许的 full 档界面位置（54px，弹窗白底用默认灰） */}
        <BrandMark size={54} />
        <div className="flex flex-col items-center gap-0.5">
          <p className="type-heading">{name}</p>
          {version && <p className="text-sm tabular-nums text-ink-3" data-about-version>{`v${version}`}</p>}
        </div>
      </div>
      {/* 只是一条去官网的链接：点了才出网，由系统浏览器打开；页内不嵌任何捐赠服务 */}
      <a
        href={supportPageUrl(currentLocale())}
        target="_blank"
        rel="noreferrer"
        data-about-support
        className={buttonClass({ variant: 'secondary', size: 'md', className: 'shrink-0' })}
      >
        {/* 红色实心爱心（用户要求 2026-10-22）：危险色 token，深浅两套主题各自有值；纯装饰，字已说全 */}
        <Heart size={ICON_SIZE.sm} filled className="text-danger" data-about-support-heart aria-hidden />
        {st('about.support', { product: PRODUCT_NAME })}
        <ExternalLink size={ICON_SIZE.xs} aria-hidden />
      </a>
    </div>
  )
}

/** 页底一行：许可与源代码（AGPL 的源代码入口常驻，只是不再挤在牌面上） */
function LicenseFooter() {
  return (
    <p className="type-meta text-center text-ink-3" data-about-license>
      {st('about.licenseBefore')}{' '}
      <a
        href={REPO_URL}
        target="_blank"
        rel="noreferrer"
        // 正文句子里的链接必须**不靠颜色**也能认出来（axe link-in-text-block，serious）
        className="text-ink-2 underline underline-offset-2 hover:text-ink"
      >
        {st('about.source')}
      </a>
      {st('about.licenseAfter')}
    </p>
  )
}

/**
 * 推荐配色收录的方案来源：一句话 + Crameri 要求的引用（引文是出版物原文，不翻译）。
 * 放在页面最底部的「致谢」折叠里（默认收起）；入口没开时整块不出现（ADR 0210 §三）。
 */
function CreditsFold() {
  const crameri = paletteSource('crameri')
  const ref = useRef<HTMLDivElement>(null)
  // 展开后把整段滚进视野，并与页边距同样留出底部间距（不让最后一行贴着弹窗底边）
  const reveal = () => {
    const el = ref.current
    if (!el) return
    el.style.scrollMarginBottom = '28px'
    const go = () => el.scrollIntoView?.({ block: 'nearest' })
    requestAnimationFrame(() => requestAnimationFrame(go))
    window.setTimeout(go, 120)
  }
  return (
    <div ref={ref} onClick={reveal}>
    <FieldGroup>
    <DiagnosticDisclosure variant="row" data-about-credits title={st('about.creditsTitle')}>
      <p className="type-caption" data-about-palette-credits>
        {st('about.paletteCredits')}
        {crameri?.cite && (
          <>
            {' '}
            <span data-about-palette-cite>
              {crameri.cite}
              {crameri.doi ? ` doi:${crameri.doi}` : ''}
            </span>
          </>
        )}
      </p>
    </DiagnosticDisclosure>
    </FieldGroup>
    </div>
  )
}

/**
 * 隐私与数据。
 *
 * **最短摘要必须常驻**——它是用户判断「这东西会不会上传我的图」的依据，
 * 属于隐私授权，不许折叠。
 *
 * ① **同意是三档，界面也得说得出三档。** 控件是一个滑动开关（`role="switch"`，只表达开 / 关），可写的只有
 *    开 / 关两档（回不到 unset 是对的，表过态就是表过态）。行上的现状**只说开关说不出的那两种**
 *    （2026-10-07 设计审计 §9.1：此前现状把开关的「开启 / 关闭」再念一遍）：
 *      * `unset` —— 「尚未选择」：还没问过，不是用户说了不；
 *      * 同意过、但同意的是上一版采集范围（后端升了 `CONSENT_VERSION`）—— 「待重新确认」：此刻一个字节都不发，
 *        开关画成关，不能画成「已开启」。
 *    于是三档仍然可辨：开着 = 同意；关着且没有现状 = 拒绝；关着且写着「尚未选择」= 还没问过。
 *    硬开关那一档的第一层是「已由本机配置关闭」，环境变量名是第二层。
 *
 * ② **「会发送什么」不再是一段会过期的散文。** 见 `lib/telemetryDisclosure.ts`：
 *    每条事件一行，与后端 `EVENTS` 表严格同源，默认折叠（组里一行原地展开）。
 */
function PrivacyBlock() {
  useTranslation('dialogs')
  const settings = useTelemetryStore((s) => s.settings)
  const choose = useTelemetryStore((s) => s.choose)
  const load = useTelemetryStore((s) => s.load)
  useEffect(() => {
    if (!settings) void load()
  }, [settings, load])

  const hard = settings?.hard_disabled ?? false
  // 首次 `load()` 还在路上时 `settings` 是 null，`hard` 算出来是 false——两档
  // 都点得动。那一下会与在途的 GET 赛跑：PATCH 先回来写下同意态，随后那份
  // **陈旧**的 GET 响应把它连同 `lib/telemetry` 的缓存一起覆盖掉（评审 #300-4）。
  const pending = !settings
  const enabled = settings?.consent === 'enabled' && !settings.needs_reconsent
  return (
    <FormSection title={st('about.privacyTitle')} data-settings-anchor="about.telemetry">
      <FieldGroup>
        {/* 一句话摘要是这一行的说明（常驻，不折叠）：它是隐私承诺，不是说明文字 */}
        <SettingRow
          label={st('about.telemetry.title')}
          control="auto"
          description={st('about.telemetry.summary')}
          status={
            hard ? (
              // 哪个环境变量关的：放进悬停，不在开关旁再堆一行（2026-12-17 维护者）
              <span data-telemetry-hard-detail title={st('about.telemetry.hardDisabledDetail', { env: 'TAVOTTO_NO_TELEMETRY=1' })}>
                {st('about.telemetry.hardDisabled')}
              </span>
            ) : (
              consentStatus(settings)
            )
          }
        >
          {/* 滑动开关只表达开 / 关（unset 与待重新确认都画成关），开关说不出的那两种由
              行内现状那句话说。`choose` 只收得到开 / 关两档，所以界面上说得出 unset，却写不回 unset */}
          <Toggle
            checked={enabled}
            aria-label={st('about.telemetry.toggle')}
            disabled={hard || pending}
            onChange={(next) => void choose(next ? 'enabled' : 'disabled', 'settings')}
          />
        </SettingRow>
        <TelemetryDataDisclosure />
        <div>
          <a
            href={privacyDocUrl(currentLocale())}
            target="_blank"
            rel="noreferrer"
            className="text-sm text-ink-2 underline underline-offset-2 hover:text-ink"
          >
            {st('about.telemetry.policy')}
          </a>
        </div>
      </FieldGroup>
    </FormSection>
  )
}

/**
 * 行内现状：**只说开关说不出的那两种**（见上）。开着 / 关着就是开关本身，不再念一遍。
 * 硬开关那一档不在这里：它有自己那句常驻的话，说的是「不是你关的」。
 */
function consentStatus(settings: TelemetrySettings | null): string | undefined {
  if (!settings) return undefined
  if (settings.consent === 'unset') return st('about.telemetry.unset')
  if (settings.consent === 'enabled' && settings.needs_reconsent) return st('about.telemetry.needsReconsent')
  return undefined
}

/** 「事件名：内容」拆成两列；上限放到 60 字是给西文的长事件名用的，中文都在 26 字以内 */
function splitEventLine(raw: string): [string | null, string] {
  const m = raw.match(/^([^：:]{2,60})[：:]\s*(.+)$/)
  if (!m) return [null, raw]
  return [m[1], m[2]]
}

/**
 * 「会发送哪些数据」。默认折叠——它是一张清单，读一次就够，不该每次打开设置
 * 都占半屏；但它必须**在同意之前就读得到**，所以留在这一页上而不是文档里。
 *
 * 列的是 `EVENTS` 的每一条，逐条说清它带的字段（见 `lib/telemetryDisclosure.ts`
 * 的同源约定）。「跨启动稳定」那句要突出：没有它，读者会以为每次启动都是全新
 * 的匿名身份，而我们确实靠它算留存。
 */
function TelemetryDataDisclosure() {
  // 「发送问题反馈」只在维护者打开时才存在；存在时这页的网络摘要要多说一句（ADR 0118）。默认关闭 = 不多说。
  const diagSend = useDiagSendStore((s) => s.capability !== null)
  const contact = useContactStore((s) => s.capability !== null)
  useTranslation('dialogs')
  const networkLines = `${st('about.privacy', { product: PRODUCT_NAME, pro: PRO_NAME })}${diagSend ? ` ${st('about.privacySend')}` : ''}${contact ? ` ${st('about.privacyContact')}` : ''} ${st('about.privacyAgentRead')}`
    .split(/(?<=[。])\s*|(?<=\.)\s+/)
    .map((s) => s.trim())
    .filter(Boolean)

  return (
    <DiagnosticDisclosure variant="row" data-privacy-disclosure title={st('about.telemetry.detailsTitle')}>
      <div className="flex flex-col gap-3 pt-1">
        {/* 最重要的承诺置顶，一眼回答「会不会传我的图」 */}
        <p className="type-caption rounded-md bg-surface-hover px-3 py-2 leading-relaxed text-ink-2">
          <strong className="font-medium text-ink">{st('about.telemetry.neverLabel')}</strong>
          {st('about.telemetry.never')}
        </p>

        {/* 事件清单：去掉散乱圆点，拆成「事件名 · 内容」对齐行 */}
        <div className="flex flex-col gap-2 rounded-md border border-border bg-surface px-3 py-2.5">
          <div className="flex flex-col gap-1 border-b border-border pb-2">
            <p className="type-caption leading-relaxed">{st('about.telemetry.autoProps')}</p>
            <p className="type-caption leading-relaxed">
              {st('about.telemetry.sendsBefore')}
              <strong className="font-medium text-ink">{st('about.telemetry.sendsPersist')}</strong>
              {st('about.telemetry.sendsAfter')}
            </p>
          </div>
          <ul
            data-telemetry-disclosure
            className="type-caption flex flex-col divide-y divide-border/70"
          >
            {TELEMETRY_DISCLOSED_EVENTS.map((event) => {
              const raw = st(`about.telemetry.sends.${event}`, { pro: PRO_NAME })
              const [title, desc] = splitEventLine(raw)
              return (
                <li
                  key={event}
                  data-telemetry-event={event}
                  className="grid grid-cols-1 gap-x-3 gap-y-0.5 py-1.5 sm:grid-cols-[148px_1fr]"
                >
                  {title ? (
                    <>
                      <span className="font-medium text-ink-2">{title}</span>
                      <span className="leading-relaxed text-ink-3">{desc}</span>
                    </>
                  ) : (
                    <span className="leading-relaxed text-ink-3 sm:col-span-2">{raw}</span>
                  )}
                </li>
              )
            })}
          </ul>
          <p data-telemetry-error-summary className="type-caption border-t border-border pt-2 leading-relaxed">
            {st('about.telemetry.errorSummary')}
          </p>
        </div>

        {/* 本地处理与联网边界：每一条独立成行，留出呼吸感 */}
        <div
          data-privacy-network-summary
          className="type-caption flex flex-col divide-y divide-border/70 rounded-md border border-border bg-surface px-3 py-1"
        >
          {networkLines.map((line, i) => (
            <p key={i} className="py-2 leading-relaxed text-ink-2">
              {line}
            </p>
          ))}
        </div>
      </div>
    </DiagnosticDisclosure>
  )
}
