import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { aiConfirmPreviewUrl } from '@/lib/api'
import { isOnCanvas, useAgentConfirmStore } from '@/store/agentConfirmStore'
import type { AiSession } from '@/store/aiStore'
import { useDocumentStore } from '@/store/documentStore'
import { Button } from '../ui/Button'

const ct = (key: string, values?: Record<string, unknown>) =>
  translate(`confirm.${key}`, { ns: 'ai', ...(values ?? {}) })

/**
 * 改图助手要往外发东西或改环境变量之前的确认卡（ADR 0248 §五）：一句话 + 要发的内容 + 小字说明 + 一个主按钮、一个文字按钮。
 * 只有这里的点击能确认；卡上的内容是服务端冻结好的那一份。没发成（没等到确认 / 画布改过 / 画面出不来）原地换成一行说明。
 */
export function ConfirmCardSlot({ session }: { session: AiSession }) {
  useTranslation('ai')
  const sid = session.id
  const running = session.status === 'running'
  const entry = useAgentConfirmStore((s) => s.cards[sid])
  const notice = useAgentConfirmStore((s) => s.notices[sid])
  const documentId = useDocumentStore((s) => s.documentId)

  const onCanvas = useDocumentStore((s) => !entry || isOnCanvas(s.doc.objects, entry.card))

  // 挂载（含刷新、切回项目）时取一次；要画面的卡在换了排版 / 画布、图回到眼前时再试一次
  useEffect(() => {
    if (running) void useAgentConfirmStore.getState().refresh(sid, session.project)
  }, [sid, session.project, running, documentId, onCanvas])

  if (notice && !entry) {
    return (
      <p data-ai-confirm-notice={notice} className="m-0 break-words text-sm text-ink-3">
        {ct(notice)}
      </p>
    )
  }
  if (!entry || !running) return null
  const { card, busy } = entry
  const { view } = card
  const answer = (yes: boolean) => void useAgentConfirmStore.getState().answer(sid, yes)
  const labels = {
    share: { title: ct('shareTitle'), notes: [ct('titleNote', { title: view.title }), ct('uploadNote')], yes: ct('share'), no: ct('notShare') },
    update: { title: ct('updateTitle', { title: view.title }), notes: [ct('uploadNote')], yes: ct('update'), no: ct('notUpdate') },
    reply: { title: ct('replyTitle', { author: view.author }), notes: [ct('replyNote')], yes: ct('send'), no: ct('notSend') },
    env: { title: ct('envTitle'), notes: [ct('envNote')], yes: ct('set'), no: ct('notSet') },
  }[card.kind]

  let body: ReactNode = null
  if (card.preview) {
    body = (
      <img
        data-ai-confirm-preview
        className="mx-auto max-h-24 w-full object-contain"
        src={aiConfirmPreviewUrl(sid, card.id, session.project)}
        alt={ct('preview')}
      />
    )
  } else if (card.kind === 'reply') {
    body = <p className="m-0 max-h-37.5 overflow-y-auto whitespace-pre-wrap break-words text-ink">{`“${view.body}”`}</p>
  } else if (card.kind === 'env') {
    // 变量值只给发起任务的页面（`private`）；别处只列名字，值写「已隐藏」
    const rows = card.private
      ? Object.entries(card.private)
      : (view.names ?? []).map((name) => [name, translate('hiddenState', { ns: 'inspector' })])
    body = (
      <ul className="m-0 flex max-h-37.5 flex-col gap-1 overflow-y-auto p-0">
        {rows.map(([name, value]) => (
          <li key={name} className="list-none break-all font-mono text-sm text-ink">
            {name}={value}
          </li>
        ))}
      </ul>
    )
  }
  // 画面还没出好、或这一页看不到变量值（不是发起任务的那个页面）：不能同意
  const otherPage = entry.otherPage || (card.kind === 'env' && !card.private)
  const needsCanvas = !onCanvas && (card.kind === 'share' || card.kind === 'update')
  const notReady = card.needs_preview || needsCanvas || (card.kind === 'env' && !card.private)
  const why = otherPage ? ct('otherPage') : needsCanvas ? ct('openCanvas') : null

  return (
    <div
      data-ai-confirm={card.kind}
      role="group"
      aria-label={labels.title}
      className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3 text-base"
    >
      <p className="m-0 break-words font-medium text-ink">{labels.title}</p>
      {body && <div className="rounded-md border border-border p-2">{body}</div>}
      <div className="flex flex-col gap-1">
        {labels.notes.map((n) => (
          <p key={n} className="m-0 break-words text-sm text-ink-3">
            {n}
          </p>
        ))}
      </div>
      <div className="mt-0.5 flex items-center gap-2">
        <Button variant="primary" size="md" data-ai-confirm-yes loading={busy} disabled={busy || notReady} disabledReason={why ?? undefined} onClick={() => answer(true)}>
          {labels.yes}
        </Button>
        <Button variant="ghost" size="md" data-ai-confirm-no disabled={busy} onClick={() => answer(false)}>
          {labels.no}
        </Button>
      </div>
      {why && (
        <p role="status" data-ai-confirm-why className="m-0 break-words text-sm text-ink-3">
          {why}
        </p>
      )}
    </div>
  )
}
