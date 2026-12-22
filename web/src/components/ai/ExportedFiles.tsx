import { msg, t as translate } from '@/i18n'
import type { AiExport } from '@/lib/api'
import { canRevealInFileManager, revealExportedFile } from '@/lib/desktop'
import { exportLocationDisplay } from '@/lib/exportLocation'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'
import { revealLabel } from '../ProjectPickerRow'
import { Button } from '../ui/Button'
import { MiddleEllipsis } from '../ui/MiddleEllipsis'
import { exportedWhileUnsaved } from './exportNotes'

const ai = (key: string, values?: Record<string, unknown>) => translate(key, { ns: 'ai', ...(values ?? {}) })

/** 这一轮助手导出了什么、在哪里（位置写法与导出对话框同一份，全路径在 title 里） */
export function ExportedFiles({ sessionId, exports }: { sessionId: string; exports: AiExport[] }) {
  const project = useProjectStore((s) => s.project)
  return (
    <div data-ai-exports className="flex min-w-0 flex-col gap-1 text-sm text-ink-3">
      {exports.map((e, i) => {
        const issues = e.errors + e.warnings + e.not_verifiable
        return (
          <div key={i} className="flex min-w-0 flex-col items-start gap-0.5">
            <span className="break-all text-ink-2">{ai('exported.files', { files: e.files.join(ai('exported.listSep')) })}</span>
            <span title={e.dir} className="flex w-full min-w-0 items-center gap-1">
              <span className="shrink-0">{ai('exported.location')}</span>
              <MiddleEllipsis text={exportLocationDisplay(e.dir, project)} />
            </span>
            {e.failed.length > 0 && <span>{ai('exported.failed', { formats: e.failed.join(ai('exported.listSep')).toUpperCase() })}</span>}
            {issues > 0 && <span>{ai('exported.issues', { count: issues })}</span>}
            {canRevealInFileManager() && (
              <Button
                size="sm"
                onClick={() =>
                  void revealExportedFile(e.dir, e.files[0]).then((ok) => {
                    if (!ok) useUiStore.getState().setStatus(msg('exported.revealFailed', { path: `${e.dir}/${e.files[0]}` }, 'ai'), 'error')
                  })
                }
              >
                {revealLabel()}
              </Button>
            )}
          </div>
        )
      })}
      {exportedWhileUnsaved(sessionId) && <span data-ai-export-unsaved>{ai('exported.unsaved')}</span>}
    </div>
  )
}
