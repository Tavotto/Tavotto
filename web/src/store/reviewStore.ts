import { create } from 'zustand'
import {
  ApiError,
  deleteReviewRecord,
  dismissReview,
  fetchReviewCapability,
  fetchReviewChanged,
  fetchReviewFor,
  fetchReviewQuota,
  fetchReviewShare,
  fetchReviewShares,
  fetchReviewStatus,
  fetchReviewUnread,
  markReviewRead,
  refreshReview,
  reportReviewLine,
  replyReviewComment,
  resolveReviewComment,
  revokeReview,
  shareReview,
  updateReview,
  type ReviewComment,
  type ReviewFailureCode,
  type ReviewQuota,
  type ReviewRender,
  type ReviewShareDetail,
  type ReviewShareSummary,
  type ReviewStage,
  type ReviewTarget,
  type SourceDiffersPair,
  type ReviewUnread,
} from '@/lib/api'
import { i18n } from '@/i18n'
import { useScriptRunStore } from '@/store/scriptRunStore'
import { buildReviewRender } from '@/lib/reviewRender'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { sameTarget } from '@/lib/reviewTarget'
import { currentProjectId, onCurrentProjectChange } from '@/lib/session'

/**
 * 「外部审阅」的前端状态（ADR 0187）：能力镜像、当前 target 的分享记录（决定「审阅」页签出不出现）、分享弹窗、
 * 进度、剩余次数、意见详情与未读。**前端不碰远程**：生成 / 更新 / 停止 / 拉意见都是本机引擎做，这里只遥控；
 * 会引出远程请求的只有用户点的那几下与「审阅」页签开着时每 60 秒一次的 `refresh`。
 */
/** 额度用满的选择卡只有「今天新建用完」这一种（更新同一链接不限次数） */
export type ReviewPicker = 'new' | null
export interface ReviewFailure {
  code: ReviewFailureCode
  retryable: boolean
}

const POLL_MS = 350
const UNREAD_REFRESH_MS = 5 * 60 * 1000
export const TAB_REFRESH_MS = 60 * 1000

interface ReviewState {
  enabled: boolean
  target: ReviewTarget | null
  /** 新图的 target 正在解析：此时 `target` / `share` 一律是空的，弹窗显示加载态 */
  resolving: boolean
  /** 当前 target 的未删除分享记录；null = 没分享过（页签不出现） */
  share: ReviewShareSummary | null
  detail: ReviewShareDetail | null
  dialogOpen: boolean
  stage: ReviewStage
  failure: ReviewFailure | null
  /** 额度用满的选择卡：new = 今天新建用完；update = 这个链接今天更新用完 */
  picker: ReviewPicker
  quota: ReviewQuota
  /** 选择卡里「更新已有的链接」可选的本机未到期分享 */
  others: ReviewShareSummary[]
  /** 画布相对最新版本有没有新改动（弹窗打开时问引擎，决定「更新」那一行出不出现）；没问到 / 失败按 true（宁可多给更新入口） */
  changed: boolean
  unread: ReviewUnread
  /** 通知轨胶囊：用户 × 掉时的未读总数；未读数再增加才会重新出现 */
  capsuleDismissedAt: number
  selectedId: string | null
  /** 图文件与脚本当前的输出不一致：引擎没发，给用户选（按脚本当前输出 / 先运行脚本）；null = 没有这回事 */
  sourceDiffers: (SourceDiffersPair & { script_name: string }) | null
  /** 最近一次发起的是更新还是新建（失败重试用） */
  lastOp: { kind: 'new'; title: string; note: string } | { kind: 'update'; shareId: string; note: string; other?: ReviewTarget } | null

