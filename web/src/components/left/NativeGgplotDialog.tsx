import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import {
  ApiError,
  NATIVE_GGPLOT_LAST_PLOT,
  type RScriptSizes,
  backendErrorText,
  fetchGgplotRuntime,
  findNativeGgplotObjects,
  installNativeGgplotPackages,
  inviteNativeGgplot,
} from '@/lib/api'
import { pickAnyFile, pickDirectory } from '@/lib/desktop'
import { t as translate } from '@/i18n'
import { resolvePageColumns } from '@/lib/pageColumns'
import { rRunDefaultSizeMm, rScriptSizeMm } from '@/lib/rRunSize'
import { useDocumentStore } from '@/store/documentStore'
import { toCatalog, useProfileStore } from '@/store/profileStore'
import { rInstallCommand, useNativeSessionStore } from '@/store/nativeSessionStore'
import { useAiFixStore, type AiFixEntry, type AiFixRef } from '@/store/aiFixStore'
import { aiFixFlow } from '../AiFixFlow'
import { R_ENV_FAILURES, type RFailure, RFixBody } from '../RFix'
import { cn } from '@/lib/utils'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { TextArea, TextInput } from '../ui/Input'
import { ProgressBar } from '../ui/ProgressBar'
import { Segmented } from '../ui/Segmented'
import { CopyAction } from '../ai/CopyAction'

