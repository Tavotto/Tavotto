import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import type { AiDataChatItem } from '@/lib/api'
import { currentProjectId } from '@/lib/session'
import { useDataChatStore } from '@/store/dataChatStore'
import { ChatCandidates } from './ChatCandidates'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { Button } from '../ui/Button'
import { AskForm } from '../changePlan/AnswerBlocks'

const ai = (key: string, values?: Record<string, unknown>) => translate(key, { ns: 'ai', ...(values ?? {}) })

/** 失败码 → 文案键（闭集，其余一律 `internal`） */
const REASONS = new Set(['auth', 'quota', 'network', 'budget', 'internal', 'no_options'])
/** 发不出去的稳定码 → 文案键 */
const SEND_ERRORS = new Set(['data_chat_no_connection', 'data_chat_busy', 'data_chat_rounds_exhausted', 'data_chat_input_invalid'])
/** 引擎认识的画法码（与数据页候选标题同一张表） */
const KNOWN_KINDS = new Set(['bubble', 'event_raster', 'beeswarm', 'signal_stack', 'ridgeline', 'radar', 'sankey', 'network', 'pie', 'curves_3d', 'ridges_3d', 'shap_dashboard', 'tauc', 'offset_lines', 'volcano', 'points_mean', 'box_points', 'violin_points', 'ecdf_groups', 'bar_error', 'line_points', 'line_band', 'points_err', 'line_err', 'bar_err', 'ranking_dots', 'ranking_points', 'ranking_bar', 'line_units', 'trend_facets', 'paired_lines', 'stacked_bar', 'grouped_bar', 'scatter_identity', 'scatter_fit', 'scatter', 'hist', 'ecdf', 'density', 'box_points_single', 'field_map', 'heatmap', 'heatmap_corr', 'heatmap_square', 'forest', 'peak_fit', 'peak_fit_raised'])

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

/** 本项目此刻有没有「从数据出图」的对话（换项目后、重新探测之前也不露出上一个项目的） */
export const useHasDataChat = () => useDataChatStore((s) => s.pj === currentProjectId() && (!!s.session || s.sending || !!s.error))

/**
 * 助手对话流里的「从数据出图」一段（ADR 0236 第 3b 期）。没有单独的按钮和输入框：用户在助手平时那个输入框里说（没选图时直接说；
 * 选着图时 `@` 一个数据文件或写出带扩展名的文件名），话就进这一段。AI 只看表名、列名、列类型；
 * 交接卡片「在数据页打开」：数据页按这张表、这几列开草稿，缩略图、选图、新建都在数据页。AI 的问题带选项时，点选项就是回答。
 * 确认题（数据设计 / 样本编号 / 误差类型）不在这里出现，只在数据页右栏由用户点。
 */
