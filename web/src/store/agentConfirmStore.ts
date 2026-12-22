import { create } from 'zustand'
import { ApiError, answerAiConfirm, fetchAiConfirm, renderAiConfirm, type AiConfirmCard } from '@/lib/api'
import { buildReviewRender } from '@/lib/reviewRender'
import { currentReviewLine } from '@/lib/reviewLine'
import { currentProjectId } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'

/**
 * 改图助手确认卡的前端状态（ADR 0248 §五）。事实以服务端的 GET 为准：`ai.confirm` 事件、刷新与重连都只是「再读一次」。
 * 分享卡的画面由本页按此刻的画布给出图描述、服务端出图冻结；点确认时再带一次描述，画布在这中间改过服务端就不发。
 */
export interface ConfirmEntry {
  card: AiConfirmCard
  project: string | null
  busy: boolean
  /** 点过 / 出过图、被拒：这张卡属于别的浏览器里发起的任务 */
  otherPage?: boolean
}

/** 卡收起之后原地留下的一行（`ai.confirm.<key>`）：为什么什么都没发生 */
export type ConfirmNotice = 'nothingSent' | 'nothingChanged' | 'canvasChanged' | 'previewFailed'

const noticeOf = (outcome: string | undefined, kind: string | undefined): ConfirmNotice | null => {
  if (outcome === 'timeout') return kind === 'env' ? 'nothingChanged' : 'nothingSent'
  if (outcome === 'changed') return 'canvasChanged'
  if (outcome === 'failed') return 'previewFailed'
  return null
}

interface State {
  cards: Record<string, ConfirmEntry>
  notices: Record<string, ConfirmNotice>
  refresh: (sid: string, project: string | null) => Promise<void>
  onHint: (sid: string, project: string | null, outcome?: string, kind?: string) => void
  refreshAll: () => void
  answer: (sid: string, yes: boolean) => Promise<void>
}

const rendering = new Set<string>()
/** 图在画布上但此刻出不了图描述（素材清单还没到）：隔一会儿再试，试够了按出图失败收卡 */
const attempts = new Map<string, number>()
/** 读卡可能乱序返回（重连与 `ai.confirm` 撞上）：每次读编号，比已落地那次旧的一律丢掉 */
let reads = 0
const applied = new Map<string, number>()
/** 答过的卡 → 答完时的读编号：在那之前发出的读晚到，不许把它放回来 */
const answered = new Map<string, number>()
export const RENDER_RETRY_MS = 1000
export const RENDER_RETRIES = 10

/** 卡上那张图在不在当前画布上 */
export const isOnCanvas = (objects: { id: string }[], card: AiConfirmCard) =>
  !card.figure || objects.some((o) => o.id === card.figure!.object_id)

/** 卡上那张图此刻的出图描述（与「分享审阅」同一份）；取不出给 null */
const renderFor = (card: AiConfirmCard) => (card.figure ? buildReviewRender(card.figure.object_id) : null)

const isOtherPage = (e: unknown) => e instanceof ApiError && e.body.code === 'ai_confirm_other_page'

export const useAgentConfirmStore = create<State>((set, get) => {
  const put = (sid: string, entry: ConfirmEntry | null) =>
    set((s) => {
      const cards = { ...s.cards }
      if (entry) cards[sid] = entry
      else delete cards[sid]
      return { cards }
    })
  const note = (sid: string, notice: ConfirmNotice | null) =>
    set((s) => {
      const notices = { ...s.notices }
      if (notice) notices[sid] = notice
      else delete notices[sid]
      return { notices }
    })
  const markOtherPage = (sid: string, cardId: string) => {
    const e = get().cards[sid]
    if (e?.card.id === cardId) put(sid, { ...e, busy: false, otherPage: true })
  }

  return {
    cards: {},
    notices: {},

    refresh: async (sid, project) => {
      let card: AiConfirmCard | null
      const read = ++reads
      try {
        card = (await fetchAiConfirm(sid, project)).card
      } catch {
        return
      }
      if (read < (applied.get(sid) ?? 0)) return
      applied.set(sid, read)
      if (!card || read <= (answered.get(card.id) ?? 0)) return put(sid, null)
      const prev = get().cards[sid]
      put(sid, { card, project, busy: false, otherPage: prev?.card.id === card.id && prev.otherPage })
      // 只在卡所属的项目正开着、图在当前画布上时交出图描述
      if (!card.needs_preview || project !== currentProjectId() || rendering.has(card.id)) return
      if (!isOnCanvas(useDocumentStore.getState().doc.objects, card)) return
      const render = renderFor(card)
      if (!render) {
        const n = (attempts.get(card.id) ?? 0) + 1
        attempts.set(card.id, n)
        if (n < RENDER_RETRIES) {
          setTimeout(() => void get().refresh(sid, project), RENDER_RETRY_MS)
          return
        }
      }
      rendering.add(card.id)
      try {
        const got = await renderAiConfirm(sid, project, { card_id: card.id, render: render ?? {}, line: currentReviewLine() })
        if (!got.ok) note(sid, 'previewFailed')
      } catch (e) {
        if (isOtherPage(e)) markOtherPage(sid, card.id)
        return
      } finally {
        rendering.delete(card.id)
      }
      await get().refresh(sid, project)
    },

    onHint: (sid, project, outcome, kind) => {
      const notice = noticeOf(outcome, kind)
      // 不带结局 = 新卡挂出来了：上一张留下的那行撤掉
      if (notice || !outcome) note(sid, notice)
      void get().refresh(sid, project)
    },

    refreshAll: () => {
      for (const [sid, e] of Object.entries(get().cards)) void get().refresh(sid, e.project)
    },

    answer: async (sid, yes) => {
      const entry = get().cards[sid]
      if (!entry || entry.busy) return
      const { card, project } = entry
      put(sid, { ...entry, busy: true })
      const render = yes && card.figure ? renderFor(card) : null
      try {
        const got = await answerAiConfirm(sid, project, {
          card_id: card.id,
          answer: yes ? 'yes' : 'no',
          ...(render ? { render } : {}),
        })
        answered.set(card.id, reads)
        if (get().cards[sid]?.card.id === card.id) put(sid, null)
        const notice = noticeOf(got.outcome, card.kind)
        if (notice) note(sid, notice)
      } catch (e) {
        if (isOtherPage(e)) markOtherPage(sid, card.id)
        await get().refresh(sid, project)
      }
    },
  }
})
