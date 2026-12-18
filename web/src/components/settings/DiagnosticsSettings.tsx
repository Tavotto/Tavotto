import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { fetchDiagnosticsSummary, postDiagnosticsBundle } from '@/lib/api'
import { buildDiagnosticPayload } from '@/diagnostics'
import { formatDateTime } from '@/i18n/format'
import { PRODUCT_NAME } from '@/lib/brand'
import { apiUrl, withProject } from '@/lib/session'
import { usePerfProbeStore } from '@/perf/probeStore'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'
import { useEnvStore } from '@/store/envStore'
import { useContactStore } from '@/store/contactStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { EngineEnvironmentCard } from '../EngineEnvironmentCard'
import { Check, RefreshCw, TriangleAlert } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button } from '../ui/Button'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { StatusPill } from '../ui/StatusPill'
import { CopyButton } from './CopyButton'
import { saveDiagnosticsZip } from './diagnosticsSave'
import { useWeComContactVisible, WeComContactRow } from './WeComContact'
import { PathValue } from './PathValue'
import { DiagnosticDisclosure, DiagnosticItem, SettingRow } from './SettingRow'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`settings.${key}`, { ns: 'dialogs', ...(values ?? {}) })
const en = (key: string, values?: Record<string, unknown>) =>
  translate(`engine.${key}`, { ns: 'errors', ...(values ?? {}) })

interface Check {
  id: string
  ok: boolean
  label: string
  detail: string
}

/**
 * 「编码 Agent」分区已经把每个 CLI 的状态说清了；诊断页不再重复它们
 * （ADR 0038 §诊断去重）。诊断包里照旧带着——那是给排障的人看的另一份。
 */
const DUPLICATED_ELSEWHERE = /^cli_/

/**
 * 设置 → 帮助与诊断（原「诊断」，ADR 0038）。
 *
 * **顺序：健康 → 报告 → 开发者**（2026-10-07 设计审计 §9.1 P0：「环境是否正常」此前排在最后）。与 #797 的
 * 「异步结果不挪动正在按的入口」同时成立的办法：**结论一行高度不变**——取数中与取数后是同一行（「运行环境」+
 * 一行现状 + 控件列），只把现状那句话从「正在检测…」换成「本页数据取自 …」、控件列多一枚结论胶囊；会随结果
 * 长高的东西（异常项逐条、各项检查结果、恢复卡）全部在**最后**的「检查结果」组里，报告与开发者两组的入口
 * 一个像素都不动（`e2e/perf-probe.spec.ts` 的 clickAcrossUpdate 量它）。
 *
 * 首屏只有三件事：**健康结论**、**诊断报告**（导出诊断包；复制诊断先预览脱敏后的文本，再复制）、**给开发者**
 * （记录拖动性能 + 技术详情，默认折叠）。渲染环境不正常时恢复入口整组常驻（那是缺件，不许折叠）。用哪个 Python、
 * 脚本运行目录等运行设置在「项目」页；内置包版本在「Python 库」，这里不重复。
 *
 * 审计 T47 的四条照旧：正常项默认折叠、说清检查的边界、两个环境不再同名、说清这一页的数据什么时候取的
 * （`/api/diagnostics` 没有服务端时间戳，说的是**本页取数的时刻**——解释器选择在后端是进程级缓存，重取不会重挑）。
 */
