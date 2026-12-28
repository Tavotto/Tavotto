import { refuseArtifactOperation } from '@/lib/artifactValidation'
import { sourceOverridesOf, userEditCount } from '@/lib/overrideCounts'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, FileUp, RotateCcwClock, ShieldAlert, TriangleAlert } from '@/components/ui/icons'
import { Details, Summary } from '../ui/Details'
import { MiddleEllipsis, PathSentence } from '../ui/MiddleEllipsis'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { ApiError, backendErrorMsg, updateSourceFiles, type WriteBackDiff } from '@/lib/api'
import { formatMessage, msg, t as translate } from '@/i18n'
import { listJoin } from '@/i18n/format'
import {
  annotationsBlocked,
  collectPanelAnnotations,
  type PanelAnnotations,
} from '@/lib/writeBackAnnotations'
import { noticeWriteBackMultipage } from '@/lib/writeBackMultipageNotice'
import { isJustBakedBaseline, rebuildPanel } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { deferWhileWindowHeld } from '@/store/documentRestore'
import { useDocumentStore } from '@/store/documentStore'
import { tooNewAction } from '@/store/failureExit'
import { useProjectStore } from '@/store/projectStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'
import { Button } from '../ui/Button'
import { SendReportButton } from '../SendReportButton'
import { Dialog } from '../ui/Dialog'
import { CopyButton } from '../settings/CopyButton'
import { Tab, TabList, TabPanel } from '../ui/Tabs'
import { Checkbox } from '../ui/Checkbox'
import { MenuItem } from '../ui/Menu'
import { captureMoment, markMoment, momentWithDoc } from '@/lib/timelineCheckpoint'
import { fileIdsWithRecords, useWriteBackRecords, WriteBackRecordsPage } from './WriteBackRecords'

/** 后端写回只覆盖这两个后缀（`WRITE_BACK_EXT`）；只列实际存在的 */
const WRITE_BACK_EXTS = ['.pdf', '.png'] as const
export function writeBackTargetNames(fileId: string, byId: Record<string, unknown>): string[] {
  const base = fileId.replace(/\.[^./\\]+$/, '')
  const name = (id: string) => id.split('/').pop() ?? id
  // 被同名 PDF 让位隐藏的 PNG 不在素材清单里，但写回照样覆盖它：后端在本图条目上报 `write_back_twins`（Codex #2665）
  const own = byId[fileId] as { write_back_twins?: string[] } | undefined
  const twins = new Set(own?.write_back_twins ?? [])
  return WRITE_BACK_EXTS.map((ext) => base + ext)
    .filter((id) => id === fileId || id in byId || twins.has(name(id)))
    .map(name)
}

const stemOf = (fileId: string) => fileId.split('/').pop()?.replace(/\.[^.]+$/, '') ?? fileId

/** 写回记录那一页的文案在 inspector:versionHistory.* 下 */
const vh = (key: string, values?: Record<string, unknown>) =>
  translate(`versionHistory.${key}`, { ns: 'inspector', ...(values ?? {}) })

/** 本组文案在 inspector:writeBack.* 下 */
const wb = (key: string, values?: Record<string, unknown>) =>
  translate(`writeBack.${key}`, { ns: 'inspector', ...(values ?? {}) })

/**
 * 把图内修改按全质量写回 figures 目录里的原始 PDF/PNG。
 * 这是本工具里唯一会改动磁盘原始文件的动作，所以名字直说「写回原始文件」，
 * 并在确认框里把「覆盖什么 / 备份在哪 / 怎么恢复」三件事讲全。
 *
 * 三个入口共用同一个窗口：
 * - 属性页里的 UpdateSourceButton（单面板，随选中面板出现）
 * - 「⋯」菜单「文件」组 useWriteBackMenuEntry（可一次写回多个面板）
 * - 同步修改到别的图之后「同步并写回」（`detached`：目标图不在画布上，没有面板可言）
 *
 * 窗口有两页：「写回」与「写回记录」（原属性栏的「历史」，2026-10-01 设计稿 C11）。
 * 没有记录时不出现页签，窗口就是原来那一页。
 * 注意：ADR 0094 的「写回脚本」是另一件事（改用户脚本源码），本文件的「写回」只动图的原始文件。
 */

