import { refuseArtifactOperation } from '@/lib/artifactValidation'
import { deferWhileWindowHeld } from '@/store/documentRestore'
import { useEffect, useMemo, useState } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { RotateCcw, TriangleAlert } from '@/components/ui/icons'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
import {
  backendErrorText,
  fetchHistory,
  historyPreviewUrl,
  restoreHistory,
  type HistoryVersion,
} from '@/lib/api'
import { cn } from '@/lib/utils'
import { restorePanelOverrides } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { finishActiveGesture } from '@/store/gestureCoordinator'
import { useRenderStore } from '@/store/renderStore'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { Select } from '../ui/Select'
import { Tip } from '../ui/Tooltip'

/**
 * 「写回记录」：每次写回之后那张图的状态（带缩略图），可以把磁盘上的原图文件恢复到某一次。
 * 2026-10-01（设计稿 C11）：原来属性栏里的「历史」弹层，改成写回窗口（`WriteBackDialog`）里的一页；
 * 这张图没有记录时这一页不出现，属性栏里的入口也不出现。恢复的逻辑一字未改。
 */

/** 时间线起点：脚本原始状态，后端用 n=-1 表示，永远存在 */
const ORIGIN: HistoryVersion = { n: -1, ts: '', count: 0, patches: [] }

const shortTs = (ts: string) => ts.replace(/^\d{4}-/, '').replace(/:\d{2}$/, '')

const stemOf = (fileId: string) => fileId.split('/').pop()?.replace(/\.[^.]+$/, '') ?? fileId

/** 本组文案在 inspector:versionHistory.* 下 */
const vh = (key: string, values?: Record<string, unknown>) =>
  translate(`versionHistory.${key}`, { ns: 'inspector', ...(values ?? {}) })

/** 读取失败也算「有这一页」：入口悄悄消失会让人以为从没写回过 */
export type RecordsOf = HistoryVersion[] | { error: string }

/**
 * 这些图各自的写回记录。素材的 mtime 一变（写回完成后 `assetStore.load()`）就重取，
 * 所以刚写回完，「写回记录」页会自己冒出来。`enabled` 关着就不发请求。
 */
export function useWriteBackRecords(
  fileIds: readonly string[],
  enabled = true,
): Record<string, RecordsOf> {
  const key = fileIds.join('\n')
  const mtimes = useAssetStore((s) => fileIds.map((f) => s.byId[f]?.mtime ?? 0).join(','))
  const [loaded, setLoaded] = useState<{ key: string; byFile: Record<string, RecordsOf> }>({
    key: '',
    byFile: {},
  })
  useEffect(() => {
    if (!enabled || !key) return
    let alive = true
    const ids = key.split('\n')
    void Promise.all(
      ids.map(
        (id) =>
          fetchHistory(id).then(
            (r): [string, RecordsOf] => [id, r.versions ?? []],
            (e): [string, RecordsOf] => [id, { error: backendErrorText(e) }],
          ),
      ),
    ).then((entries) => {
      if (alive) setLoaded({ key, byFile: Object.fromEntries(entries) })
    })
    return () => {
      alive = false
    }
  }, [key, mtimes, enabled])
  return enabled && loaded.key === key ? loaded.byFile : {}
}

/** 有记录（或读不出来）的那几张图的 fileId，按传入次序 */
export function fileIdsWithRecords(
  fileIds: readonly string[],
  byFile: Record<string, RecordsOf>,
): string[] {
  return fileIds.filter((f) => {
    const r = byFile[f]
    return !!r && (!Array.isArray(r) || r.length > 0)
  })
}

