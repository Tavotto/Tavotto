import { useEffect, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { TextInput } from '@/components/ui/Input'
import { useFormatMessage } from '@/i18n/react'
import { currentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { PREPARE_REASON_KNOWN, prepareKey, usePrepareStore, usesKeyConnection } from '@/store/dataPrepareStore'
import { PrivacyNote } from './PrivacyNote'

/** 与「试试建议」同一副小胶囊 */
const CAPSULE = 'h-7 shrink-0 rounded-full border border-border bg-surface-hover px-2.5 text-xs font-medium text-ink outline-none hover:bg-border focus-visible:focus-ring disabled:opacity-40 disabled:hover:bg-surface-hover'
/** 行内「取消」「重新开始」：与大文件读取行的「取消」同一副（无框，悬停才有底） */
const INLINE = 'h-6 shrink-0 rounded-full px-2.5 text-xs text-ink-3 outline-none hover:bg-surface-hover hover:text-ink focus-visible:focus-ring'

/**
 * 数据页右栏的「让 AI 整理数据」：一个单行输入框 + 一枚小胶囊（Enter 也能交），夹在文件名与列角色之间；留空交 = 用默认要求。
 *  - 进行中：输入框那一行换成一行灰字（阶段 + 行内「取消」），高度不变；
 *  - 整理好：自动用整理好的表出备选（`dataFigureStore.applyPrepared`，候选区原样显示）；输入框留着，可以再说一句（接着改）；
 *    之前说过的话只显示上一句，其余收在这一行的 title 里；
 *  - 失败：一行灰字说原因，输入框回来，换句话再交；
 *  - 没连 AI / 两道开关没开：整块不出现（判据见 `usePrepareAvailable`）。
 * 隐私说明（`PrivacyNote`）在输入框下面。
 */
export function PrepareBox() {
  const { t } = useTranslation('ai')
  const fm = useFormatMessage()
  const selected = useDataFigureStore((s) => s.selected)
  const group = useDataFigureStore((s) => s.group)
  const drawing = useDataFigureStore((s) => s.drawingId != null)
  const preparedKey = useDataFigureStore((s) => s.preparedKey)
  const choice = useDataFigureStore((s) => s.understandingChoice)
  const probed = usePrepareStore((s) => s.probed)
  const path = selected?.path ?? ''
  const key = prepareKey(path)
  const sess = usePrepareStore((s) => (selected ? s.sessions[key] : undefined))
  const refused = usePrepareStore((s) => (selected ? s.errors[key] : undefined))
  const [text, setText] = useState('')
  useEffect(() => setText(''), [path])
  useEffect(() => {
    void usePrepareStore.getState().probe()
  }, [])
  const ready = sess?.state === 'ready'
  // 打的话留到这一轮成功才清：失败 / 取消 / 被拒都还在输入框里，不用重打
  const okRound = ready && sess != null && (sess.round === 1 || sess.lastRound?.ok === true)
  useEffect(() => {
    if (okRound) setText('')
  }, [okRound, sess?.round, sess?.sid])
  // 回到一份已经整理好的文件 / 读原文件把整理好的表挤掉了：补出备选（出图中等它结束）
  useEffect(() => {
    if (ready && sess && !group) useDataFigureStore.getState().applyPrepared(sess.sid, sess.round)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, sess?.sid, sess?.round, preparedKey, group, drawing, path])

  const available = probed?.pj === currentProjectId() && probed.ok && usesKeyConnection(choice)
  const running = sess?.state === 'running'
  if (!selected || group || !(available || running || ready)) return null

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (running || drawing) return
    if (ready && text.trim() === '') return
    await usePrepareStore.getState().submit(path, text)
  }

  const reasonText = (r: string) => (PREPARE_REASON_KNOWN.includes(r) ? t(`dataFigureV2.prepare.reason.${r}`) : '')
  // 一行灰字：整理好了（带上一句话）/ 失败 / 这一句没做成 / 请求被拒
  let line: string | null = null
  let lineTitle: string | undefined
  if (refused) line = fm(refused.msg)
  else if (ready && sess) {
    const last = sess.said[sess.said.length - 1]
    if (sess.round > 1 && sess.lastRound?.ok === false && sess.lastRound.reason !== 'cancelled') {
      const r = reasonText(sess.lastRound.reason)
      line = r ? t('dataFigureV2.prepare.keptOld', { reason: r }) : t('dataFigureV2.prepare.keptOldPlain')
    } else {
      line = last ? t('dataFigureV2.prepare.readySaid', { text: last }) : t('dataFigureV2.prepare.ready')
      if (sess.said.length > 1) lineTitle = sess.said.map((s, i) => `${i + 1}. ${s}`).join('\n')
      else if (last) lineTitle = last
    }
  } else if (sess?.state === 'failed') {
    const r = reasonText(sess.reason)
    line = r ? t('dataFigureV2.prepare.failed', { reason: r }) : t('dataFigureV2.prepare.failedPlain')
  }
  const budgetOut = refused?.code === 'prepare_budget_exhausted'
  const cancelling = sess?.phase === 'cancelling'
  const phaseText = sess?.phase ? t(sess.phase === 'reading' && sess.round > 1 ? 'dataFigureV2.prepare.phase.readingMore' : `dataFigureV2.prepare.phase.${sess.phase}`) : t('dataFigureV2.prepare.phase.reading')

  return (
    <div data-data-prepare data-prepare-state={running ? 'running' : (sess?.state ?? 'idle')} className="mb-3 flex flex-col gap-1">
      {running ? (
        <p data-prepare-status role="status" className="flex h-7 items-center justify-between gap-2 text-sm text-ink-3">
          <span className="min-w-0 truncate">{phaseText}</span>
          {!cancelling && (
            <button type="button" data-prepare-cancel title={t('dataFigureV2.prepare.cancelTip')} onClick={() => void usePrepareStore.getState().cancel(path)} className={INLINE}>
              {t('dataFigureV2.working.cancel')}
            </button>
          )}
        </p>
      ) : (
        <form onSubmit={(e) => void submit(e)} className="flex h-7 items-center gap-1.5">
          <TextInput
            data-prepare-input
            value={text}
            maxLength={2000}
            onChange={(e) => setText(e.target.value)}
            placeholder={ready ? t('dataFigureV2.prepare.placeholderMore') : t('dataFigureV2.prepare.placeholder')}
            aria-label={ready ? t('dataFigureV2.prepare.placeholderMore') : t('dataFigureV2.prepare.placeholder')}
            disabled={drawing || budgetOut}
            className="min-w-0 flex-1"
          />
          <button type="submit" data-prepare-go title={ready ? t('dataFigureV2.prepare.againTip') : t('dataFigureV2.prepare.goTip')} disabled={drawing || budgetOut || (ready && text.trim() === '')} className={CAPSULE}>
            {ready ? t('dataFigureV2.prepare.again') : t('dataFigureV2.prepare.go')}
          </button>
        </form>
      )}
      {line && (
        <p data-prepare-line className="mt-0.5 flex items-baseline gap-2 text-xs text-ink-2">
          <span className="min-w-0 truncate" title={lineTitle ?? line}>
            {line}
          </span>
          {budgetOut && (
            <button type="button" data-prepare-restart onClick={() => void usePrepareStore.getState().restart(path)} className={INLINE}>
              {t('dataFigureV2.prepare.restart')}
            </button>
          )}
        </p>
      )}
      <div className="mt-1.5"><PrivacyNote kind="send" used={sess != null} /></div>
    </div>
  )
}