interface WriteBackResult {
  updated: string[]
  backup_dir: string
  /** 与热态逐元素比对过的元素总数；null = 本次没有可对照的热态基准 */
  verified: number | null
  /** 落盘后页面尺寸与重放 manifest 对不上的文件（文件已替换，备份仍在） */
  sizeMismatch: boolean
}

/** 写回失败：把后端的结构化错误体一路带到界面，好按 code 给专属文案 */
class WriteBackFailure extends Error {
  api: ApiError | null
  constructor(message: string, api: ApiError | null) {
    super(message)
    this.api = api
  }
}

/** 多面板顺序写回；单条失败即停，把已完成的部分与失败原因都讲清楚 */
async function runWriteBack(
  panels: PanelObject[],
  mtimeOf: (fileId: string) => number | undefined,
  annotations?: Map<string, PanelAnnotations>,
): Promise<WriteBackResult> {
  const updated: string[] = []
  let backupDir = ''
  let verified: number | null = 0
  let sizeMismatch = false
  for (const p of panels) {
    try {
      refuseArtifactOperation(p)
      const res = await updateSourceFiles(
        p.fileId,
        p.overrides,
        annotations?.get(p.id)?.objects,
        mtimeOf(p.fileId),
      )
      updated.push(...res.updated)
      backupDir = res.backup_dir
      // 一个面板没比上，整批就不能宣称「已通过干净重放校验」
      verified =
        verified === null || res.verification.replay !== 'ok'
          ? null
          : verified + res.verification.elements
      if (res.post_check === 'size_mismatch') sizeMismatch = true
    } catch (e) {
      // 后端的 `error` 字段是**中文原句**（app.py 的 _write_back_error）。直接拿
      // e.message 拼进文案，英文界面上就会漏出中文——`file_locked` 正是这样：
      // errors.json 两侧都登记了 `backend.file_locked`，而这里从来没去查它
      // （issue #30 的完成定义第一条就是「不泄漏中文」）。
      // 走 backendErrorMsg：有稳定 code 时取当前语言的那句，没有才用后端原文，
      // 与 NativeConfirmDialog / ScriptLibrary / RegistryDialog 同一条出口。
      const detail = formatMessage(backendErrorMsg(e))
      // 目标是脚本用 PdfPages 写的 PDF：写回一律拒绝，通知轨挂一条带「导出」的胶囊（#1370）
      if (e instanceof ApiError && e.body?.code === 'write_back_multipage_pdf') {
        const params = (e.body.params ?? {}) as { file?: string }
        noticeWriteBackMultipage(params.file ?? stemOf(p.fileId), { ui: useUiStore.getState() })
      }
      throw new WriteBackFailure(
        updated.length
          ? wb('failedPartial', {
              stem: stemOf(p.fileId),
              error: detail,
              done: listJoin(updated),
            })
          : wb('failed', { stem: stemOf(p.fileId), error: detail }),
        e instanceof ApiError ? e : null,
      )
    }
  }
  return { updated, backup_dir: backupDir, verified, sizeMismatch }
}

/**
 * 被阻断的写回：按 code 给可执行的下一步。这三条都不是「重试一次就好」的错误，
 * 文案必须说清楚「为什么被拦」和「该做什么」，否则用户只会反复点确认。
 */