export function WriteBackRecordsPage({
  panels,
  byFile,
  focusFileId,
  mtimeOf,
  onDone,
}: {
  panels: PanelObject[]
  byFile: Record<string, RecordsOf>
  /** 预先选好的那张图（属性栏入口带来的） */
  focusFileId?: string
  /** 写回窗口打开时锁定的 mtime 基线；不给则取素材 store 当前值 */
  mtimeOf?: (fileId: string) => number | undefined
  /** 恢复成功之后（窗口随之关掉） */
  onDone: () => void
}) {
  useTranslation('inspector')
  const files = useMemo(
    () => fileIdsWithRecords([...new Set(panels.map((p) => p.fileId))], byFile),
    [panels, byFile],
  )
  const [picked, setPicked] = useState<string | null>(null)
  const fileId =
    (picked && files.includes(picked) && picked) ||
    (focusFileId && files.includes(focusFileId) && focusFileId) ||
    files[0]
  const panel = panels.find((p) => p.fileId === fileId)
  const records = fileId ? byFile[fileId] : undefined
  const [confirming, setConfirming] = useState<HistoryVersion | null>(null)
  if (!fileId || !panel || !records) return null

  if (!Array.isArray(records)) {
    return <p className="text-xs text-danger">{vh('loadFailed', { error: records.error })}</p>
  }
  // 起点 + 各版本，末位是当前基线
  const rows = [ORIGIN, ...records]
  const currentN = records[records.length - 1].n

  return (
    <div data-write-back-page="records" className="flex flex-col gap-2">
      {files.length > 1 && (
        <Select
          value={fileId}
          onChange={setPicked}
          ariaLabel={vh('pickFigure')}
          options={files.map((f) => ({ value: f, label: stemOf(f) }))}
        />
      )}
      {/* 四周留 2px：滚动容器会裁掉卡片的外环（此前只剩一道底边） */}
      <div className="-m-0.5 flex max-h-[44vh] flex-col gap-1.5 overflow-y-auto p-0.5">
        {rows.map((v) => (
          <VersionRow
            key={v.n}
            panel={panel}
            version={v}
            isCurrent={v.n === currentN}
            onRestore={() => setConfirming(v)}
          />
        ))}
      </div>

      <RestoreDialog
        panel={panel}
        version={confirming}
        mtimeOf={mtimeOf}
        onClose={() => setConfirming(null)}
        onDone={onDone}
      />
    </div>
  )
}

function VersionRow({
  panel,
  version,
  isCurrent,
  onRestore,
}: {
  panel: PanelObject
  version: HistoryVersion
  isCurrent: boolean
  onRestore: () => void
}) {
  useTranslation('inspector')
  // 恢复会重写原图：项目关了「允许写回原始文件」时与写回同一条规矩，禁用并把原因写在项里
  // （2026-10-01 用户拍板；此前的「历史」弹层没有这道守卫）
  const readOnly = useProjectStore((s) => s.project?.settings?.allow_write_back === false)
  const isOrigin = version.n < 0
  // 横向排：缩略图窄一点，四五个版本也能一屏看完
  return (
    <div
      className={cn(
        'flex items-stretch gap-2.5 rounded-md p-1.5 transition-colors',
        isCurrent ? 'bg-selected inset-ring inset-ring-border-strong' : 'bg-surface shadow-thumb',
      )}
    >
      <img
        loading="lazy"
        src={historyPreviewUrl(panel.fileId, version.n, 320)}
        alt=""
        className="h-14 w-[92px] shrink-0 rounded-xs bg-paper object-contain shadow-thumb"
      />
      <div className="flex min-w-0 flex-1 flex-col justify-center gap-0.5">
        <p className={cn('truncate text-xs', isCurrent ? 'text-ink' : 'text-ink-2')}>
          {isOrigin ? vh('origin') : vh('editCount', { count: version.count })}
          {isCurrent && vh('currentSuffix')}
        </p>
        {!isOrigin && version.ts && (
          <p className="truncate text-xs tabular-nums text-ink-3">{shortTs(version.ts)}</p>
        )}
        {!isCurrent && readOnly && (
          <p data-write-back="restore-reason" className="text-xs text-ink-3">
            {vh('readOnlyReason')}
          </p>
        )}
      </div>
      {/* 「恢复」在行尾、与整行居中：塞在名字下面时它的内边距让字比名字缩进一截 */}
      {!isCurrent &&
        (readOnly ? (
          <Button variant="secondary" size="sm" data-write-back="restore" className="mr-1 shrink-0 self-center" disabled>
            {vh('restore')}
          </Button>
        ) : (
          <Tip label={vh('restoreTip')} side="left">
            <Button
              variant="secondary"
              size="sm"
              data-write-back="restore"
              className="mr-1 shrink-0 self-center"
              onClick={onRestore}
            >
              {vh('restore')}
            </Button>
          </Tip>
        ))}
    </div>
  )
}