export function DiagnosticsSettings() {
  useTranslation('dialogs')
  const { env, refresh } = useEnvStore()
  const hasProject = useProjectStore((s) => s.phase === 'open')
  const [checks, setChecks] = useState<Check[] | null>(null)
  /** 本页取数的时刻。**不叫「最近检测」**：后端那几条里有进程级缓存的，
   *  重取不等于重挑解释器，说成"刚检测过"就是在替它担保。 */
  const [fetchedAt, setFetchedAt] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  /** 取数失败（网络 / 鉴权 / 后端出错，或回包里没有 checks）。**不能当成「零项异常」**：那会在拿不到结果时
   *  亮出「检查通过」的绿胶囊（Codex #828 P2） */
  const [failed, setFailed] = useState(false)

  const load = useCallback(async () => {
    setBusy(true)
    try {
      const r = await fetch(apiUrl('/api/diagnostics'), withProject())
      const d = r.ok ? await r.json() : null
      if (!Array.isArray(d?.checks)) throw new Error('diagnostics unavailable')
      setChecks((d.checks as Check[]).filter((c) => !DUPLICATED_ELSEWHERE.test(c.id)))
      setFetchedAt(Date.now())
      setFailed(false)
    } catch {
      setChecks([])
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    if (!env) void refresh()
  }, [env, refresh])
  useEffect(() => {
    void load()
  }, [load])

  const failing = (checks ?? []).filter((c) => !c.ok)
  const passing = (checks ?? []).filter((c) => c.ok)
  /** 恢复入口此刻在不在这一屏上——「下一步」指得着它才说得出口 */
  const repairCard = !!env && !env.ok
  /** 联系维护者一行只在中文界面出现；顶栏「联系作者」开着时企业微信收进那个对话框（审计 A2） */
  const showContact = useWeComContactVisible()
  const contactOn = useContactStore((s) => s.capability !== null)

  return (
    <div className="contents" data-diagnostics-page>
      {/* ---------------- 健康：结论一行 + 检查摘要一行（两行高度不随结果变） ---------------- */}
      <FormSection data-settings-anchor="diagnostics.health" data-diagnostics-health>
        <FieldGroup>
          <SettingRow
            label={
              checks === null ? (
                st('diagnostics.verdictLabel')
              ) : (
                <span data-diagnostics-summary className="flex items-center gap-1.5 font-medium">
                  {failed || failing.length ? (
                    <TriangleAlert
                      size={ICON_SIZE.md}
                      aria-hidden
                      className={failed ? 'text-warn-content' : 'text-danger-content'}
                    />
                  ) : (
                    <Check size={ICON_SIZE.md} aria-hidden className="text-ok" />
                  )}
                  {failed
                    ? st('diagnostics.summaryUnavailable')
                    : failing.length
                    ? st('diagnostics.summaryFailing', { count: failing.length })
                    : st('diagnostics.summaryOk')}
                </span>
              )
            }
          >
            <Button
              data-diagnostics-refetch
              variant="ghost"
              size="sm"
              loading={busy}
              onClick={() => void load()}
            >
              <RefreshCw size={ICON_SIZE.sm} aria-hidden />
              {st('diagnostics.refetch')}
            </Button>
          </SettingRow>
          {/* 第二行始终在：取数中说一句「正在检测」，取完是「N 项检查通过 + 取数时刻 ›」，展开即逐项明细 */}
          {checks === null ? (
            // 组里每行有 12px 上下内边距：min-h-7 放在**里层**，与展开行的 28px 按钮同高——放外层会少 10px，回包时下面的入口跟着挪
            <div data-diagnostics-loading>
              <div className="flex min-h-7 items-center text-base text-ink-2">{st('about.detecting')}</div>
            </div>
          ) : failed ? (
            <div>
              <div className="flex min-h-7 items-center text-base text-ink-2">{st('diagnostics.fetchFailed')}</div>
            </div>
          ) : passing.length > 0 ? (
            <DiagnosticDisclosure
              variant="row"
              title={st('diagnostics.okSummary', { count: passing.length })}
              value={fetchedAt !== null ? formatDateTime(fetchedAt) : undefined}
              data-diagnostics-ok-details
            >
              <ul className="flex flex-col gap-1">
                {passing.map((c) => (
                  <li key={c.id} className="flex items-center gap-1.5 text-sm">
                    <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-ok" />
                    <span className="sr-only">{st('about.checkOk')}</span>
                    <span className="text-ink-2">{checkLabel(c)}</span>
                  </li>
                ))}
              </ul>
            </DiagnosticDisclosure>
          ) : (
            <div>
              <div className="flex min-h-7 items-center text-base text-ink-2">
                {fetchedAt !== null ? formatDateTime(fetchedAt) : null}
              </div>
            </div>
          )}
        </FieldGroup>
      </FormSection>

      <DiagnosticsReportSection />

      {/* ---------------- 联系维护者（仅中文）+ 开发者选项：记录拖动性能 + 技术详情（默认折叠） ---------------- */}
      <FieldGroup data-settings-anchor="diagnostics.dev">
        {showContact && !contactOn && <WeComContactRow />}
        <DiagnosticDisclosure variant="row" title={st('diagnostics.devTitle')} data-diagnostics-dev>
          {/* 探针面板挂在画布上：主页（还没打开项目）没有它的落点 */}
          {hasProject && <PerfProbeRow />}
          {env?.ok && (
            <>
              {/* 两个环境曾经同名，于是两页的状态看起来对不上（审计 T47）：那句区分说明放在名字的悬停里，不夹在条目中间 */}
              <DiagnosticItem
                name={st('about.engineStatus')}
                title={st('diagnostics.envNote', { product: PRODUCT_NAME })}
                value={en(`sourceLabel.${env.source || 'unknown'}`, { product: PRODUCT_NAME })}
              />
              <DiagnosticItem name="matplotlib" value={env.matplotlib ?? '—'} />
            </>
          )}
          {(checks ?? [])
            // 与上面「matplotlib」一字不差的那条不再列第二遍（两行同名同值，读着像出了错）
            .filter((c) => c.ok && c.detail && !(env?.ok && c.id === 'matplotlib' && c.detail === env.matplotlib))
            .map((c) => (
              <DiagnosticItem
                key={c.id}
                name={checkLabel(c)}
                value={DIR_DETAIL_CHECKS.has(c.id) ? <PathValue path={c.detail} name={checkLabel(c)} /> : c.detail}
              />
            ))}
        </DiagnosticDisclosure>
      </FieldGroup>

      {/* ---------------- 检查结果：会随结果长高的都在这里（最后一组） ---------------- */}
      {(failing.length > 0 || repairCard) && (
        <FormSection title={st('diagnostics.resultsTitle')}>
          {failing.length > 0 && (
            <FieldGroup data-diagnostics-failures="">
              {failing.map((c) => (
                <FailingCheckRow key={c.id} check={c} repairCard={repairCard} />
              ))}
            </FieldGroup>
          )}
          {/* 缺件 / 损坏：恢复入口整组常驻（那时它给的是「自动安装 / 换解释器」） */}
          {repairCard && <EngineEnvironmentCard />}
        </FormSection>
      )}
    </div>
  )
}

/** 渲染引擎那一族：它们的下一步都指向这一页上的恢复入口。 */
const ENGINE_CHECKS = new Set(['worker_python', 'matplotlib', 'bundled_runtime'])

/**
 * `detail` 是一条**裸的目录路径**的那几项——只有它们能交给 `PathValue`
 * （中间省略的路径 + 展开看全文 + 复制，与写回确认框同一份实现）。
 *
 * 这是一张**点名的表，不是形状猜测**：`worker_python` 的 detail 是
 * `路径（来源）`、`bundled_runtime` 是 `Python 3.13 + 14 个包`，按路径去
 * 截它们只会截出半句话。后端那几行在 `app.py::api_diagnostics`。
 */
const DIR_DETAIL_CHECKS = new Set(['project_readable', 'project_writable'])

/**
 * 异常项的下一步（审计 T47）。
 *
 * **只登记确实说得出真实动作的那几条**：说不出来就不说——编一句「请检查配置」
 * 比不说更坏，它让人以为自己漏了什么。`registry_conflicts` 现在就没有登记，
 * 那条的处置路径我没能在代码里确认下来。
 *
 * 渲染引擎那三条指向的是这一页上的恢复入口，所以**只在它真的在的时候才说**
 * ——指着一个不存在的东西，比不给下一步更糟。
 */
function nextStepOf(id: string, repairCardVisible: boolean): string | null {
  if (ENGINE_CHECKS.has(id)) return repairCardVisible ? st('diagnostics.nextStep.engine') : null
  const text = translate(`settings.diagnostics.nextStep.${id}`, { ns: 'dialogs', defaultValue: '' })
  return text || null
}

/** 检查项的名字：登记过的翻，没登记的用后端给的那句（诊断数据，不翻）。 */
const checkLabel = (c: Check): string =>
  translate(`settings.about.check.${c.id}`, { ns: 'dialogs', defaultValue: c.label })

/**
 * 一条异常：名字 + 原因（诊断数据，不翻）+ 下一步（说明一行）+ 控件列一枚「异常」胶囊。
 * 目录类的原因走 `PathValue`（中间省略 + 展开 + 复制），在 fill 行里——现状槽只放文字。
 */
function FailingCheckRow({ check: c, repairCard }: { check: Check; repairCard: boolean }) {
  useTranslation('dialogs')
  const next = nextStepOf(c.id, repairCard)
  const dir = DIR_DETAIL_CHECKS.has(c.id)
  return (
    <SettingRow
      label={checkLabel(c)}
      data-diagnostics-check={c.id}
      status={dir ? undefined : <span className="break-all font-mono text-xs">{c.detail}</span>}
      description={next ? <span data-next-step>{next}</span> : undefined}
      below={dir ? <PathValue path={c.detail} name={checkLabel(c)} /> : undefined}
    >
      <StatusPill tone="danger">{st('about.checkFail')}</StatusPill>
    </SettingRow>
  )
}

/**
 * 性能分析（ADR 0075）：点「开始」关掉设置、在画布上挂出探针面板。报告只含
 * 数字，由用户自己保存、自己决定发给谁。
 */
function PerfProbeRow() {
  useTranslation('dialogs')
  const start = () => {
    if (usePerfProbeStore.getState().start()) useUiStore.getState().setSettingsOpen(false)
  }
  return (
    <SettingRow label={st('diagnostics.perfRow')} data-settings-anchor="diagnostics.perf">
      <Button variant="secondary" size="sm" onClick={start} data-perf-probe-start>
        {st('diagnostics.perfStart')}
      </Button>
    </SettingRow>
  )
}

/**
 * 诊断包（ADR 0016）。
 *
 * 以前是「给浏览器一个链接让它自己下」，现在必须走 POST：前端状态与交互轨迹
 * 只活在浏览器内存里，得随请求现交上去。代价是 zip 要过一遍前端内存——
 * 它只有几十到几百 KB，可以接受。
 *
 * **载荷是现采的**：点这个按钮之前，什么都没有被序列化过。
 */
async function downloadDiagnostics(): Promise<void> {
  saveDiagnosticsZip(await postDiagnosticsBundle(buildDiagnosticPayload()))
}

/**
 * 「诊断报告」组，自上而下（2026-10-21 起）：发送问题反馈 / 诊断摘要 / 联系维护者（仅中文）/ 诊断包。
 *
 *   * **诊断包**：导出（secondary）；结果（「诊断包已生成」/ 失败的人话）就是这一行的现状——此前它挤在分区头的
 *     按钮组里（2026-10-07 设计审计 §9.1）。问号说清包里有什么、没有什么。
 *   * **诊断摘要**：「复制诊断」先把脱敏后的文本摆出来，用户看过再复制；预览是这一行的 fill 行。文本由后端
 *     `/api/diagnostics/summary` 给（与诊断包同一份采集、同一道脱敏），前端不再自己拼一份。
 */
function DiagnosticsReportSection() {
  useTranslation('dialogs')
  const [phase, setPhase] = useState<'idle' | 'busy' | 'ready' | 'error'>('idle')
  const [text, setText] = useState('')
  const [bundle, setBundle] = useState<'idle' | 'busy' | 'done' | 'error'>('idle')
  /** 「发送问题反馈」此刻可不可用（本机判断，不联网；App 启动时取一次）。前端侧失败即关（没取到 / 关着）：没有就不画那一行。 */
  const sendCap = useDiagSendStore((s) => s.capability)
  /**
   * 顶栏「联系作者」开着（引擎说开）：企业微信行收进那个对话框（审计 A2）。「发送问题反馈」**仍开自己的确认框**——
   * 只有它有「额外内容」（源文件 / 崩溃报告 / 损坏的会话）的勾选框，联系作者附带的诊断包永远不带这些（0.20.0 用户反馈
   * 2026-11-04）；回信照样进「我的来信」（#1640）。诊断发送关着、联系作者开着时才退回联系作者对话框。
   */
  const contactOn = useContactStore((s) => s.capability !== null)
  useEffect(() => {
    void useDiagSendStore.getState().load()
  }, [])
  const prepare = async () => {
    setPhase('busy')
    try {
      const res = await fetchDiagnosticsSummary()
      setText(res.text)
      setPhase('ready')
    } catch {
      setPhase('error')
    }
  }
  const exportBundle = () => {
    setBundle('busy')
    void downloadDiagnostics()
      .then(() => setBundle('done'))
      .catch(() => setBundle('error'))
  }
  return (
    <FormSection title={st('diagnostics.reportTitle')} data-settings-anchor="diagnostics.report">
      <FieldGroup>
        {/* 第一行（2026-10-21，beta 0.19.0b1 反馈：最该点的入口放最前）。能力说明在 App 启动时就取了，设置页打开时基本已就绪；没取到则不画 */}
        {(sendCap || contactOn) && (
          <SettingRow
            label={st('diagnostics.send.row')}
            description={st('diagnostics.send.rowHint')}
            data-diagnostics-send
          >
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                if (sendCap) {
                  useDiagSendStore.getState().setOpen(true)
                } else {
                  useUiStore.getState().setSettingsOpen(false)
                  useContactStore.getState().setOpen(true)
                }
              }}
              data-diagnostics-send-open
            >
              {st('diagnostics.send.open')}
            </Button>
          </SettingRow>
        )}
        <SettingRow
          label={st('diagnostics.summaryLabel')}
          status={
            phase === 'error' ? (
              <span role="alert" className="text-danger-content">
                {st('diagnostics.prepareFailed')}
              </span>
            ) : undefined
          }
          below={
            phase === 'ready' ? (
              <div className="flex flex-col gap-1" data-diagnostics-preview>
                <p className="type-caption">{st('diagnostics.previewNote')}</p>
                <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-surface p-2 font-mono text-xs leading-relaxed text-ink-3">
                  {text}
                </pre>
              </div>
            ) : undefined
          }
        >
          {phase !== 'ready' ? (
            <Button variant="secondary" size="sm" onClick={() => void prepare()} disabled={phase === 'busy'}>
              {phase === 'busy' ? st('diagnostics.preparing') : st('diagnostics.copyReport')}
            </Button>
          ) : (
            <>
              <Button variant="ghost" size="sm" onClick={() => setPhase('idle')}>
                {st('diagnostics.hidePreview')}
              </Button>
              <CopyButton text={text} label={st('diagnostics.copyReport')} variant="secondary" />
            </>
          )}
        </SettingRow>
        <SettingRow
          label={st('diagnostics.bundleLabel')}
          help={
            <p>
              {st('about.diagnosticsHintBefore')}
              <strong className="font-medium text-ink">{st('about.diagnosticsHintStrong')}</strong>
              {st('about.diagnosticsHintAfter')}
            </p>
          }
          helpLabel={st('about.diagnosticsHelpAria')}
          status={
            bundle === 'done' ? (
              <span role="status">{st('about.exported')}</span>
            ) : bundle === 'error' ? (
              <span role="alert" className="text-danger-content">
                {st('about.exportFailed')}
              </span>
            ) : undefined
          }
          data-diagnostics-bundle
        >
          <Button variant="secondary" size="sm" onClick={exportBundle} disabled={bundle === 'busy'}>
            {bundle === 'busy' ? st('about.exporting') : st('about.exportBundle')}
          </Button>
        </SettingRow>
      </FieldGroup>
    </FormSection>
  )
}
