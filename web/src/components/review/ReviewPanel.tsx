import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { ReviewComment, ReviewShareDetail } from '@/lib/api'
import { reviewSnapshotUrl } from '@/lib/api'
import { reviewRenderSignature } from '@/lib/reviewRender'
import { manifestsPending } from '@/lib/reviewGids'
import { requestRender } from '@/store/renderScheduler'
import { useDocumentStore } from '@/store/documentStore'
import { useRenderStore } from '@/store/renderStore'
import { shareLive } from '@/lib/reviewPlacement'
import { cn } from '@/lib/utils'
import { startActiveInterval } from '@/lib/activeInterval'
import { TAB_REFRESH_MS, useReviewStore } from '@/store/reviewStore'
import { Button } from '../ui/Button'
import { EmptyLine } from '../ui/EmptyLine'
import { IconSlot } from '../ui/Icon'
import { TextInput } from '../ui/Input'
import { Segmented } from '../ui/Segmented'
import { scrollFadeStyle, useScrollFade } from '../ui/scrollFade'
import { ChangePlanPill } from '../changePlan/ChangePlanPill'
import { ReplyDraftBox } from '../changePlan/ReplyDraftBox'
import { retryResolveSync, useResolveFailedKey } from '../changePlan/reviewSync'
import { useReviewPill } from '../changePlan/useReviewPill'
import { ReviewMark } from './ReviewMark'
import { commentWhen, rs } from './reviewText'
import { useReviewPlacements, type PlacedComment } from './useReviewPlacements'

type Filter = 'all' | 'open'

/** 「原位置已变化」那一行：该版本的快照缩略图 + 原位置的圆点 + 一行灰字 */
function MovedNote({ shareId, c }: { shareId: string; c: ReviewComment }) {
  const [failed, setFailed] = useState(false)
  const box = c.anchor.kind === 'overall' ? null : c.anchor.box
  return (
    <div className="flex items-center gap-1.5" data-review-moved>
      {box && !failed && (
        <span className="relative h-5 w-7 shrink-0 overflow-hidden rounded-sm bg-surface-hover">
          <img
            src={reviewSnapshotUrl(shareId, c.v)}
            alt=""
            draggable={false}
            className="size-full object-contain"
            onError={() => setFailed(true)}
          />
          <span
            aria-hidden
            className="absolute size-1 -translate-x-1/2 -translate-y-1/2 rounded-full bg-sel"
            style={{ left: `${(box[0] + box[2] / 2) * 100}%`, top: `${(box[1] + box[3] / 2) * 100}%` }}
          />
        </span>
      )}
      <span className="text-xs text-ink-3">{rs('comment.moved')}</span>
    </div>
  )
}

/** 文字动作（回复 / 标记已处理）：一行灰字，不是按钮胶囊（条间只有细线，没有卡片底） */
const actionClass =
  'rounded-sm text-xs text-ink-3 outline-none transition-colors duration-fast hover:text-ink focus-visible:focus-ring'

/** 左侧序号小圆（样式在 `ReviewMark`，助手里的审阅意见卡共用） */
function Mark({ p, selected }: { p: PlacedComment; selected: boolean }) {
  return (
    <IconSlot>
      <ReviewMark n={p.n} overall={p.placement === 'overall'} resolved={p.comment.resolved} selected={selected} />
    </IconSlot>
  )
}