  loadCapability: () => Promise<void>
  setTarget: (t: ReviewTarget | null) => Promise<void>
  /** 切图后、新图的 target 还在解析（要问引擎 stem）：立刻作废旧 target / 分享，分享审阅在解析完成前不可用 */
  beginResolve: () => void
  reloadShare: () => Promise<void>
  /** 剩余次数 + 选择卡的候选；联网不通时数字是 null，界面就不显示 */
  loadQuota: () => Promise<void>
  loadChanged: () => Promise<void>
  /** 本地画布输入变了：先把 changed 置 true 并作废在途的 changed 查询（乐观作废，避免重查返回前画错） */
  invalidateChanged: () => void
  loadDetail: () => Promise<void>
  openDialog: () => void
  closeDialog: () => void
  create: (title: string, note: string, accept?: SourceDiffersPair) => Promise<void>
  update: (note?: string, accept?: SourceDiffersPair) => Promise<void>
  updateOther: (shareId: string, note?: string, accept?: SourceDiffersPair) => Promise<void>
  retry: (accept?: SourceDiffersPair) => Promise<void>
  /** 选择卡「按脚本当前输出」：同一次发起带着那一对摘要再来；「先运行脚本」：跑完再发起一次（不带确认，跑完两者就一致了） */
  useSourceScript: () => Promise<void>
  runSourceScript: () => Promise<void>
  /** 收起选择卡（不发） */
  dismissSourceDiffers: () => void
  revoke: () => Promise<void>
  removeRecord: () => Promise<void>
  select: (id: string | null) => void
  reply: (commentId: string, text: string) => Promise<boolean>
  setResolved: (commentId: string, resolved: boolean) => Promise<void>
  /** 「审阅」页签打开 / 每 60 秒：拉一次 feed，再读详情；打开那次顺带清未读 */
  refreshTab: (opts?: { markRead?: boolean }) => Promise<void>
  loadUnread: () => Promise<void>
  watch: () => () => void
  dismissCapsule: () => void
}

let genToken = 0
/** changed 查询的序号：切图 / 作废 / 新查询都会递增，旧查询的迟到结果不写回 */
let changedToken = 0
let targetToken = 0
let unreadTimer: number | undefined
/** 未读汇总按项目算（引擎只数在当前项目里分享的记录）：换项目时递增，旧项目的迟到结果不写回 */
let unreadToken = 0
/** 各项目「× 掉胶囊时的未读总数」：换回那个项目时照旧生效（× 之后只有该项目的未读再增加才重现） */
const dismissedByProject = new Map<string | null, number>()
/** 把界面语言对应的审阅线路报给引擎（ADR 0233；Agent / MCP 的新链接用）。纯本机，失败不打扰 */
const reportLine = async () => {
  try {
    await reportReviewLine()
  } catch {
    /* 报不上去只是 Agent 的新链接暂按上一次的线路发 */
  }
}
const sleep = (ms: number) => new Promise<void>((r) => window.setTimeout(r, ms))