const sc = (key: string, values?: Record<string, unknown>) =>
  translate(`scripts.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 对话框的四屏：填表 / 脚本里有多张图时选一张 / 一张都没找到 / R 起不来时的 AI 修复（ADR 0221 修订 §十二-1，第 15 期） */
type View = 'form' | 'pick' | 'none' | 'fix'

const framePt = (width: string, height: string): [number, number] =>
  [Number(width) * 72 / 25.4, Number(height) * 72 / 25.4]

/** 对话框里发起的 R 修复在 aiFixStore 里的键：还没有会话卡，按脚本记 */
const rDialogFixKey = (script: string) => `r-dialog:${script}`

/**
 * 「用 R 运行」对话框（ADR 0224）。图形对象名可以留空：先让后端**只解析、不执行**地找脚本里的 ggplot 对象——
 * 只有一个就直接用；多个让用户选（名字 + 行号）；一个变量都没有但脚本 print / ggsave 过图就取 `last_plot()`；都没有给「一张都没找到」。
 */
export function NativeGgplotDialog({
  script,
  onClose,
  onStarted,
}: {
  script: string
  onClose: () => void
  /** 脚本真的跑起来了（不是取消）：之后由会话卡接着展示 */
  onStarted?: () => void
}) {
  useTranslation('workspace')
  const [object, setObject] = useState('')
  const [rscript, setRscript] = useState('')
  const [library, setLibrary] = useState('')
  // 初值先用脚本自己写的尺寸（ggsave 等）：字号是按它配的，换小图幅会把绘图区挤没；读不出才跟当前画布规范的
  // 单栏宽走（抓进来就是 100%）。用户手填的值（非 null）照旧优先
  const [sizes, setSizes] = useState<RScriptSizes | null>(null)
  const sizesRead = useRef<Promise<RScriptSizes | null>>(Promise.resolve(null))
  const binding = useDocumentStore((s) => s.doc.profile)
  const specs = useProfileStore((s) => s.specs)
  const specsLoaded = useProfileStore((s) => s.loaded)
  const suggested = useMemo(
    () => rRunDefaultSizeMm(resolvePageColumns(binding, toCatalog(specs), specsLoaded).columns),
    [binding, specs, specsLoaded],
  )
  const [typedWidth, setWidth] = useState<string | null>(null)
  const [typedHeight, setHeight] = useState<string | null>(null)
  const sizeFor = (name: string, from: RScriptSizes | null) => {
    const initial = rScriptSizeMm(from, name) ?? suggested
    return {
      width: typedWidth ?? String(initial?.width ?? 152.4),
      height: typedHeight ?? String(initial?.height ?? 101.6),
    }
  }
  const { width, height } = sizeFor(object.trim(), sizes)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [mode, setMode] = useState<'run' | 'connect'>('run')
  const [view, setView] = useState<View>('form')
  const [candidates, setCandidates] = useState<{ name: string; line: number }[]>([])
  const [picked, setPicked] = useState('')
  const [invitation, setInvitation] = useState<{ command: string; expires_in: number } | null>(null)
  /** 找图这一步就发现缺包（新机器常连 jsonlite 都没有）：就地给「安装这些包」，不让人卡在一句话上 */
  const [missing, setMissing] = useState<string[]>([])
  /** 就地安装的进展：安装中保留缺包提示并显示进度；失败后主按钮改「重试」 */
  const [installing, setInstalling] = useState(false)
  const [installFailed, setInstallFailed] = useState(false)
  /** 这次失败是 R 环境类的（与会话卡同一张 `R_ENV_FAILURES`）：报错那一行给「让 AI 修复」 */
  const [failure, setFailure] = useState<RFailure | null>(null)
  /** AI 修好后改了表单里的 Rscript / 包库：等这一轮渲染提交后再按新值运行 */
  const [pendingRun, setPendingRun] = useState(false)
  const fixKey = rDialogFixKey(script)
  const fix = useAiFixStore((s) => s.entries[fixKey])
  const fixResult = useAiFixStore((s) => s.rDialogResults[fixKey])
  // 点了「让 AI 修复」、条目还没落下（先要探测本机 AI）：这段时间仍停在修复这一屏
  const [fixRequesting, setFixRequesting] = useState<AiFixRef | null>(null)
  const [owner] = useState(() => captureProjectEpoch())
  const objectInput = useRef<HTMLInputElement>(null)
  // 修复 AI 为这个脚本记住过 Rscript / 包库（用户在卡上确认过）：预填出来，看得见、改得了；用户已经填了的不覆盖
  useEffect(() => {
    let live = true
    const read = fetchGgplotRuntime(script)
    sizesRead.current = read.then((saved) => saved.sizes ?? null, () => null)
    read
      .then((saved) => {
        if (!live || !owner.still()) return
        setSizes(saved.sizes ?? null)
        if (saved.rscript) setRscript((cur) => cur || saved.rscript || '')
        if (saved.library) setLibrary((cur) => cur || saved.library || '')
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [script, owner])
  const dimensions = framePt(width, height)
  /** 真正交出去的图幅：点得比预填快时等它读完；自动找到的对象按它自己的尺寸 */
  const frameFor = async (name: string) => {
    const size = sizeFor(name, await sizesRead.current)
    return framePt(size.width, size.height)
  }
  // 运行脚本时对象名可以留空（自动找）；连接已有 R 会话时仍要写明
  const ready =
    (mode === 'run' || !!object.trim()) && dimensions.every((value) => Number.isFinite(value) && value > 0)

  const launch = async (name: string) => {
    const frame = await frameFor(name)
    if (!owner.still()) return
    await useNativeSessionStore.getState().startGgplot({
      script,
      object: name,
      frame_pt: frame,
      ...(typedWidth === null && typedHeight === null ? { frame_auto: true } : {}),
      ...(rscript.trim() ? { rscript: rscript.trim() } : {}),
      ...(library.trim() ? { library: library.trim() } : {}),
    })
    if (!owner.still()) return
    onStarted?.()
    onClose()
  }

  const run = async () => {
    if (!ready || busy || !owner.still()) return
    setBusy(true)
    setError('')
    setFailure(null)
    setMissing([])
    try {
      if (mode === 'connect') {
        const frame = await frameFor(object.trim())
        if (!owner.still()) return
        const offer = await inviteNativeGgplot({ script, object: object.trim(), frame_pt: frame })
        if (owner.still()) setInvitation(offer)
        return
      }
      if (object.trim()) return await launch(object.trim())
      const found = await findNativeGgplotObjects({
        script,
        ...(rscript.trim() ? { rscript: rscript.trim() } : {}),
        ...(library.trim() ? { library: library.trim() } : {}),
      })
      if (!owner.still()) return
      if (found.objects.length === 1) {
        const only = found.objects[0]!.name
        setObject(only)
        return await launch(only)
      }
      if (found.objects.length > 1) {
        setCandidates(found.objects)
        setPicked(found.objects[0]!.name)
        setView('pick')
        return
      }
      if (found.printed) return await launch(NATIVE_GGPLOT_LAST_PLOT)
      setView('none')
    } catch (e) {
      if (owner.still()) {
        const lacking = missingFrom(e)
        setMissing(lacking)
        setInstallFailed(false)
        // 缺包不是报错：只留下面那行 ink-2 的「这个 R 还缺这些包」，有「安装这些包」按钮接着办
        // 别的后端失败带稳定 code 的按当前语言说（如 Rscript 不能执行）；没 code 才退回原文
        setError(lacking.length ? '' : e instanceof Error ? backendErrorText(e) : sc(mode === 'run' ? 'nativeGgplot.failed' : 'nativeGgplot.inviteFailed'))
        setFailure(mode === 'run' ? rFailureFrom(e) : null)
      }
    } finally {
      if (owner.still()) setBusy(false)
    }
  }
  const applyChoice = async () => {
    if (!picked || busy || !owner.still()) return
    setBusy(true)
    setError('')
    setFailure(null)
    try {
      setObject(picked)
      await launch(picked)
    } catch (e) {
      if (owner.still()) {
        setError(e instanceof Error ? backendErrorText(e) : sc('nativeGgplot.failed'))
        setFailure(rFailureFrom(e))
      }
    } finally {
      if (owner.still()) setBusy(false)
    }
  }
  const install = async () => {
    if (!missing.length || busy || !owner.still()) return
    setBusy(true)
    setInstalling(true)
    setInstallFailed(false)
    setError('')
    try {
      await installNativeGgplotPackages({
        packages: missing,
        ...(rscript.trim() ? { rscript: rscript.trim() } : {}),
        ...(library.trim() ? { library: library.trim() } : {}),
      })
      if (!owner.still()) return
      // 别处（别的脚本的缺包卡）在同一套 R 环境里缺的正是这些包的，一并收掉
      useNativeSessionStore.getState().settleInstalledPackages(missing, { rscript, library })
      setMissing([])
    } catch (e) {
      if (owner.still()) {
        setInstallFailed(true)
        setError(e instanceof Error ? backendErrorText(e) : sc('nativeGgplot.failed'))
        setFailure(rFailureFrom(e))
      }
      return
    } finally {
      if (owner.still()) {
        setBusy(false)
        setInstalling(false)
      }
    }
    // 装好了就接着跑原来那一下（与会话卡片「装好后自动重跑」一致）
    await run()
  }
  // 「让 AI 修复」：开一次 R 修复会话（与会话卡的同一个端点），修复过程就在这个对话框里显示
  const startFix = () => {
    if (!failure || !owner.still()) return
    const ref: AiFixRef = {
      // 与后端 `/api/ai/fix/r` 记的引用同一串（执行记录按它查）
      session_id: `r:${script}`,
      script,
      attemptId: null,
      r: {
        ...(rscript.trim() ? { rscript: rscript.trim() } : {}),
        ...(library.trim() ? { library: library.trim() } : {}),
        error: failure,
      },
    }
    setFixRequesting(ref)
    void useAiFixStore.getState().request(fixKey, ref).finally(() => {
      if (owner.still()) setFixRequesting(null)
    })
    setView('fix')
  }
  // 修复结束：AI 记住的 Rscript / 包库写回表单（看得见、改得了）；修好了回到表单并按新值接着运行
  useEffect(() => {
    if (!fixResult) return
    useAiFixStore.getState().takeRDialogResult(fixKey)
    if (!owner.still()) return
    if (fixResult.runtime) {
      setRscript(fixResult.runtime.rscript ?? '')
      setLibrary(fixResult.runtime.library ?? '')
    }
    if (fixResult.fixed) {
      setView('form')
      setError('')
      setFailure(null)
      setPendingRun(true)
    }
  }, [fixResult, fixKey, owner])
  // 修复记录没了（修好 / 停止后清掉）而对话框还停在修复这一屏：回到表单
  useEffect(() => {
    if (view === 'fix' && !fix && !fixRequesting) setView('form')
  }, [view, fix, fixRequesting])
  useEffect(() => {
    if (!pendingRun) return
    setPendingRun(false)
    void run()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在 pendingRun 置位后跑一次，用的是这一轮提交后的表单值
  }, [pendingRun])
  // 对话框关掉时还在修：停下（结果没处显示了）；在途的请求也一并作废（`clear` 让它回来时不再落条目、起了的会话取消掉）
  useEffect(() => () => {
    const cur = useAiFixStore.getState().entries[fixKey]
    if (cur && (cur.phase === 'running' || cur.phase === 'waiting' || cur.phase === 'starting')) void useAiFixStore.getState().cancel(fixKey)
    useAiFixStore.getState().clear(fixKey)
  }, [fixKey])
  // 条目落下前（探测本机 AI 那一下）按「正在开始」显示，不留空屏
  const shownFix: AiFixEntry | undefined = fix ?? (fixRequesting ? { phase: 'starting', ref: fixRequesting } : undefined)
  // 「正在开始」（后端还没回 fixId）按「正在修复」那一屏画：标题、步骤清单与「停止」都在，不留空屏
  const fixUi = view === 'fix' && shownFix
    ? aiFixFlow(fixKey, shownFix.phase === 'starting' ? { ...shownFix, phase: 'running' } : shownFix)
    : null
  const backToForm = () => {
    setView('form')
    setError('')
    // 回到填表后把焦点交给对象名框（等这一屏渲染出来）
    setTimeout(() => objectInput.current?.focus(), 0)
  }
  const label = (key: string, values?: Record<string, unknown>) => sc(`nativeGgplot.${key}`, values)
  const packageNames = missing.join('、')

  const description =
    view === 'fix'
      ? undefined
      : view === 'pick'
      ? label('pickDescription', { count: candidates.length })
      : view === 'none'
        ? undefined
        : mode === 'run'
          ? label('description', { script })
          : label('consoleDescription')
  const footer =
    view === 'fix'
      ? undefined
      : view === 'pick'
      ? {
          secondary: <Button variant="secondary" size="lg" disabled={busy} onClick={backToForm}>{label('back')}</Button>,
          primary: <Button variant="primary" size="lg" disabled={!picked || busy} onClick={() => void applyChoice()}>{label('useThis')}</Button>,
        }
      : view === 'none'
        ? {
            secondary: <Button variant="secondary" size="lg" onClick={onClose}>{translate('actions.cancel')}</Button>,
            primary: <Button variant="primary" size="lg" onClick={backToForm}>{label('backToForm')}</Button>,
          }
        : {
            secondary: invitation ? undefined : <Button variant="secondary" size="lg" disabled={busy} onClick={onClose}>{translate('actions.cancel')}</Button>,
            primary: invitation
              ? <Button variant="primary" size="lg" onClick={onClose}>{label('done')}</Button>
              : missing.length
                ? <Button variant="primary" size="lg" data-native-ggplot-install disabled={busy} onClick={() => void install()}>{translate(installFailed ? 'nativeSession.setup.retry' : 'nativeSession.setup.install', { ns: 'workspace' })}</Button>
                : <Button variant="primary" size="lg" disabled={!ready || busy} onClick={() => void run()}>{label(mode === 'run' ? 'run' : 'generateCommand')}</Button>,
          }

  return (
    <Dialog
      open={owner.still()}
      onOpenChange={(next) => { if (!next) onClose() }}
      title={label('title')}
      description={description}
      anchor="native-ggplot"
      size="sm"
      busy={busy}
      footer={footer}
    >
      {view === 'fix' ? (
        shownFix && fixUi ? (
          <div className="py-1" data-native-ggplot-fix>
            <RFixBody fix={shownFix} ui={fixUi} />
          </div>
        ) : null
      ) : view === 'pick' ? (
        <div className="flex flex-col gap-3 py-1">
          <div role="radiogroup" aria-label={label('pickAria')} className="flex flex-col gap-0.5 rounded-lg bg-surface-hover p-1">
            {candidates.map((one) => (
              <label
                key={one.name}
                data-native-ggplot-candidate={one.name}
                className={cn(
                  'flex items-center gap-2 rounded-md px-2.5 py-2 text-sm text-ink',
                  picked === one.name && 'bg-surface ring-1 ring-border-strong',
                )}
              >
                <input
                  type="radio"
                  name="native-ggplot-object"
                  className="accent-ink"
                  checked={picked === one.name}
                  onChange={() => setPicked(one.name)}
                />
                <span className="min-w-0 flex-1 truncate">{one.name}</span>
                <span className="shrink-0 type-meta text-ink-3">{label('line', { line: one.line })}</span>
              </label>
            ))}
          </div>
          {error && (
            <p role="alert" className="text-xs text-danger">
              {error}
              {failure && <FixAction onClick={startFix} />}
            </p>
          )}
        </div>
      ) : view === 'none' ? (
        <p className="py-1 text-sm text-ink-2" data-native-ggplot-none>
          {label('noneBefore')}<code className="font-mono">p &lt;- ggplot(...)</code>{label('noneAfter')}
        </p>
      ) : invitation ? (
        <div className="flex flex-col gap-2 py-1">
          <p className="text-sm text-ink-2">
            {sc('nativeGgplot.consoleInstructions', { seconds: invitation.expires_in })}
          </p>
          <div className="flex items-start gap-2">
            <TextArea aria-label={label('command')} value={invitation.command} readOnly rows={3} maxRows={5} />
            <CopyAction text={invitation.command} label={label('copyCommand')} copiedLabel={label('copiedCommand')} />
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-3 py-1">
          <Segmented
            ariaLabel={label('mode')}
            value={mode}
            onChange={(next) => { setMode(next); setError('') }}
            items={[
              { value: 'run', label: label('startMode'), disabled: busy },
              { value: 'connect', label: label('consoleMode'), disabled: busy },
            ]}
          />
          <label className="flex flex-col gap-1 type-meta">
            {label('object')}
            <TextInput
              ref={objectInput}
              aria-label={label('object')}
              placeholder={mode === 'run' ? label('objectPlaceholder') : undefined}
              value={object}
              onChange={(e) => setObject(e.target.value)}
            />
          </label>
          <div className="grid grid-cols-2 gap-2">
            <label className="flex flex-col gap-1 type-meta">
              {label('width')}
              <TextInput aria-label={label('width')} inputMode="decimal" value={width} onChange={(e) => setWidth(e.target.value)} />
            </label>
            <label className="flex flex-col gap-1 type-meta">
              {label('height')}
              <TextInput aria-label={label('height')} inputMode="decimal" value={height} onChange={(e) => setHeight(e.target.value)} />
            </label>
          </div>
          {mode === 'run' && (
            <>
              <div className="flex items-end gap-2">
                <label className="flex min-w-0 flex-1 flex-col gap-1 type-meta">
                  {label('runtime')}
                  <TextInput aria-label={label('runtime')} value={rscript} onChange={(e) => setRscript(e.target.value)} />
                </label>
                <Button variant="secondary" onClick={async () => {
                  const file = await pickAnyFile(label('runtime'))
                  if (file && owner.still()) setRscript(file)
                }}>{label('browse')}</Button>
              </div>
              <div className="flex items-end gap-2">
                <label className="flex min-w-0 flex-1 flex-col gap-1 type-meta">
                  {label('library')}
                  <TextInput aria-label={label('library')} value={library} onChange={(e) => setLibrary(e.target.value)} />
                </label>
                <Button variant="secondary" onClick={async () => {
                  const directory = await pickDirectory(label('library'))
                  if (directory && owner.still()) setLibrary(directory)
                }}>{label('browse')}</Button>
              </div>
            </>
          )}
          {missing.length > 0 && (
            <div className="flex flex-col gap-1.5" data-native-ggplot-missing>
              <p className="text-xs text-ink-2">
                {translate('backend.r_packages_missing', { ns: 'errors', packages: packageNames })}
              </p>
              {installing && (
                <div className="flex items-center gap-2" data-native-ggplot-installing>
                  <p className="min-w-0 truncate text-xs text-ink-3">
                    {translate('nativeSession.setup.installing', { ns: 'workspace', packages: packageNames })}
                  </p>
                  <ProgressBar pct={null} label={translate('nativeSession.setup.installing', { ns: 'workspace', packages: packageNames })} className="w-16 shrink-0" />
                </div>
              )}
            </div>
          )}
          {error && !installing && (
            <p role="alert" className="text-xs text-danger">
              {error}
              {installFailed && missing.length > 0 && (
                <>
                  <span aria-hidden className="mx-1 text-ink-faint">·</span>
                  <button
                    type="button"
                    data-native-ggplot-copy
                    title={rInstallCommand(missing)}
                    className="whitespace-nowrap text-ink-3 underline-offset-2 hover:text-ink hover:underline focus-visible:text-ink"
                    onClick={() => void navigator.clipboard?.writeText(rInstallCommand(missing)).catch(() => {})}
                  >
                    {translate('nativeSession.setup.copy', { ns: 'workspace' })}
                  </button>
                </>
              )}
              {failure && <FixAction onClick={startFix} />}
            </p>
          )}
        </div>
      )}
    </Dialog>
  )
}

/** 报错那一行末尾的「让 AI 修复」：与「复制命令」同一副行内样式，不撑大对话框；文字沿用会话卡上的按钮 */
function FixAction({ onClick }: { onClick: () => void }) {
  return (
    <>
      <span aria-hidden className="mr-1 text-ink-faint">·</span>
      <button
        type="button"
        data-native-ggplot-ai-fix
        className="whitespace-nowrap font-medium text-ink underline decoration-ink/40 underline-offset-[3px] hover:decoration-ink/90 focus-visible:decoration-ink/90"
        onClick={onClick}
      >
        {translate('nativeSession.aiFix', { ns: 'workspace' })}
      </button>
    </>
  )
}

/** 这次失败若是 R 环境类的（`R_ENV_FAILURES`），带上码、原话与参数交给 R 修复会话；脚本自己的问题 → null */
function rFailureFrom(e: unknown): RFailure | null {
  if (!(e instanceof ApiError) || typeof e.body.code !== 'string' || !R_ENV_FAILURES.has(e.body.code)) return null
  const raw = e.body.params
  const params = raw && typeof raw === 'object'
    ? Object.fromEntries(Object.entries(raw as Record<string, unknown>).filter((kv): kv is [string, string] => typeof kv[1] === 'string'))
    : undefined
  return { code: e.body.code, message: e.message, ...(params ? { params } : {}) }
}

/** 后端说缺哪些 R 包（`r_packages_missing`，params.packages 是逗号分隔的包名）；别的失败 → 空 */
function missingFrom(e: unknown): string[] {
  if (!(e instanceof ApiError) || e.body.code !== 'r_packages_missing') return []
  const params = e.body.params as { packages?: unknown } | undefined
  return typeof params?.packages === 'string'
    ? params.packages.split(',').map((one) => one.trim()).filter(Boolean)
    : []
}

/**
 * 卡片上的「安装这些包」「重新运行」拿不到启动参数时（刷新 / 换项目回来后）请重开的对话框。
 * 挂在会话卡旁边、不挂在脚本列表的那一行上：那一行在别的左栏页、脚本区收起或被搜索滤掉时根本没挂载，
 * 请求就没人接、按钮点了没反应（Codex 定向复核 P2）。对话框是弹窗，挂在哪里都一样显示。
 */
export function NativeGgplotDialogHost() {
  const request = useNativeSessionStore((s) => s.ggplotDialogRequest)
  const [script, setScript] = useState<string | null>(null)
  useEffect(() => {
    if (!request) return
    setScript(request)
    useNativeSessionStore.getState().requestGgplotDialog(null)
  }, [request])
  return script ? <NativeGgplotDialog script={script} onClose={() => setScript(null)} /> : null
}
