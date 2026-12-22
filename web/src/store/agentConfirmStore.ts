import { create } from 'zustand'
import { msg } from '@/i18n'
import { ApiError, answerAiConfirm, fetchAiConfirm, renderAiConfirm, type AiConfirmCard } from '@/lib/api'
import { buildReviewRender } from '@/lib/reviewRender'
import { currentReviewLine } from '@/lib/reviewLine'
import { currentProjectId } from '@/lib/session'
import { useUiStore } from '@/store/uiStore'

/**
 * 改图助手确认卡的前端状态（ADR 0248 §五）。事实以服务端的 GET 为准：`ai.confirm` 事件、刷新与重连都只是「再读一次」。
 * 分享卡的画面由本页按此刻的画布给出图描述、服务端出图冻结；点确认时再带一次描述，画布在这中间改过服务端就不发。
 */
export interface ConfirmEntry {
  card: AiConfirmCard
  project: string | null
  busy: boolean
}

interface State {
  cards: Record<string, ConfirmEntry>
  /** 没等到确认的那一张：往外发送的 / 改环境变量的 */
  expired: Record<string, 'send' | 'env'>
  refresh: (sid: string, project: string | null) => Promise<void>
  onHint: (sid: string, project: string | null, outcome?: string, kind?: string) => void
  refreshAll: () => void
  answer: (sid: string, yes: boolean) => Promise<void>
}

const rendering = new Set<string>()

/** 卡上那张图此刻的出图描述（与「分享审阅」同一份）；图不在当前画布上给 null */
const renderFor = (card: AiConfirmCard) => (card.figure ? buildReviewRender(card.figure.object_id) : null)

const otherPage = (e: unknown) => {
  if (e instanceof ApiError && e.body.code === 'ai_confirm_other_page') {
    useUiStore.getState().setStatus(msg('confirm.otherPage', undefined, 'ai'), 'error')
  }
}

export const useAgentConfirmStore = create<State>((set, get) => {
  const put = (sid: string, entry: ConfirmEntry | null) =>
    set((s) => {
      const cards = { ...s.cards }
      if (entry) cards[sid] = entry
      else delete cards[sid]
      return { cards }
    })

  return {
    cards: {},
    expired: {},

    refresh: async (sid, project) => {
      let card: AiConfirmCard | null
      try {
        card = (await fetchAiConfirm(sid, project)).card
      } catch {
        return
      }
      if (!card) return put(sid, null)
      put(sid, { card, project, busy: false })
      // 只在卡所属的项目正开着时交出图描述：别的项目的画布不是这张图
      if (!card.needs_preview || project !== currentProjectId() || rendering.has(card.id)) return
      const render = renderFor(card)
      if (!render) return
      rendering.add(card.id)
      try {
        await renderAiConfirm(sid, project, { card_id: card.id, render, line: currentReviewLine() })
      } catch (e) {
        otherPage(e)
        return
      } finally {
        rendering.delete(card.id)
      }
      await get().refresh(sid, project)
    },

    onHint: (sid, project, outcome, kind) => {
      if (outcome === 'timeout') {
        set((s) => ({ expired: { ...s.expired, [sid]: kind === 'env' ? 'env' : 'send' } }))
      } else if (!outcome) {
        set((s) => {
          const expired = { ...s.expired }
          delete expired[sid]
          return { expired }
        })
      }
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
        await answerAiConfirm(sid, project, {
          card_id: card.id,
          answer: yes ? 'yes' : 'no',
          ...(render ? { render } : {}),
        })
        put(sid, null)
      } catch (e) {
        otherPage(e)
        await get().refresh(sid, project)
      }
    },
  }
})
