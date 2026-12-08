import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import type { AiDataChatItem } from '@/lib/api'
import { currentProjectId } from '@/lib/session'
import { useDataChatStore } from '@/store/dataChatStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { Button } from '../ui/Button'
import { TextArea } from '../ui/Input'

const ai = (key: string, values?: Record<string, unknown>) => translate(key, { ns: 'ai', ...(values ?? {}) })

/** 失败码 → 文案键（闭集，其余一律 `internal`） */
const REASONS = new Set(['auth', 'quota', 'network', 'budget', 'internal', 'no_options'])
/** 发不出去的稳定码 → 文案键 */
const SEND_ERRORS = new Set(['data_chat_no_connection', 'data_chat_busy', 'data_chat_rounds_exhausted', 'data_chat_input_invalid'])
/** 引擎认识的画法码（与数据页候选标题同一张表） */
const KNOWN_KINDS = new Set(['points_mean', 'box_points', 'violin_points', 'ecdf_groups', 'bar_error', 'line_points', 'line_band', 'points_err', 'line_err', 'bar_err', 'ranking_dots', 'ranking_points', 'ranking_bar', 'line_units', 'scatter_fit', 'scatter', 'hist', 'ecdf', 'density', 'box_points_single'])

const kindTitle = (code: string | null) =>
  ai(`dataFigureV2.candidate.${code && KNOWN_KINDS.has(code) ? code : 'other'}.title`)

/** 交接卡片上的一行「横轴 · 纵轴 · 分组」（列名是用户数据，只当文本） */
function picksLine(picks: Record<string, string | string[]>): string {
  const show = (v: string | string[] | undefined) => (Array.isArray(v) ? v.join('、') : v && v !== 'none' ? v : null)
  return (['x', 'y', 'group'] as const)
    .map((k) => [k, show(picks[k])] as const)
    .filter(([, v]) => v)
    .map(([k, v]) => ai(`dataChat.role.${k}`, { column: v }))
    .join(' · ')
}

/**
 * 助手面板的「从数据出图」（ADR 0236 第 3b 期）：在输入区上方就地展开的一段小对话。用户说想看什么 → AI 看数据（只看表名、列名、列类型）→
 * 交接卡片「在数据页打开」：数据页按这张表、这几列开草稿，缩略图、选图、新建都在数据页（新建只有那一处）。AI 的问题带选项时，点选项就是回答。
 * 确认题（数据设计 / 样本编号 / 误差类型）不在这里出现，只在数据页右栏由用户点。
 */