function CommentCard({ p, detail, live }: { p: PlacedComment; detail: ReviewShareDetail; live: boolean }) {
  const c = p.comment
  const selected = useReviewStore((s) => s.selectedId === c.id)
  const store = useReviewStore.getState
  const [replying, setReplying] = useState(false)
  const [text, setText] = useState('')
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (selected) ref.current?.scrollIntoView?.({ block: 'nearest' })
  }, [selected])
  const send = async () => {
    if (await store().reply(c.id, text)) {
      setText('')
      setReplying(false)
    }
  }
  // 非当前版本才标「V1 ·」
  const when = `${c.v !== detail.latest_version ? `${rs('comment.version', { v: c.v })} · ` : ''}${commentWhen(c.created_at)}`
  return (
    <div
      ref={ref}
      data-review-comment={c.id}
      data-review-selected={selected || undefined}
      data-review-resolved={c.resolved || undefined}
      // 条间只有细线；选中 = selected 浅灰圆角底（无边框、无竖条）。动作只在悬停 / 焦点 / 选中时出现在首行右侧
      className={cn('group flex gap-2 px-3 py-2 text-sm', selected ? 'm-1 rounded-lg bg-selected' : 'border-b border-border')}
      onClick={() => store().select(c.id)}
    >
      <Mark p={p} selected={selected} />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex items-center gap-1.5">
          <b className="min-w-0 truncate text-xs font-medium text-ink">{c.author}</b>
          <span className="shrink-0 text-xs tabular-nums text-ink-3">{when}</span>
          {live && (
            <span
              className={cn(
                'ml-auto flex shrink-0 items-center gap-2 transition-opacity duration-fast',
                selected ? 'opacity-100' : 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100',
              )}
              onClick={(e) => e.stopPropagation()}
            >
              {!replying && (
                <button type="button" className={actionClass} onClick={() => setReplying(true)} data-review-reply-open>
                  {rs('comment.reply')}
                </button>
              )}
              <button type="button" className={actionClass} onClick={() => void store().setResolved(c.id, !c.resolved)} data-review-resolve>
                {c.resolved ? rs('comment.reopen') : rs('comment.resolve')}
              </button>
            </span>
          )}
        </div>
        {p.placement === 'moved' && <MovedNote shareId={detail.share_id} c={c} />}
        <p className={cn('whitespace-pre-wrap break-words', c.resolved ? 'text-ink-3' : 'text-ink')}>{c.text}</p>
        {c.replies.map((r) => (
          <p key={r.id} className="whitespace-pre-wrap break-words border-l border-border pl-2 text-ink-2" data-review-reply={r.from}>
            <b className="mr-1 font-medium text-ink">{r.from === 'owner' ? rs('comment.owner') : r.author}</b>
            {r.text}
          </p>
        ))}
        {live && c.resolved && <ReplyDraftBox commentId={c.id} />}
        {live && replying && (
          <form
            className="flex items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault()
              void send()
            }}
          >
            <TextInput
              autoFocus
              value={text}
              maxLength={500}
              placeholder={rs('comment.replyPlaceholder')}
              aria-label={rs('comment.reply')}
              onChange={(e) => setText(e.target.value)}
              data-review-reply-input
            />
            <Button type="submit" variant="secondary" size="md" disabled={!text.trim()}>
              {rs('comment.send')}
            </Button>
          </form>
        )}
      </div>
    </div>
  )
}

/**
 * 右栏「审阅」页签（ADR 0187 §八）：只有这张图 / 这份排版创建过分享才出现。顶部一行灰字（版本 · 失效日）+ 复制链接，
 * 分段「全部 / 未处理」，意见列表。**不显示结论条**（维护者裁决）。页签开着时每 60 秒让引擎拉一次；打开那次读一遍并清未读。
 * 已停止 / 已过期：页签仍在，一行灰字说明，意见副本照看，可「删除这份记录」。
 */
