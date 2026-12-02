import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import {
  ApiError,
  NATIVE_GGPLOT_LAST_PLOT,
  backendErrorText,
  fetchGgplotRuntime,
  findNativeGgplotObjects,
  installNativeGgplotPackages,
  inviteNativeGgplot,
} from '@/lib/api'
import { pickAnyFile, pickDirectory } from '@/lib/desktop'
import { t as translate } from '@/i18n'
import { rInstallCommand, useNativeSessionStore } from '@/store/nativeSessionStore'
import { cn } from '@/lib/utils'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { TextArea, TextInput } from '../ui/Input'
import { ProgressBar } from '../ui/ProgressBar'
import { Segmented } from '../ui/Segmented'
import { CopyAction } from '../ai/CopyAction'

const sc = (key: string, values?: Record<string, unknown>) =>
  translate(`scripts.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 对话框的三屏：填表 / 脚本里有多张图时选一张 / 一张都没找到 */
type View = 'form' | 'pick' | 'none'

/**
 * 「用 R 运行」对话框（ADR 0224）。图形对象名可以留空：先让后端**只解析、不执行**地找脚本里的 ggplot 对象——
 * 只有一个就直接用；多个让用户选（名字 + 行号）；一个变量都没有但脚本 print / ggsave 过图就取 `last_plot()`；都没有给「一张都没找到」。
 */
export function NativeGgplotDialog({ script, onClose }: { script: string; onClose: () => void }) {
  useTranslation('workspace')
  const [object, setObject] = useState('')
  const [rscript, setRscript] = useState('')
  const [library, setLibrary] = useState('')
  const [width, setWidth] = useState('152.4')
  const [height, setHeight] = useState('101.6')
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
  const [owner] = useState(() => captureProjectEpoch())
  const objectInput = useRef<HTMLInputElement>(null)
  // 修复 AI 为这个脚本记住过 Rscript / 包库（用户在卡上确认过）：预填出来，看得见、改得了；用户已经填了的不覆盖
  useEffect(() => {
    let live = true
    fetchGgplotRuntime(script)
      .then((saved) => {
        if (!live || !owner.still()) return
        if (saved.rscript) setRscript((cur) => cur || saved.rscript || '')
        if (saved.library) setLibrary((cur) => cur || saved.library || '')
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [script, owner])
  const dimensions = [Number(width) * 72 / 25.4, Number(height) * 72 / 25.4] as [number, number]
  // 运行脚本时对象名可以留空（自动找）；连接已有 R 会话时仍要写明
  const ready =
    (mode === 'run' || !!object.trim()) && dimensions.every((value) => Number.isFinite(value) && value > 0)

  const launch = async (name: string) => {
    await useNativeSessionStore.getState().startGgplot({
      script,
      object: name,
      frame_pt: dimensions,
      ...(rscript.trim() ? { rscript: rscript.trim() } : {}),
      ...(library.trim() ? { library: library.trim() } : {}),
    })
    if (owner.still()) onClose()
  }

  const run = async () => {
    if (!ready || busy || !owner.still()) return
    setBusy(true)
    setError('')
    setMissing([])
    try {
      if (mode === 'connect') {
        const offer = await inviteNativeGgplot({ script, object: object.trim(), frame_pt: dimensions })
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
      }
    } finally {
      if (owner.still()) setBusy(false)
    }
  }
  const applyChoice = async () => {
    if (!picked || busy || !owner.still()) return
    setBusy(true)
    setError('')
    try {
      setObject(picked)
      await launch(picked)
    } catch (e) {
      if (owner.still()) setError(e instanceof Error ? backendErrorText(e) : sc('nativeGgplot.failed'))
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
  const backToForm = () => {
    setView('form')
    setError('')
    // 回到填表后把焦点交给对象名框（等这一屏渲染出来）
    setTimeout(() => objectInput.current?.focus(), 0)
  }
  const label = (key: string, values?: Record<string, unknown>) => sc(`nativeGgplot.${key}`, values)
  const packageNames = missing.join('、')

  const description =
    view === 'pick'
      ? label('pickDescription', { count: candidates.length })
      : view === 'none'
        ? undefined
        : mode === 'run'
          ? label('description', { script })
          : label('consoleDescription')
  const footer =
    view === 'pick'
      ? {
          secondary: <Button variant="secondary" disabled={busy} onClick={backToForm}>{label('back')}</Button>,
          primary: <Button variant="primary" disabled={!picked || busy} onClick={() => void applyChoice()}>{label('useThis')}</Button>,
        }
      : view === 'none'
        ? {
            secondary: <Button variant="secondary" onClick={onClose}>{translate('actions.cancel')}</Button>,
            primary: <Button variant="primary" onClick={backToForm}>{label('backToForm')}</Button>,
          }
        : {
            secondary: invitation ? undefined : <Button variant="secondary" disabled={busy} onClick={onClose}>{translate('actions.cancel')}</Button>,
            primary: invitation
              ? <Button variant="primary" onClick={onClose}>{label('done')}</Button>
              : missing.length
                ? <Button variant="primary" data-native-ggplot-install disabled={busy} onClick={() => void install()}>{translate(installFailed ? 'nativeSession.setup.retry' : 'nativeSession.setup.install', { ns: 'workspace' })}</Button>
                : <Button variant="primary" disabled={!ready || busy} onClick={() => void run()}>{label(mode === 'run' ? 'run' : 'generateCommand')}</Button>,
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
      {view === 'pick' ? (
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
          {error && <p role="alert" className="text-xs text-danger">{error}</p>}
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
            </p>
          )}
        </div>
      )}
    </Dialog>
  )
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