export function DataFigureChat({ onClose }: { onClose: () => void }) {
  useTranslation('ai')
  // 只显示本项目的会话（换项目后、重新探测之前的那一下也不露出上一个项目的表）
  const session = useDataChatStore((s) => (s.pj === currentProjectId() ? s.session : null))
  const sending = useDataChatStore((s) => s.pj === currentProjectId() && s.sending)
  const error = useDataChatStore((s) => s.error)
  const availability = useDataChatStore((s) => s.availability)
  const [text, setText] = useState('')
  const running = sending || session?.state === 'running'
  const exhausted = !!session && session.rounds >= session.max_rounds && session.state !== 'running'
  const canSend = !!text.trim() && !running && !exhausted

  const send = (said: string) => {
    if (!said.trim() || running) return
    void useDataChatStore.getState().send(said)
    setText('')
  }

  const open = (item: Extract<AiDataChatItem, { kind: 'handoff' }>) => {
    useDataFigureStore.getState().openFromAssistant({ path: item.file.path, sheet: item.file.sheet }, item.picks)
  }

  const connection = session?.connection ?? availability?.connection ?? null
  const lastAi = session?.state === 'asking' ? [...session.items].reverse().find((i) => i.kind === 'ai') : undefined

  return (
    <div data-ai-data-chat className="mb-2 flex flex-col gap-2 rounded-lg bg-surface-hover p-3">
      <div className="flex items-center justify-between">
        <p className="type-title">{ai('dataChat.title')}</p>
        {session && (
          <Button data-ai-data-chat-new size="sm" className="text-ink-2" disabled={running} onClick={() => useDataChatStore.getState().reset()}>
            {ai('dataChat.new')}
          </Button>
        )}
      </div>

      {!session && <p className="text-sm text-ink-2">{ai('dataChat.intro')}</p>}

      {session && (
        <div data-ai-data-chat-thread aria-live="polite" className="flex max-h-72 flex-col gap-1.5 overflow-y-auto">
          {session.items.map((item, i) =>
            item.kind === 'user' ? (
              <p key={i} data-ai-data-chat-item="user" className="self-end rounded-lg bg-surface px-2.5 py-1.5 text-sm text-ink">
                {item.text}
              </p>
            ) : item.kind === 'ai' ? (
              <p key={i} data-ai-data-chat-item="ai" className="text-sm text-ink-2">
                {item.text}
              </p>
            ) : (
              <div key={i} data-ai-data-chat-item="handoff" className="rounded-lg border border-border bg-surface p-2.5 text-sm">
                <p className="font-medium text-ink">{item.file.sheet ? ai('dataChat.fileSheet', { path: item.file.path, sheet: item.file.sheet }) : item.file.path}</p>
                {picksLine(item.picks) && <p className="text-ink-2">{picksLine(item.picks)}</p>}
                {i === session.items.length - 1 && session.handoff && (
                  <p className="text-xs text-ink-3">
                    {ai('dataChat.recommended', { kind: kindTitle(session.handoff.recommended), count: session.handoff.candidates })}
                  </p>
                )}
                <Button data-ai-data-chat-open variant="primary" size="sm" className="mt-2" onClick={() => open(item)}>
                  {ai('dataChat.open')}
                </Button>
              </div>
            ),
          )}
          {lastAi && lastAi.kind === 'ai' && lastAi.options.length > 0 && (
            <div data-ai-data-chat-options role="group" aria-label={lastAi.text} className="flex flex-wrap gap-1.5">
              {lastAi.options.map((o) => (
                <Button key={o} data-ai-data-chat-option variant="secondary" size="sm" disabled={running} onClick={() => send(o)}>
                  {o}
                </Button>
              ))}
            </div>
          )}
          {running && (
            <div className="flex items-center justify-between">
              <p data-ai-data-chat-note="running" className="text-sm text-ink-3">
                {ai('dataChat.running')}
              </p>
              <Button data-ai-data-chat-cancel size="sm" disabled={!session || session.state !== 'running'} onClick={() => void useDataChatStore.getState().cancel()}>
                {ai('dataChat.cancel')}
              </Button>
            </div>
          )}
          {session.state === 'failed' && (
            <p data-ai-data-chat-note="failed" className="text-sm text-ink-2">
              {ai(`dataChat.reason.${session.reason && REASONS.has(session.reason) ? session.reason : 'internal'}`)}
            </p>
          )}
          {session.state === 'cancelled' && (
            <p data-ai-data-chat-note="cancelled" className="text-sm text-ink-3">
              {ai('dataChat.cancelled')}
            </p>
          )}
        </div>
      )}

      {error && (
        <p data-ai-data-chat-note="error" className="text-sm text-ink-2">
          {ai(`dataChat.error.${SEND_ERRORS.has(error) ? error : 'other'}`)}
        </p>
      )}
      {exhausted && (
        <p data-ai-data-chat-note="exhausted" className="text-xs text-ink-3">
          {ai('dataChat.error.data_chat_rounds_exhausted')}
        </p>
      )}

      <TextArea
        data-ai-data-chat-input
        aria-label={ai('dataChat.inputLabel')}
        placeholder={ai(session ? 'dataChat.replyPlaceholder' : 'dataChat.placeholder')}
        value={text}
        rows={2}
        disabled={exhausted}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          e.stopPropagation()
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            if (canSend) send(text)
          }
        }}
      />
      <p data-ai-data-chat-privacy className="text-xs text-ink-3">
        {ai(connection === 'cli' ? 'dataChat.privacyCli' : connection === 'hosted' ? 'dataChat.privacyHosted' : 'dataChat.privacy')}
      </p>
      <div className="flex justify-end gap-1.5">
        <Button data-ai-data-chat-close size="sm" onClick={onClose}>
          {ai('dataChat.close')}
        </Button>
        <Button data-ai-data-chat-send variant="primary" size="sm" disabled={!canSend} onClick={() => send(text)}>
          {ai('dataChat.send')}
        </Button>
      </div>
    </div>
  )
}