function BlockedNotice({
  error,
  panels,
  onRerendered,
}: {
  error: WriteBackFailure
  panels: PanelObject[]
  /** 重新渲染做完之后（清掉这条阻断，用户可以直接再点写回） */
  onRerendered: () => void
}) {
  useTranslation(['inspector', 'common'])
  const [rendering, setRendering] = useState(false)
  // 重新渲染没有办法做（目标不是可重画的面板）：不再摆一个点了没用的按钮
  const [rerenderUnavailable, setRerenderUnavailable] = useState(false)
  const body = (error.api?.body ?? {}) as {
    code?: string
    file?: string
    script?: string
    diffs?: WriteBackDiff[]
  }
  // 后端只给稳定 code + 参数，人话在前端按当前语言拼（见 docs/i18n.md）
  const detail =
    body.code === 'source_changed'
      ? wb('sourceChanged', { file: body.file ?? '' })
      : body.code === 'script_changed'
        ? wb('scriptChanged', { script: body.script ?? '' })
        : null

  /** 脚本改过了：把这一批里用得上它的图重新渲染一遍（与右键「重新构建」同一个动作） */
  const rerender = async () => {
    const withScript = panels.filter((p) => p.script)
    const named = body.script ? withScript.filter((p) => p.script!.endsWith(body.script!)) : []
    setRendering(true)
    let ok = true
    let unavailable = false
    try {
      for (const p of named.length ? named : withScript) {
        // 只有真的重画成功才算数；'skipped' = 没渲染任何东西，不是成功
        const outcome = await rebuildPanel(p.id, p)
        if (outcome === 'skipped') unavailable = true
        if (outcome !== 'rebuilt' && outcome !== 'rerendered') ok = false
      }
    } finally {
      setRendering(false)
    }
    if (unavailable) setRerenderUnavailable(true)
    // 渲染失败 / 没渲染时阻断留着：用户没有一张新图可写
    if (ok) onRerendered()
  }

  // 项目里有更新版本的 Tavotto 做的修改、这一版认不出（后端 409 `write_back_future_props`，原文件没动）：
  // 不用红字报错让人卡住——一行灰字说清楚 + 一个能点的出口，与「这份排版来自更新的版本」同一个动作
  // （桌面版「检查更新」；浏览器版没有更新通道，给「发给我们看看」，入口关着就只留这行字）
  if (body.code === 'write_back_future_props') {
    const exit = tooNewAction()
    return (
      <div className="flex flex-col items-start gap-2" data-write-back-future>
        <p className="text-sm leading-relaxed text-ink-2">
          {formatMessage(msg('engine.writeBackFutureNotice', undefined, 'errors'))}
        </p>
        {exit && (
          <Button size="sm" variant="primary" data-write-back-future-exit onClick={() => exit.run()}>
            {formatMessage(exit.label)}
          </Button>
        )}
      </div>
    )
  }
  if (body.code === 'replay_divergence') {
    const diffs = body.diffs ?? []
    return (
      <div className="flex flex-col gap-2 rounded-md bg-surface-hover p-3">
        <p className="flex items-start gap-2 text-sm leading-relaxed text-ink">
          <IconSlot><ShieldAlert size={ICON_SIZE.sm} className="shrink-0 text-danger" /></IconSlot>
          <span>
            <b className="font-medium">{wb('divergenceTitle')}</b>
            {wb('divergenceBody')}
          </span>
        </p>
        {/* 内部字段只在折叠的「详情」里，也随反馈包走；一句话 + 一个主按钮 */}
        <SendReportButton variant="primary" />
        {diffs.length > 0 && (
          <Details className="text-xs text-ink-3" data-write-back-diffs>
            <Summary className="cursor-default">{translate('notice.details', { ns: 'common' })}</Summary>
            <ul className="mt-1 flex flex-col gap-0.5">
              {diffs.slice(0, 5).map((d, i) => (
                <li key={`${d.gid}-${d.field}-${i}`} className="font-mono text-xs text-ink-2">
                  {d.gid || 'figure'}.{d.field}
                </li>
              ))}
              {diffs.length > 5 && (
                <li className="text-xs text-ink-3">{wb('moreDiffs', { count: diffs.length - 5 })}</li>
              )}
            </ul>
          </Details>
        )}
      </div>
    )
  }
  if (detail) {
    return (
      <div className="flex flex-col gap-2 rounded-md bg-surface-hover p-3">
        <p className="text-sm leading-relaxed text-ink-2">{detail}</p>
        {body.code === 'script_changed' && rerenderUnavailable && <SendReportButton variant="primary" />}
        {body.code === 'script_changed' && !rerenderUnavailable && panels.some((p) => p.script) && (
          <div>
            <Button size="sm" variant="primary" data-write-back-rerender disabled={rendering} onClick={() => void rerender()}>
              {wb('rerender')}
            </Button>
          </div>
        )}
      </div>
    )
  }
  return <p className="text-sm text-danger">{wb('updateFailed', { error: error.message })}</p>
}

/**
 * 备份位置与恢复办法（审计 T34）。
 *
 * 这两件事**必须出现在用户作出覆盖决定的地方**——原来只有设置页「备份目录」
 * 旁边的问号讲得全，而按下「写回」的人不在设置页。折叠的是**说明**不是事实：
 * 收起时就写着备份到哪个目录（末级名），展开才是全路径、复制入口和恢复步骤。
 */