function RestoreDialog({
  panel,
  version,
  mtimeOf,
  onClose,
  onDone,
}: {
  panel: PanelObject
  version: HistoryVersion | null
  mtimeOf?: (fileId: string) => number | undefined
  onClose: () => void
  onDone: () => void
}) {
  const { t } = useTranslation('inspector')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // 与后端同一目录：历史恢复复用写回函数，按项目设置的备份根目录选择（project_backup_dir）
  const projectBackupDir = useProjectStore((s) => s.project?.backup_dir)
  const backupDirShown = projectBackupDir || 'tavottofile/original_backups'

  const run = async () => {
    if (!version) return
    // 只读窗口里的内容可能是旧的：恢复会换掉原图并替换面板 override（commit 还会被门挡住，窗口与文件就对不上）
    if (deferWhileWindowHeld(() => void run())) return
    // 写回记录恢复同样是离散动作：先收掉还开着的连续编辑，否则整份
    // overrides 替换会被并进上一条历史（issue #131 的同一条毛病）
    finishActiveGesture()
    setBusy(true)
    setError(null)
    try {
      // 与写回同一条前置校验：素材被工具之外改过就别按旧状态覆盖（409 source_changed）
      refuseArtifactOperation(panel)
      const mtime = mtimeOf?.(panel.fileId) ?? useAssetStore.getState().byId[panel.fileId]?.mtime
      const res = await restoreHistory(panel.fileId, version.n, mtime)
      // 文件、基线、当前面板的 overrides 三者对齐，否则下次进编辑态又会打架
      // 恢复来的条目带着它们写下那一刻的身份，原样放回（ADR 0083）
      restorePanelOverrides(panel.id, msg('history.restoreVersion', undefined, 'inspector'), res.patches)
      await useAssetStore.getState().load()
      useRenderStore.getState().markStale([panel.fileId])
      useUiStore
        .getState()
        .setStatus(msg('versionHistory.restored', { dir: res.backup_dir }, 'inspector'), 'done')
      onClose()
      onDone()
    } catch (e) {
      setError(backendErrorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={!!version}
      onOpenChange={(v) => !v && onClose()}
      title={vh('restoreTitle')}
      description={
        version?.n === -1
          ? vh('originDescription')
          : vh('versionDescription', { count: version?.count ?? 0, ts: version?.ts ?? '' })
      }
      size="md"
      busy={busy}
      footer={
        <>
          <Button variant="secondary" size="lg" disabled={busy} onClick={onClose}>
            {translate('actions.cancel')}
          </Button>
          <Button
            variant="primary"
            size="lg"
            loading={busy}
            loadingLabel={vh('rewriting')}
            onClick={run}
          >
            <RotateCcw size={ICON_SIZE.sm} />
            {vh('confirmRestore')}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-2.5">
        <div className="flex items-start gap-2 rounded-md bg-surface-hover p-3">
          <IconSlot className="text-xs leading-relaxed"><TriangleAlert size={ICON_SIZE.sm} className="shrink-0 text-ink-3" /></IconSlot>
          <p className="text-xs leading-relaxed text-ink-2">
            {/* 句子会折行：完整路径随句折行（break-all），不再只给末级目录 */}
            <span className="break-all">{vh('warnBody', { dir: backupDirShown })}</span>
            <span className="mt-1 block text-ink-3">{vh('warnForward')}</span>
          </p>
        </div>

        {version?.n === -1 && (
          <div className="flex items-start gap-2 rounded-md bg-danger-surface p-3">
            <IconSlot className="text-xs leading-relaxed"><TriangleAlert size={ICON_SIZE.sm} className="shrink-0 text-danger" /></IconSlot>
            <p className="text-xs leading-relaxed text-danger-content">
              {/* 句中有 <b> 强调，走 Trans 保留标签而不是把句子切三段 */}
              <Trans
                t={t}
                i18nKey="versionHistory.originWarn"
                components={{ b: <b className="font-medium" /> }}
              />
            </p>
          </div>
        )}
        {error && <p className="text-xs text-danger">{vh('restoreFailed', { error })}</p>}
      </div>
    </Dialog>
  )
}