export const useReviewStore = create<ReviewState>((set, get) => {
  const patchComment = (c: ReviewComment) =>
    set((s) =>
      s.detail
        ? { detail: { ...s.detail, comments: s.detail.comments.map((x) => (x.id === c.id ? c : x)) } }
        : {},
    )

  /** 发起一次生成 / 更新，然后盯 status 到终态（一次发起一个 token，关窗 / 换发起即作废旧的盯梢） */
  const run = async (start: (render: ReviewRender) => Promise<unknown>) => {
    const mine = ++genToken
    const render = buildReviewRender()
    if (!render) {
      // 画面取不出来（源文件不在等）：不发请求，按「画面没生成出来」说
      set({ stage: 'failed', failure: { code: 'render_failed', retryable: true }, picker: null })
      return
    }
    set({ stage: 'rendering', failure: null, picker: null, sourceDiffers: null })
    try {
      await start(render)
    } catch (e) {
      // 同步 422（`review_render_required` / `target_invalid`）= 这次的画面 / 对象不成立：按「画面没生成出来」说，可重试
      const code: ReviewFailureCode = e instanceof ApiError && e.status === 422 ? 'render_failed' : 'client_error'
      if (mine === genToken) set({ stage: 'failed', failure: { code, retryable: true } })
      return
    }
    for (;;) {
      await sleep(POLL_MS)
      if (mine !== genToken) return
      let st
      try {
        st = await fetchReviewStatus()
      } catch {
        set({ stage: 'failed', failure: { code: 'client_error', retryable: true } })
        return
      }
      if (mine !== genToken) return
      if (st.stage === 'done') {
        set({ stage: 'done', failure: null, changed: false })
        void dismissReview().catch(() => {})
        await get().reloadShare()
        void get().loadQuota()
        return
      }
      if (st.stage === 'failed') {
        const code = st.failure ?? 'client_error'
        void dismissReview().catch(() => {})
        if (code === 'quota_new_exhausted') {
          set({ stage: 'idle', failure: null, picker: 'new' })
          await get().loadQuota()
        } else if (code === 'source_differs' && st.source_differs) {
          // 不是失败：图文件与脚本当前的输出对不上，发什么要用户选
          set({ stage: 'idle', failure: null, sourceDiffers: st.source_differs })
        } else {
          set({ stage: 'failed', failure: { code, retryable: st.retryable } })
        }
        return
      }
      set({ stage: st.stage })
    }
  }

  return {
    enabled: false,
    target: null,
    resolving: false,
    share: null,
    detail: null,
    dialogOpen: false,
    stage: 'idle',
    failure: null,
    sourceDiffers: null,
    picker: null,
    quota: { new_left: null },
    others: [],
    changed: true,
    unread: { total: 0, latest: null },
    capsuleDismissedAt: 0,
    selectedId: null,
    lastOp: null,

    loadCapability: async () => {
      try {
        set({ enabled: (await fetchReviewCapability())?.enabled === true })
      } catch {
        set({ enabled: false })
      }
      if (get().enabled) {
        void get().loadUnread()
        void reportLine()
      }
    },

    beginResolve: () => {
      targetToken++
      genToken++
      changedToken++
      set({ target: null, resolving: true, share: null, detail: null, selectedId: null, picker: null, failure: null, stage: 'idle', changed: true })
    },

    setTarget: async (t) => {
      if (get().resolving) set({ resolving: false })
      if (sameTarget(t, get().target)) return
      const mine = ++targetToken
      changedToken++
      set({ target: t, share: null, detail: null, selectedId: null, picker: null, failure: null, stage: 'idle' })
      genToken++
      if (!t || !get().enabled) return
      try {
        const r = await fetchReviewFor(t)
        if (mine === targetToken) set({ share: r.share ?? null })
      } catch {
        /* 问不到就当没有：页签不出现，不报错 */
      }
    },

    reloadShare: async () => {
      const t = get().target
      if (!t || !get().enabled) return
      const mine = targetToken
      try {
        const r = await fetchReviewFor(t)
        if (mine === targetToken) set({ share: r.share ?? null })
      } catch {
        /* 同上 */
      }
    },

    loadQuota: async () => {
      try {
        set({ quota: (await fetchReviewQuota()) ?? { new_left: null } })
      } catch {
        set({ quota: { new_left: null } })
      }
      try {
        const all = (await fetchReviewShares())?.shares ?? []
        set({ others: all.filter((x) => !x.revoked && !x.expired) })
      } catch {
        set({ others: [] })
      }
    },

    loadChanged: async () => {
      const id = get().share?.share_id
      const render = buildReviewRender()
      const mine = ++changedToken
      if (!id || !render) return set({ changed: true })
      // 只在序号、分享都还是发起时的那一个才写回：A 的迟到结果不能盖掉 B 的
      const apply = (v: boolean) => {
        if (mine === changedToken && get().share?.share_id === id) set({ changed: v })
      }
      try {
        const r = await fetchReviewChanged(id, render)
        apply(r?.changed !== false)
      } catch {
        apply(true)
      }
    },

    invalidateChanged: () => {
      changedToken++
      set({ changed: true })
    },

    loadDetail: async () => {
      const id = get().share?.share_id
      if (!id) return set({ detail: null })
      const mine = targetToken
      try {
        const d = await fetchReviewShare(id)
        if (d && mine === targetToken && get().share?.share_id === id) set({ detail: d })
      } catch {
        /* 留着上一份 */
      }
    },

    openDialog: () => {
      set({ dialogOpen: true, picker: null, failure: null, stage: 'idle' })
      void get().loadQuota()
      void get().loadChanged()
    },
    closeDialog: () => {
      const { stage } = get()
      if (stage === 'rendering' || stage === 'uploading') return // 进行中不许随手关
      genToken++
      void dismissReview().catch(() => {})
      set({ dialogOpen: false, stage: 'idle', failure: null, picker: null, sourceDiffers: null })
    },

    create: async (title, note, accept) => {
      const t = get().target
      if (!t) return
      set({ lastOp: { kind: 'new', title, note } })
      await run((render) => (accept ? shareReview(t, title, note, render, accept) : shareReview(t, title, note, render)))
    },
    update: async (note, accept) => {
      const id = get().share?.share_id
      if (!id) return
      set({ lastOp: { kind: 'update', shareId: id, note: note ?? '' } })
      await run((render) => (accept ? updateReview(id, note, render, undefined, accept) : updateReview(id, note, render)))
    },
    updateOther: async (shareId, note, accept) => {
      const t = get().target
      set({ lastOp: { kind: 'update', shareId, note: note ?? '', other: t ?? undefined } })
      await run((render) => (accept ? updateReview(shareId, note, render, t ?? undefined, accept) : updateReview(shareId, note, render, t ?? undefined)))
    },
    retry: async (accept) => {
      const op = get().lastOp
      if (!op) return
      if (op.kind === 'new') await get().create(op.title, op.note, accept)
      else if (op.other) await get().updateOther(op.shareId, op.note, accept)
      else await get().update(op.note, accept)
    },
    useSourceScript: async () => {
      const d = get().sourceDiffers
      if (!d) return
      await get().retry({ file: d.file, script: d.script })
    },
    runSourceScript: async () => {
      const d = get().sourceDiffers
      if (!d) return
      // 发起时记下「这一次」：脚本跑的时候用户可能关了对话框、换了图或换了项目；`retry()` 读的是当前 store，
      // 不核对就会把另一张图 / 另一个项目的内容未经确认上传（`genToken` 在关窗 / 换目标 / 换发起时都会前进）
      const token = genToken
      const guard = captureProjectEpoch()
      // 复用现有的重新运行入口；成败都再发起一次——跑失败时图文件没变，会回到这张选择卡，不会卡住
      await useScriptRunStore.getState().run(d.script_name).catch(() => undefined)
      if (token !== genToken || !guard.still() || get().sourceDiffers !== d) return
      await get().retry()
    },
    dismissSourceDiffers: () => set({ sourceDiffers: null }),

    revoke: async () => {
      const id = get().share?.share_id
      if (!id) return
      try {
        const r = await revokeReview(id)
        if (r.ok === false) {
          set({ stage: 'failed', failure: { code: r.failure ?? 'client_error', retryable: true } })
          return
        }
      } catch {
        set({ stage: 'failed', failure: { code: 'client_error', retryable: true } })
        return
      }
      await get().reloadShare()
      set({ dialogOpen: false })
    },

    removeRecord: async () => {
      const id = get().share?.share_id
      if (!id) return
      try {
        await deleteReviewRecord(id)
      } catch {
        return
      }
      set({ share: null, detail: null, selectedId: null })
      void get().loadUnread()
    },

    select: (id) => set({ selectedId: id }),

    reply: async (commentId, text) => {
      const id = get().share?.share_id
      if (!id || !text.trim()) return false
      try {
        const r = await replyReviewComment(id, commentId, text.trim())
        if (r.ok) patchComment(r.comment)
        return !!r.ok
      } catch {
        return false
      }
    },
    setResolved: async (commentId, resolved) => {
      const id = get().share?.share_id
      if (!id) return
      try {
        const r = await resolveReviewComment(id, commentId, resolved)
        if (r.ok) {
          patchComment(r.comment)
          void get().reloadShare()
        }
      } catch {
        /* 没成就保持原样 */
      }
    },

    refreshTab: async (opts) => {
      const id = get().share?.share_id
      if (!id) return
      if (opts?.markRead) void markReviewRead(id).catch(() => {})
      if (get().share && !get().share!.revoked && !get().share!.expired) await refreshReview(id).catch(() => null)
      await get().reloadShare()
      await get().loadDetail()
      void get().loadChanged()
      void get().loadUnread()
    },

    loadUnread: async () => {
      if (!get().enabled) return
      const token = unreadToken
      const pj = currentProjectId()
      try {
        const unread = await fetchReviewUnread()
        if (token !== unreadToken || pj !== currentProjectId()) return
        set({ unread })
      } catch {
        /* 本机读不到就不动 */
      }
    },

    watch: () => {
      window.clearInterval(unreadTimer)
      unreadTimer = window.setInterval(() => void get().loadUnread(), UNREAD_REFRESH_MS)
      // 换项目：上一个项目的未读与「× 掉时的总数」一起清掉（不带进新项目），再按新项目重读
      let pjNow = currentProjectId()
      const stopProject = onCurrentProjectChange((next) => {
        if (next === pjNow) return
        dismissedByProject.set(pjNow, get().capsuleDismissedAt)
        pjNow = next
        unreadToken++
        set({ unread: { total: 0, latest: null }, capsuleDismissedAt: dismissedByProject.get(next) ?? 0 })
        void get().loadUnread()
      })
      // 换界面语言：线路跟着变，再报一次（只在审阅可用时）
      const onLanguage = () => {
        if (get().enabled) void reportLine()
      }
      i18n.on('languageChanged', onLanguage)
      return () => {
        window.clearInterval(unreadTimer)
        stopProject()
        i18n.off('languageChanged', onLanguage)
      }
    },

    dismissCapsule: () => set((s) => ({ capsuleDismissedAt: s.unread.total })),
  }
})