function BackupDetails({ dir, summary }: { dir: string; summary: (slot: string) => string }) {
  useTranslation('inspector')
  return (
    <Details className="rounded-md bg-surface-hover px-3 py-2">
      <Summary className="cursor-default text-xs leading-relaxed text-ink-2">
        <PathSentence sentence={summary} path={dir} className="inline-flex w-full" />
      </Summary>
      <div className="mt-1.5 flex flex-col gap-1 pl-4">
        <div className="flex items-start gap-1">
          <span className="min-w-0 flex-1 break-all font-mono text-xs leading-relaxed text-ink-2">
            {dir}
          </span>
          <CopyButton text={dir} label={wb('copyBackupDir')} />
        </div>
        <p className="text-xs leading-relaxed text-ink-3">{wb('restoreBody')}</p>
      </div>
    </Details>
  )
}

export function WriteBackDialog({
  panels,
  open,
  onOpenChange,
  initialPage = 'write',
  detached = false,
  onWritten,
}: {
  panels: PanelObject[]
  open: boolean
  onOpenChange: (v: boolean) => void
  /** 打开时落在哪一页；没有写回记录时只有「写回」页，这个值不起作用 */
  initialPage?: 'write' | 'records'
  /**
   * `panels` 是临时拼出来的（同步修改的目标图不在画布上）：没有画布上的面板，
   * 所以不收画布标注、不提供写回记录页（恢复要改的是画布上那个面板的修改）。
   */
  detached?: boolean
  /** 写回成功之后（素材列表已重拉）；同步流程用它把目标图标成过期 */
  onWritten?: (result: { updated: string[] }) => void
}) {
  useTranslation('inspector')
  const [page, setPage] = useState<'write' | 'records'>(initialPage)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<WriteBackResult | null>(null)
  const [error, setError] = useState<WriteBackFailure | null>(null)
  const [withAnnotations, setWithAnnotations] = useState(false)
  const backupDir = useProjectStore((s) => s.project?.backup_dir) ?? 'tavottofile/original_backups'
  const objects = useDocumentStore((s) => (open && !detached ? s.doc.objects : null))
  const stems = panels.map((p) => stemOf(p.fileId))
  const readOnly = useProjectStore((s) => s.project?.settings?.allow_write_back === false)
  const fileIds = [...new Set(panels.map((p) => p.fileId))]
  // 确认框打开时锁定原图的 mtime 基线：框开着期间素材 store 会刷新（/api/panels），
  // 提交若取刷新后的值，后端的 source_changed 校验就形同虚设（QA-WIN-50）。
  // 每个 fileId 只在框开着时第一次见到它的那一刻取一次；框关掉即清空。
  const baselineRef = useRef(new Map<string, number>())
  const fileKey = fileIds.join('\n')
  useEffect(() => {
    if (!open) {
      baselineRef.current.clear()
      return
    }
    const byId = useAssetStore.getState().byId
    for (const f of fileKey.split('\n')) {
      const m = byId[f]?.mtime
      if (m && !baselineRef.current.has(f)) baselineRef.current.set(f, m)
    }
  }, [open, fileKey])
  const baselineOf = (fileId: string) => baselineRef.current.get(fileId)
  const recordsByFile = useWriteBackRecords(fileIds, open && !detached)
  const hasRecords = fileIdsWithRecords(fileIds, recordsByFile).length > 0
  const shownPage = hasRecords ? page : 'write'
  // 短摘要的两个数字（审计 T34）：改了多少项、写进几张图。
  // **数的是图不是磁盘文件**——后端只覆盖 `<stem>.pdf` / `<stem>.png` 里
  // 真实存在的那些（`_write_source_files` 的 targets），而前端拿不到「同名
  // PNG 在不在」；报一个可能不对的精确文件数，比报一个诚实的粗略数更坏。
  const editCount = panels.reduce((n, p) => n + userEditCount(p.overrides, sourceOverridesOf(p)), 0)
  // 会被覆盖的文件：与后端 `_write_source_files` 同一判据——`<stem>.pdf` / `<stem>.png` 里**真实存在**的那些
  // （同名文件在素材清单里就是存在；写回的这张图本身必然在）
  const assetsById = useAssetStore((st) => st.byId)
  const figuresDir = useAssetStore((st) => st.figuresDir)
  const targetFiles = [...new Set(panels.flatMap((p) => writeBackTargetNames(p.fileId, assetsById)))]

  // 与写回目标重叠的画布标注（按重叠面积归属，一条只进一张图）
  const annMap = useMemo(
    () =>
      objects
        ? collectPanelAnnotations(panels, objects)
        : new Map<string, PanelAnnotations>(),
    [panels, objects],
  )
  const annCount = [...annMap.values()].reduce((n, a) => n + a.objectIds.length, 0)
  // 「有标注压着面板却带不走」才值得说一句；面板上本来就没标注不用提
  const blockedReason = useMemo(() => {
    if (!objects || panels.length !== 1) return null
    const reason = annotationsBlocked(panels[0])
    if (!reason) return null
    const p = panels[0]
    const touching = objects.some(
      (o) =>
        (o.type === 'text' || o.type === 'arrow' || o.type === 'shape' || o.type === 'path') &&
        !o.hidden &&
        o.x < p.x + p.w && o.x + o.w > p.x && o.y < p.y + p.h && o.y + o.h > p.y,
    )
    return touching ? reason : null
  }, [panels, objects])

  const run = async () => {
    // 只读窗口里的内容可能是旧的：写回会把旧 override 写进原图。记住、先选，选完再做（ADR 0181）
    if (deferWhileWindowHeld(() => void run())) return
    // 写回完成时可能已经换了排版、或接着改了：「写回」点只打给这一份、拍的是发起时的内容
    const moment = captureMoment()
    setBusy(true)
    setError(null)
    try {
      const useAnn = withAnnotations && annCount > 0
      const res = await runWriteBack(
        panels,
        baselineOf,
        useAnn ? annMap : undefined,
      )
      setResult(res)
      let written = moment
      if (useAnn) {
        // 标注已经烙进原图：画布上的原件移除（可撤销），否则成图里会出现两份
        const ids = [...annMap.values()].flatMap((a) => a.objectIds)
        useDocumentStore
          .getState()
          .commit(msg('history.annotationsWrittenBack', { count: ids.length }, 'inspector'), (d) => {
            d.objects = d.objects.filter((o) => !ids.includes(o.id))
          })
        useSelectionStore.getState().clear()
        // 节点记**写回完成后**的文档：发起那一刻的那份去掉烙进原图的标注原件（不带途中的
        // 其它编辑）；上下文仍是发起那一刻的。记删之前的话，从它恢复标注会出现两份（Codex #679）
        const doc = moment.identity.doc
        // 这些标注对象被这次写回烙进了哪个面板——只登记归属，画不画留给合成器按面板**实际
        // 选中的图源**判定（Codex #679 P1 追加）：不能在这里靠「此刻有没有 SVG」猜，SVG 到
        // 合成器手里也可能才发现解析 / 解码失败，退到合成时才现取的 render（那张图已经烙好）。
        // 归属复用 annMap 按重叠面积算出来的那套，不另写一遍。
        const bakedInto = new Map<string, string>()
        for (const [panelId, ann] of annMap) for (const oid of ann.objectIds) bakedInto.set(oid, panelId)
        written = momentWithDoc(
          moment,
          { ...doc, objects: doc.objects.filter((o) => !ids.includes(o.id)) },
          bakedInto,
        )
      }
      // 排版时间线的关键时刻（ADR 0101）：写回成功，原图已经变了
      void markMoment('writeback', written)
      // 重拉面板列表拿到新 mtime；所有图片 URL 带 m 参数，缩略图与画布面板都会自动重取
      await useAssetStore.getState().load()
      // 本次写回自己改了这些原图：只把**它们**的基线推进到写回后的新 mtime，否则同一个框里
      // 接着去「写回记录」恢复会带着打开时的旧值，被后端按 source_changed 误拒。
      // 本次没写的文件不动——它们之后若被外部改过，恢复时仍要被拒。
      const after = useAssetStore.getState().byId
      for (const f of new Set(panels.map((p) => p.fileId))) {
        const m = after[f]?.mtime
        if (m) baselineRef.current.set(f, m)
      }
      onWritten?.({ updated: res.updated })
      useUiStore
        .getState()
        .setStatus(
          useAnn
            ? msg(
                'writeBack.statusWithAnnotations',
                { files: listJoin(res.updated), count: annCount },
                'inspector',
              )
            : msg(
                'writeBack.statusPlain',
                { files: listJoin(res.updated) },
                'inspector',
              ),
          'done',
          // 备份位置放第二行、路径中间省略（与「导出完成」同一种提示），不把整条绝对路径塞进正文
          res.backup_dir
            ? { subline: msg('writeBack.statusBackup', undefined, 'inspector'), sublinePath: res.backup_dir }
            : undefined,
        )
    } catch (e) {
      // 框开着期间原图被换过：后端已拒绝且零改动；把素材列表刷新到最新，用户关掉重开即以新版为基线
      if (e instanceof WriteBackFailure && e.api?.body?.code === 'source_changed') {
        void useAssetStore.getState().load()
      }
      setError(
        e instanceof WriteBackFailure
          ? e
          : new WriteBackFailure(e instanceof Error ? e.message : String(e), null),
      )
    } finally {
      setBusy(false)
    }
  }

  const writeBody = (
result ? (
        <div className="flex flex-col gap-2.5">
          <p className="text-xs text-ink-2">{wb('updatedIntro')}</p>
          <ul className="flex flex-col gap-1.5 rounded-lg bg-group p-2.5">
            {result.updated.map((f) => (
              <li
                key={f}
                className="flex items-center gap-2 rounded-md bg-surface px-2.5 py-1.5 font-mono text-xs text-ink shadow-thumb"
              >
                <Check size={ICON_SIZE.xs} aria-hidden className="shrink-0 text-ink-3" />
                <span className="min-w-0 truncate">{f}</span>
              </li>
            ))}
          </ul>
          <BackupDetails
            dir={result.backup_dir}
            summary={(slot) => wb('backupDone', { dir: slot })}
          />
          {result.verified !== null && (
            <p data-write-back="verified" className="text-xs text-ink-3">
              {wb('verified', { count: result.verified })}
            </p>
          )}
          {result.sizeMismatch && (
            <div className="flex flex-col items-start gap-1.5">
              <p className="text-xs leading-relaxed text-danger">{wb('sizeMismatch')}</p>
              <SendReportButton variant="primary" />
            </div>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-2.5">
          {/* 目标文件一眼可数：去彩框与硬边，改用中性凹槽托盘 + 文件卡（与导出回执同语言） */}
          <div className="flex flex-col gap-2 rounded-lg bg-group p-3">
            <p className="flex items-center gap-1.5 text-xs font-medium text-ink-2">
              <TriangleAlert size={ICON_SIZE.xs} aria-hidden className="shrink-0 text-ink-3" />
              <span className="shrink-0">{wb('targetsLabelNoDir')}</span>
              {/* 目录靠右、中间省略：不嵌进句子中间，长路径省略后句尾不会空出一截 */}
              {figuresDir && <MiddleEllipsis text={figuresDir} kind="path" className="flex-1 text-right font-normal text-ink-3" />}
            </p>
            <ul className="flex flex-col gap-1">
              {targetFiles.map((f) => (
                <li
                  key={f}
                  className="rounded-md bg-surface px-2.5 py-1.5 break-all font-mono text-xs text-ink shadow-thumb"
                >
                  {f}
                </li>
              ))}
            </ul>
          </div>
          <BackupDetails dir={backupDir} summary={(slot) => wb('backupSummary', { dir: slot })} />
          {annCount > 0 ? (
            <label
              className="flex items-center gap-2 text-xs text-ink-2"
              title={wb('annotationsTitle')}
            >
              <Checkbox
                aria-label={wb('withAnnotations', { count: annCount })}
                checked={withAnnotations}
                onChange={(e) => setWithAnnotations(e.target.checked)}
              />
              {wb('withAnnotations', { count: annCount })}
            </label>
          ) : (
            blockedReason && (
              <p className="text-xs text-ink-3">{wb('annotationsBlocked', { reason: blockedReason })}</p>
            )
          )}
          {error && <BlockedNotice error={error} panels={panels} onRerendered={() => setError(null)} />}
        </div>
      )
  )

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        onOpenChange(v)
        if (!v) {
          setResult(null)
          setError(null)
          setWithAnnotations(false)
          setPage(initialPage)
        }
      }}
      title={wb('title')}
      description={
        shownPage === 'records' || result
          ? undefined
          : editCount === 0
            ? wb('noOverridesTitle')
            : panels.length === 1
              ? wb('summaryOne', { count: editCount, stem: stems[0] ?? '' })
              : wb('summaryMany', { count: editCount, panels: panels.length })
      }
      size="md"
      busy={busy}
      footer={
        result || shownPage === 'records' ? (
          <Button variant={result ? 'primary' : 'secondary'} size="lg" onClick={() => onOpenChange(false)}>
            {wb('done')}
          </Button>
        ) : (
          <>
            <Button variant="secondary" size="lg" disabled={busy} onClick={() => onOpenChange(false)}>
              {translate('actions.cancel')}
            </Button>
            <Button
              data-write-back="confirm"
              variant="primary"
              size="lg"
              // 当前版本写不回去：再点一次结果一样，不留一颗点了没用的主按钮
              disabled={editCount === 0 || readOnly || error?.api?.body?.code === 'write_back_future_props'}
              title={readOnly ? wb('readOnlyTitle') : undefined}
              loading={busy}
              loadingLabel={wb('rewriting')}
              onClick={run}
            >
              <FileUp size={ICON_SIZE.sm} />
              {wb('confirm')}
            </Button>
          </>
        )
      }
    >
      {hasRecords && (
        <TabList label={wb('pagesLabel')} className="-mt-1 mb-2 h-8 shrink-0">
          <Tab
            active={shownPage === 'write'}
            panelId="wb-write"
            data-write-back-tab="write"
            onClick={() => setPage('write')}
          >
            {wb('pageWrite')}
          </Tab>
          <Tab
            active={shownPage === 'records'}
            panelId="wb-records"
            data-write-back-tab="records"
            onClick={() => setPage('records')}
          >
            {vh('trigger')}
          </Tab>
        </TabList>
      )}
      {shownPage === 'records' ? (
        <TabPanel id="wb-records">
          <WriteBackRecordsPage
            panels={panels}
            byFile={recordsByFile}
            focusFileId={panels[0]?.fileId}
            mtimeOf={baselineOf}
            onDone={() => onOpenChange(false)}
          />
        </TabPanel>
      ) : hasRecords ? (
        <TabPanel id="wb-write">{writeBody}</TabPanel>
      ) : (
        writeBody
      )}
    </Dialog>
  )
}