export function ReviewPanel() {
  useTranslation('dialogs')
  const share = useReviewStore((s) => s.share)
  const detail = useReviewStore((s) => s.detail)
  const selectedId = useReviewStore((s) => s.selectedId)
  const [filter, setFilter] = useState<Filter>('all')
  const placed = useReviewPlacements()
  const objects = useDocumentStore((s) => s.doc.objects)
  const byKey = useRenderStore((s) => s.byKey)
  const latestKeys = useRenderStore((s) => s.latest)
  const hasElementComments = !!detail?.comments.some((c) => c.anchor.kind === 'element')
  // 元素意见要对着元素表才认得出元素还在不在：表没到的面板请求一次渲染（与画布上别处读 manifest 的同一条调度）
  useEffect(() => {
    if (!hasElementComments) return
    for (const p of manifestsPending(objects, { byKey, latest: latestKeys })) requestRender(p, false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasElementComments, objects])
  const shareId = share?.share_id
  const listRef = useRef<HTMLDivElement>(null)
  const { fade } = useScrollFade(listRef, 'y')
  const pill = useReviewPill(placed)
  const resolveFailedKey = useResolveFailedKey()

  // 区域意见的坐标只在画布与最新版一致时才画：页签开着时，画布每改一下（停手 0.8 秒后）问引擎一次（本机比对、不联网）
  // 判据是「会影响 render 的全部输入」的签名（页面尺寸、留白、对象……都算），不是只看对象数组；
  // 一旦签名变了先乐观作废（changed=true，区域圆点立刻消失），重查返回 false 才恢复
  const doc = useDocumentStore((s) => s.doc)
  const lastSig = useRef<string | null>(null)
  useEffect(() => {
    if (!shareId) return
    const sig = reviewRenderSignature()
    const first = lastSig.current === null
    lastSig.current = sig
    if (!first) useReviewStore.getState().invalidateChanged()
    const t = window.setTimeout(() => void useReviewStore.getState().loadChanged(), first ? 0 : 800)
    return () => window.clearTimeout(t)
  }, [shareId, doc])

  useEffect(() => {
    if (!shareId) return
    void useReviewStore.getState().refreshTab({ markRead: true })
    // 每次刷新都问一次远程：窗口没人用时停，回来立刻补一次
    return startActiveInterval(() => void useReviewStore.getState().refreshTab(), TAB_REFRESH_MS)
  }, [shareId])

  if (!share) return null
  const live = shareLive(share)
  const open = placed.filter((p) => !p.comment.resolved)
  const shown = filter === 'open' ? open : placed
  const note = rs(share.revoked ? 'tab.revoked' : 'tab.expired')

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-review-panel data-review-selected-id={selectedId ?? undefined}>
      {!live && (
        <div className="flex shrink-0 items-center gap-2 px-3 py-2">
          <span className="min-w-0 flex-1 truncate text-xs text-ink-3" title={note} data-review-note-line>
            {note}
          </span>
          <Button variant="ghost" size="sm" onClick={() => void useReviewStore.getState().removeRecord()} data-review-delete>
            {rs('tab.deleteRecord')}
          </Button>
        </div>
      )}
      <div className="shrink-0 px-3 py-2">
        <Segmented<Filter>
          value={filter}
          onChange={setFilter}
          ariaLabel={rs('tab.filterLabel')}
          items={[
            { value: 'all', label: rs('tab.all', { n: placed.length }) },
            { value: 'open', label: rs('tab.open', { n: open.length }) },
          ]}
        />
      </div>
      {resolveFailedKey && (
        <div className="flex shrink-0 items-center gap-2 px-3 pb-2" data-change-plan-resolve-failed>
          <span className="min-w-0 flex-1 truncate text-xs text-ink-3">{rs('changePlan.resolveFailed')}</span>
          <button type="button" className={actionClass} onClick={() => retryResolveSync(resolveFailedKey)} data-change-plan-resolve-retry>
            {rs('changePlan.resolveRetry')}
          </button>
        </div>
      )}
      <div className="relative min-h-0 flex-1 border-t border-border">
        <div
          ref={listRef}
          data-review-list
          className={cn('size-full overflow-y-auto', pill && 'pb-16')}
          style={pill ? scrollFadeStyle({ start: false, end: fade.end }, 'y', 40) : undefined}
        >
          {detail && shown.length > 0 ? (
            shown.map((p) => <CommentCard key={p.comment.id} p={p} detail={detail} live={live} />)
          ) : (
            <EmptyLine data-review-empty>{rs(filter === 'open' && placed.length > 0 ? 'tab.emptyOpen' : 'tab.empty')}</EmptyLine>
          )}
        </div>
        {pill && (
          <>
            {/* 面板底色 → 透明的渐隐托底：列表滚到胶囊后面时不与胶囊打架 */}
            <div aria-hidden className="pointer-events-none absolute inset-x-0 bottom-0 h-20 bg-linear-to-t from-surface to-transparent" />
            <div data-review-floating className="pointer-events-none absolute inset-x-0 bottom-3 z-sticky flex justify-center">
              <div className="pointer-events-auto">
                <ChangePlanPill pill={pill} />
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