export function DataChatThread({ after }: { after?: ReactNode } = {}) {
  useTranslation('ai')
  const session = useDataChatStore((s) => (s.pj === currentProjectId() ? s.session : null))
  const sending = useDataChatStore((s) => s.pj === currentProjectId() && s.sending)
  const error = useDataChatStore((s) => (s.pj === currentProjectId() ? s.error : null))
  const availability = useDataChatStore((s) => s.availability)
  const running = sending || session?.state === 'running'
  const exhausted = !!session && session.rounds >= session.max_rounds && session.state !== 'running'

  const open = (item: Extract<AiDataChatItem, { kind: 'handoff' }>) => {
    useDataFigureStore.getState().openFromAssistant({ path: item.file.path, sheet: item.file.sheet }, item.picks)
  }
  // 只有最近一次交接出活的备选卡片（更早的退成静态摘要，免得几张卡片抢同一份数据页状态）
  const lastHandoff = session ? session.items.map((it) => it.kind).lastIndexOf('handoff') : -1
  const connection = session?.connection ?? availability?.connection ?? null
  const lastAi = session?.state === 'asking' ? [...session.items].reverse().find((i) => i.kind === 'ai') : undefined

  return (
    <section data-ai-data-chat aria-label={ai('dataChat.title')} className="flex flex-col gap-(--item-gap)">
      <div className="flex items-center justify-between">
        <p className="type-caption text-ink-3">{ai('dataChat.title')}</p>
        <Button data-ai-data-chat-new size="sm" className="text-ink-2" disabled={running} onClick={() => useDataChatStore.getState().reset()}>
          {ai('dataChat.end')}
        </Button>
      </div>
      <div data-ai-data-chat-thread aria-live="polite" className="flex flex-col gap-(--item-gap)">
        {session?.items.map((item, i) =>
          item.kind === 'user' ? (
            <p key={i} data-ai-data-chat-item="user" className="self-end whitespace-pre-wrap rounded-lg bg-surface-hover px-2.5 py-1.5 text-base text-ink">
              {item.text}
            </p>
          ) : item.kind === 'ai' ? (
            <p key={i} data-ai-data-chat-item="ai" className="text-base text-ink-2">
              {item.text}
            </p>
          ) : (
            <ChatCandidates
              key={i}
              item={item}
              chatKey={`${session.id}:${i}`}
              active={i === lastHandoff}
              fallback={
              <div data-ai-data-chat-item="handoff" className="rounded-lg border border-border bg-surface p-2.5 text-base">
                <p className="font-medium text-ink">{item.file.sheet ? ai('dataChat.fileSheet', { path: item.file.path, sheet: item.file.sheet }) : item.file.path}</p>
                {picksLine(item.picks) && <p className="text-ink-2">{picksLine(item.picks)}</p>}
                {i === session.items.length - 1 && session.handoff && (
                  <p className="text-sm text-ink-3">
                    {ai('dataChat.recommended', { kind: kindTitle(session.handoff.recommended), count: session.handoff.candidates })}
                  </p>
                )}
                <Button data-ai-data-chat-open variant="primary" size="sm" className="mt-2" onClick={() => open(item)}>
                  {ai('dataChat.open')}
                </Button>
              </div>
              }
            />
          ),
        )}
        {lastAi && lastAi.kind === 'ai' && (lastAi.fields?.length ?? 0) > 0 && (
          <div data-ai-data-chat-form>
            <AskForm key={lastAi.text} fields={lastAi.fields!} say="" onSay={running ? undefined : (t) => void useDataChatStore.getState().send(t)} />
          </div>
        )}
        {lastAi && lastAi.kind === 'ai' && lastAi.options.length > 0 && (
          <div data-ai-data-chat-options role="group" aria-label={lastAi.text} className="flex flex-wrap gap-1.5">
            {lastAi.options.map((o) => (
              <Button key={o} data-ai-data-chat-option variant="secondary" size="sm" disabled={running} onClick={() => void useDataChatStore.getState().send(o)}>
                {o}
              </Button>
            ))}
          </div>
        )}
        {running && (
          <div className="flex items-center justify-between">
            <p data-ai-data-chat-note="running" className="text-base text-ink-3">
              {ai('dataChat.running')}
            </p>
            <Button data-ai-data-chat-cancel size="sm" disabled={!session || session.state !== 'running'} onClick={() => void useDataChatStore.getState().cancel()}>
              {ai('dataChat.cancel')}
            </Button>
          </div>
        )}
        {session?.state === 'failed' && (
          <p data-ai-data-chat-note="failed" className="text-base text-ink-2">
            {ai(`dataChat.reason.${session.reason && REASONS.has(session.reason) ? session.reason : 'internal'}`)}
          </p>
        )}
        {session?.state === 'cancelled' && (
          <p data-ai-data-chat-note="cancelled" className="text-base text-ink-3">
            {ai('dataChat.cancelled')}
          </p>
        )}
        {error && (
          <p data-ai-data-chat-note="error" className="text-base text-ink-2">
            {ai(`dataChat.error.${SEND_ERRORS.has(error) ? error : 'other'}`)}
          </p>
        )}
        {exhausted && (
          <p data-ai-data-chat-note="exhausted" className="text-sm text-ink-3">
            {ai('dataChat.error.data_chat_rounds_exhausted')}
          </p>
        )}
        {/* 去处由 AI 判到这里时，紧跟在这一轮结果后面的那一句（`AiPanel` 给） */}
        {after}
      </div>
      <div
        data-ai-data-chat-privacy
        className="flex flex-col divide-y divide-border/60 rounded-md bg-surface-hover px-3 py-1 text-xs leading-relaxed text-ink-3"
      >
        {ai(connection === 'cli' ? 'dataChat.privacyCli' : connection === 'hosted' ? 'dataChat.privacyHosted' : 'dataChat.privacy')
          .split(/(?<=[。；])|(?<=[.;]\s)/)
          .filter(Boolean)
          .map((line, i) => (
            <span key={i} className="py-1">
              {line}
            </span>
          ))}
      </div>
    </section>
  )
}