/** 属性页入口：作用于当前选中的单个面板 */
export function UpdateSourceButton({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const [open, setOpen] = useState(false)
  // 项目级只读：按钮保留但禁用，原因写在 title 里
  const readOnly = useProjectStore((s) => s.project?.settings?.allow_write_back === false)
  // runtime 素材没有原始图文件：入口**不渲染**（不是禁用——「写回」对它
  // 无从谈起，ADR 0013 §7），后端另有 runtime_asset_has_no_original_artifact
  // 硬拒绝兜底
  if (panel.fileKind === 'runtime') return null
  // 只数用户的修改：项目默认的「文字上下居中」等标记不是可写回的改动（与对话框的 editCount 同一口径）
  const edits = userEditCount(panel.overrides, sourceOverridesOf(panel))

  return (
    <>
      <Button
        variant="secondary"
        size="sm"
        disabled={!edits || readOnly}
        title={wb(
          readOnly
            ? 'readOnlyTitle'
            : edits
              ? 'hasOverridesTitle'
              : 'noOverridesTitle',
        )}
        data-write-back="open"
        data-write-back-entry="inspector"
        onClick={() => {
          if (!deferWhileWindowHeld(() => setOpen(true))) setOpen(true)
        }}
      >
        <FileUp size={ICON_SIZE.sm} />
        {wb('buttonLabel')}
      </Button>
      <WriteBackDialog panels={[panel]} open={open} onOpenChange={setOpen} />
    </>
  )
}

/**
 * 属性页的「写回记录」入口：打开同一个写回窗口，预先选好这张图、落在写回记录页。
 * 这张图没有写回记录时不渲染（记录页也不会出现）；读取记录失败时照样渲染，进去能看到原因。
 */
export function WriteBackRecordsButton({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const [open, setOpen] = useState(false)
  const records = useWriteBackRecords([panel.fileId], panel.fileKind !== 'runtime')
  if (panel.fileKind === 'runtime' || !fileIdsWithRecords([panel.fileId], records).length) {
    return null
  }
  return (
    <>
      {/* 恢复会重写原图，但不动磁盘以外的东西：与「写回」分档，ghost（打磨 O2） */}
      <Button
        variant="ghost"
        size="sm"
        className="text-ink-2"
        data-write-back="records"
        data-write-back-entry="inspector"
        onClick={() => setOpen(true)}
      >
        <RotateCcwClock size={ICON_SIZE.sm} />
        {vh('trigger')}
      </Button>
      <WriteBackDialog panels={[panel]} open={open} onOpenChange={setOpen} initialPage="records" />
    </>
  )
}

/**
 * 顶栏入口的目标解析：正在图内编辑的面板 > 选中的面板 > 当前画布上
 * 所有带未写回修改的面板。只算「有新东西可写」的——overrides 恰好等于
 * 写回基线的面板磁盘上已是那个样子，再写一遍毫无意义。
 * 同一素材被多个面板引用时只写一次（按画布次序取第一个）。
 */
export function useWriteBackTargets(active = true): PanelObject[] {
  const live = useDocumentStore((s) => (active ? s.doc.objects : null))
  // 退场仍要画最后一帧。关闭时不追踪拖动，重新打开即订阅当前文档。
  const objects = live ?? useDocumentStore.getState().doc.objects
  const selectedIds = useSelectionStore((s) => s.ids)
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  // baked_overrides 变化（写回完成后 load()）要让候选立即重算，否则按钮不熄灭
  const assets = useAssetStore((s) => s.byId)

  return useMemo(() => {
    void assets
    const candidates = objects.filter(
      (o): o is PanelObject =>
        o.type === 'panel' &&
        // runtime 素材没有原件，写回入口整个不出现（后端另有硬拒绝兜底）
        o.fileKind !== 'runtime' &&
        userEditCount(o.overrides, sourceOverridesOf(o)) > 0 &&
        !isJustBakedBaseline(o),
    )
    const pick = (list: PanelObject[]) => {
      const seen = new Set<string>()
      return list.filter((p) => !seen.has(p.fileId) && (seen.add(p.fileId), true))
    }
    const editing = candidates.filter((p) => p.id === elementPanelId)
    if (editing.length) return pick(editing)
    const selected = candidates.filter((p) => selectedIds.includes(p.id))
    if (selected.length) return pick(selected)
    return pick(candidates)
  }, [objects, selectedIds, elementPanelId, assets])
}

/**
 * 「⋯」菜单「文件」组：写回原始文件…（2026-09-30 重设计：写回从顶栏搬进 ⋯，与属性栏「源文件」里
 * 那一颗是同一个写回窗口）。无可写回内容时禁用并在项里写出原因，而不是消失；
 * 可写回的图不止一张时，项右侧的数字就是张数（此前顶栏按钮上的「写回 n」）。
 *
 * 窗口不能挂在菜单项里（菜单一合上项就卸载、窗口跟着没了），所以返回两块：
 * `item` 放进菜单，`dialog` 放在菜单外面。
 */
export function useWriteBackMenuEntry() {
  const [open, setOpen] = useState(false)
  // 订阅写回目标的只有菜单项和窗口，拖动已编辑的图不必连同顶栏一起重绘。
  return {
    item: <WriteBackMenuItem onOpen={() => setOpen(true)} />,
    dialog: <WriteBackMenuDialog open={open} onOpenChange={setOpen} />,
  }
}

function WriteBackMenuItem({ onOpen }: { onOpen: () => void }) {
  useTranslation('inspector')
  const targets = useWriteBackTargets()
  const readOnly = useProjectStore((s) => s.project?.settings?.allow_write_back === false)
  return (
    <MenuItem
      data-write-back="open"
      data-write-back-entry="menu"
      disabled={readOnly || !targets.length}
      tip={readOnly ? wb('topBarReadOnly') : !targets.length ? wb('noOverridesTitle') : undefined}
      shortcut={targets.length > 1 ? String(targets.length) : undefined}
      onSelect={() => {
        if (!deferWhileWindowHeld(onOpen)) onOpen()
      }}
    >
      {wb('menuItem')}
    </MenuItem>
  )
}

function WriteBackMenuDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const targets = useWriteBackTargets(open)
  return <WriteBackDialog panels={targets} open={open} onOpenChange={onOpenChange} />
}
