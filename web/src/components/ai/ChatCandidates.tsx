import { useEffect, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { CandidateStage } from '@/components/datastudio/CandidateStage'
import { useStageNotes } from '@/components/datastudio/useStageNotes'
import type { AiDataChatItem } from '@/lib/api'
import { confirmStateOf, ERROR_KINDS } from '@/lib/dataConfirm'
import { previewOf } from '@/lib/dataFigureAdapter'
import { sameTable } from '@/lib/dataFigure'
import { useDataChatStore } from '@/store/dataChatStore'
import { useDataFigureStore, type ConfirmKey } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'

type Handoff = Extract<AiDataChatItem, { kind: 'handoff' }>

/** 对话里只给明确的答案：「不确定」是没人答过时的默认，点它什么都不变（数据页右栏照样可选） */

/**
 * 助手对话里的备选卡片（ADR 0236 §三，用户 2026-12-09：「把结果的几个备选直接在对话框内用卡片的形式展示出来」，确认题选 B「也搬进对话里」）。
 *
 * **不是第二套出图**：这是 `dataFigureStore` 的一个视图——交接的表与列交给 `previewFromAssistant`（不开抽屉、不翻临时标签），
 * 预览 / 确认 / 新建都调数据页同一组动作（`selectPreview` / `setConfirm` / `draw`），「在数据页调整」翻出来的就是这一份。
 * 只有最近一次交接是活的（`chatKey` 等于自己、表还是这一份）；数据页换了文件、或更早的交接，退成静态摘要（`fallback`）。
 *
 * 确认题（误差线种类 / 是否重复测量）是**用户在这里点的**：点击直接进 `setConfirm`，与数据页右栏同一条路；对话 AI 的请求里永远没有这些答案。
 */
export function ChatCandidates({ item, chatKey, active, fallback }: { item: Handoff; chatKey: string; active: boolean; fallback: ReactNode }) {
  const { t } = useTranslation('ai')
  const ref = { path: item.file.path, sheet: item.file.sheet }
  const made = useDataChatStore((s) => s.made[chatKey] === true)
  const live = useDataFigureStore((s) => active && s.chatKey === chatKey && !s.group && sameTable(s.selected, ref))
  const phase = useDataFigureStore((s) => s.phase)
  const candidates = useDataFigureStore((s) => s.candidates)
  const thumbs = useDataFigureStore((s) => s.thumbs)
  const glyphGaps = useDataFigureStore((s) => s.glyphGaps)
  const drawingId = useDataFigureStore((s) => s.drawingId)
  const previewKey = useDataFigureStore((s) => s.previewKey)
  const session = useDataFigureStore((s) => s.session)
  const problem = useDataFigureStore((s) => s.problem)
  const answers = useDataFigureStore((s) => s.answers)
  const errorConfirmed = useDataFigureStore((s) => s.errorConfirmed)
  const designAsked = useDataFigureStore((s) => s.designAsked)
  const purpose = useDataFigureStore((s) => s.purpose)
  // 点的列没被照办（横轴没采用 / 纵轴只画了一部分 / 分组用了子集）：卡片上照样说，和数据页同一套句子
  const notes = useStageNotes()

  // 一次交接只出一次（同一个 key 再来是 no-op）；建好了就不再出
  useEffect(() => {
    if (made || !active) return
    useDataFigureStore.getState().previewFromAssistant(ref, item.picks, chatKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只认这一次交接
  }, [chatKey, made, active])

  if (made) {
    return (
      <div data-ai-data-chat-item="handoff" data-ai-data-chat-made className="rounded-lg border border-border bg-surface p-2.5 text-base">
        <p className="font-medium text-ink">{item.file.path}</p>
        <p className="text-ink-2">{t('dataChat.cards.made')}</p>
      </div>
    )
  }
  if (!live) return <>{fallback}</>

  const st = useDataFigureStore.getState
  const busy = drawingId != null
  const pending = phase === 'reading' || phase === 'loading' || phase === 'idle'
  const ready = phase === 'ready' && candidates.length > 0
  const shown = previewOf(candidates, thumbs, previewKey)
  const c = confirmStateOf(shown, answers, errorConfirmed, designAsked)
  const confirm = (key: ConfirmKey, v: string) => st().setConfirm(key, v)
  const create = async (id: string) => {
    // 新建出的图会被选中：右栏留在助手页（用户 2026-12-09 拍板），不按平常那样切到属性页。出图期间一直留着，打开之后再留一小会儿（选中是在图放上画布之后）
    const ui = useUiStore.getState()
    ui.holdAssistant(10 * 60_000)
    try {
      await st().draw(id)
    } finally {
      const s = st()
      // 画成了：数据页的状态回到空（`goEditor`），新图已在画布上打开
      const ok = !s.problem && s.session == null && s.phase === 'idle'
      if (ok) useDataChatStore.getState().markMade(chatKey)
      ui.holdAssistant(ok ? 5000 : 0)
    }
  }
  const option = (key: ConfirmKey, v: string) => (
    <Button key={v} data-chat-confirm-option={`${key}:${v}`} variant="secondary" size="sm" disabled={busy || phase === 'loading'} onClick={() => confirm(key, v)}>
      {t(key === 'design' && c.designTopic === 'pairing' ? `dataFigureV2.confirm.pairingOption.${v}` : `dataFigureV2.confirm.option.${v}`)}
    </Button>
  )

  const adjust = (
    <Button variant="ghost" size="sm" data-chat-cards-adjust className={cn('text-ink-2', ready ? '-mr-2.5' : '-ml-2.5 self-start')} disabled={busy} onClick={() => st().showChatDraft()}>
      {t('dataChat.cards.adjust')}
    </Button>
  )

  return (
    <div data-ai-data-chat-item="handoff" data-ai-data-chat-cards className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-2.5 text-base">
      <p className="min-w-0 text-sm text-ink-3" title={item.file.path}>
        <MiddleEllipsis text={item.file.sheet ? t('dataChat.fileSheet', { path: item.file.path, sheet: item.file.sheet }) : item.file.path} kind="path" title={false} />
      </p>
      {pending || ready ? (
        <CandidateStage
          compact
          purposeCode={purpose?.code ?? null}
          items={candidates}
          thumbs={thumbs}
          glyphGaps={glyphGaps}
          pending={pending}
          drawingId={drawingId}
          previewKey={previewKey}
          onPreview={(id) => st().selectPreview(id)}
          onCreate={(id) => void create(id)}
          onThumb={(id, ok) => session && st().thumbSettled(session, id, ok)}
          {...notes}
          footerEnd={adjust}
        />
      ) : (
        <p data-chat-cards-elsewhere={phase} className="text-ink-2">
          {t('dataChat.cards.elsewhere')}
        </p>
      )}
      {problem && (
        <p data-chat-cards-problem={problem.kind} className="text-ink-2">
          {t('dataChat.cards.problem')}
        </p>
      )}
      {ready && (c.pendingError || c.pendingDesign) && (
        <div data-chat-confirm role="group" aria-label={t('dataFigureV2.confirm.title')} className="flex flex-col gap-1.5 border-t border-border pt-2.5">
          <p className="type-caption text-ink-3">{t('dataFigureV2.confirm.title')}</p>
          {c.pendingError && !c.errorLocked && (
            <div data-chat-confirm-row="error" className="flex flex-col gap-1">
              <p className="text-sm text-ink-2">
                {t('dataChat.cards.now', { label: t('dataFigureV2.confirm.error'), value: t(`dataFigureV2.confirm.option.${c.errorNow}`) })}
              </p>
              <div className="flex flex-wrap gap-1.5">{ERROR_KINDS.map((v) => option('error', v))}</div>
            </div>
          )}
          {c.pendingDesign && (
            <div data-chat-confirm-row="design" className="flex flex-col gap-1">
              <p className="text-sm text-ink-2">
                {t('dataChat.cards.now', { label: t(`dataFigureV2.confirm.${c.designTopic}`), value: t('dataFigureV2.confirm.option.unsure') })}
              </p>
              <div className="flex flex-wrap gap-1.5">{c.designOptions.filter((v) => v !== 'unsure').map((v) => option('design', v))}</div>
            </div>
          )}
        </div>
      )}
      {!ready && adjust}
    </div>
  )
}
