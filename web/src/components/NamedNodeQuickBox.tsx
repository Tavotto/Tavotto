import { useEffect, useId, useRef, useState, type MutableRefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { TextInput } from '@/components/ui/Input'
import { focusOrigin } from '@/components/ui/focusOrigin'
import { VERSION_NAME_MAX, backendErrorText } from '@/lib/api'
import { saveNamedNode } from '@/lib/timelineCheckpoint'
import { afterAwait, timelineCtxKey } from '@/lib/timelineContext'
import { useInFlight } from '@/hooks/useInFlight'
import { useDocumentStore } from '@/store/documentStore'
import { useKeepVersionAnchor, useQuickNameDraft } from '@/store/keepVersionAnchor'
import { useTimelineStore } from '@/store/timelineStore'

/**
 * 「保留当前版本」的命名框（ADR 0101 修订，2026-10-01；界面精简提案第 9 条，2026-12-15）。
 *
 * 落点有两处，内容是同一份 `QuickNameBody`：
 *   - 顶栏有「保留版本」按钮（`KeepVersionButton`，宽窗口）时，框是它的 Popover，紧贴按钮下沿弹出；
 *   - 按钮收起（窄窗口 / 没有顶栏）时退回这里：浮在工作面板顶部居中（挂在 `[data-work-panel]` 内部）。
 * 两处都**不打开时间线抽屉**。回车保存、Esc / 点外面关闭；成功后关闭（`saveNamedNode` 自带状态条提示），
 * 失败（命名节点超上限的 409）那句话留在框里、名字不丢。开关是 `timelineStore.namingOpen`。
 *
 * 失败那句话与草稿都记在所属上下文（项目代际 + 排版 id）名下：A 排版里存失败 / 敲了一半的
 * 名字，不挂到换上来的 B 下面（Codex #679 同形状扫查，与时间线抽屉同一套记账）。
 */
export function NamedNodeQuickBox() {
  const open = useTimelineStore((s) => s.namingOpen)
  const anchored = useKeepVersionAnchor((s) => s.anchored)
  return open && !anchored ? <QuickBox /> : null
}

export const closeQuickName = () => useTimelineStore.getState().setNamingOpen(false)

/** 标题 + 名字框 + 「保留」。`busyRef` 由外层读：在途时（名字还没落盘）外层不许把框关掉 */
export function QuickNameBody({ busyRef, headingId }: { busyRef: MutableRefObject<boolean>; headingId: string }) {
  const { t } = useTranslation('dialogs')
  const gen = useTimelineStore((s) => s.gen)
  const docId = useDocumentStore((s) => s.documentId)
  const ctx = timelineCtxKey(gen, docId)
  // 草稿 / 失败 / 在途在组件外（`useQuickNameDraft`）：按钮 Popover 与浮动框之间换锚点时不丢
  const draft = useQuickNameDraft((s) => s.draft)
  const name = draft?.ctx === ctx ? draft.text : ''
  const failure = useQuickNameDraft((s) => s.failure)
  const error = failure?.ctx === ctx ? failure.text : null
  const busy = useQuickNameDraft((s) => s.busyCtx) === ctx
  const setDraft = (draft: { ctx: string; text: string }) => useQuickNameDraft.setState({ draft })
  const setFailure = (failure: { ctx: string; text: string }) => useQuickNameDraft.setState({ failure })
  const setBusyCtx = (f: (c: string | null) => string | null) =>
    useQuickNameDraft.setState((s) => ({ busyCtx: f(s.busyCtx) }))
  const submitOnce = useInFlight()
  busyRef.current = busy

  const save = async () => {
    if (!name.trim() || busy) return
    const at = ctx
    // 在途时回车 / 再点一次都不再发（`useInFlight`：与时间线抽屉同一份）
    await submitOnce(at, async () => {
      const after = afterAwait(at)
      setBusyCtx(() => at)
      try {
        await saveNamedNode(name)
        // 换走之后才回来的，不关 B 里开着的小框
        after(() => closeQuickName())
      } catch (e) {
        // 旧上下文的失败不碰错误槽：槽只有一个，写进来会顶掉 B 自己的错误
        after(() => setFailure({ ctx: at, text: backendErrorText(e) }))
      } finally {
        setBusyCtx((c) => (c === at ? null : c))
      }
    })
  }

  return (
    <>
      {/* 标题：说出这是在做什么（读屏只念得出按钮不够） */}
      <p id={headingId} className="type-title mb-2 text-ink">
        {t('versions.quickNameTitle')}
      </p>
      <form
        className="flex flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <div className="flex gap-1.5">
          <TextInput
            autoFocus
            value={name}
            aria-label={t('versions.versionName')}
            placeholder={t('versions.quickNamePlaceholder')}
            data-timeline-quick-name-input
            maxLength={VERSION_NAME_MAX}
            onChange={(e) => setDraft({ ctx, text: e.target.value })}
            className="min-w-0 flex-1"
          />
          <Button type="submit" variant="primary" size="sm" loading={busy} disabled={!name.trim()} data-timeline-quick-name-save>
            {t('versions.quickSave')}
          </Button>
        </div>
        {error && (
          <p role="alert" className="text-xs leading-relaxed text-danger">
            {error}
          </p>
        )}
      </form>
    </>
  )
}

function QuickBox() {
  const boxRef = useRef<HTMLDivElement>(null)
  const busyRef = useRef(false)
  const close = closeQuickName
  const headingId = useId()
  // 从排版菜单点出来的（窄窗口）：锚到菜单触发按钮下沿（`data-document-menu`），弹层跟着实际触发点；
  // 其余（⌘S / ⌥⌘S / 命令面板）仍是工作面板顶部居中。位置只在打开那一刻量一次
  const [menuRect] = useState(() => {
    if (!useKeepVersionAnchor.getState().fromMenu) return null
    return document.querySelector('[data-document-menu]')?.getBoundingClientRect() ?? null
  })
  useEffect(() => () => useKeepVersionAnchor.getState().setFromMenu(false), [])

  // 关闭（Esc / 点外面 / 保存成功）后把焦点还给打开前的元素，键盘用户不落到 body。
  // 这是没有触发器时的退路（按钮收起）：`ui/Popover` 必须有触发器、焦点还给触发器；`ui/Dialog` 是模态，
  // 盖住画布不合适。所以在这里记下打开前的 activeElement。
  // render 阶段读：此刻 `autoFocus` 还没发生。从命令面板打开时焦点还在正在退场的面板输入框里——
  // `focusOrigin()` 认出来、记面板自己的打开者（Codex #833），关掉小框时还给它
  const prevFocus = useRef<Element | null | undefined>(undefined)
  if (prevFocus.current === undefined) prevFocus.current = focusOrigin()
  useEffect(
    () => () => {
      const el = prevFocus.current
      if (el instanceof HTMLElement && el.isConnected) el.focus()
    },
    [],
  )

  // 点外面关闭（在途时不关：名字还没落盘）
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      if (busyRef.current) return
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) close()
    }
    document.addEventListener('pointerdown', onDown, true)
    return () => document.removeEventListener('pointerdown', onDown, true)
  }, [])

  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-labelledby={headingId}
      data-timeline-quick-name
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !busyRef.current) {
          e.stopPropagation()
          close()
        }
      }}
      // 焦点离开小框（Tab 出去 / 点了别处的控件）就关，与点外面同一条规则（2026-10-07 设计审计 §10.1）；
      // 在途时不关：名字还没落盘
      onBlur={(e) => {
        if (busyRef.current) return
        const next = e.relatedTarget as Node | null
        if (next && boxRef.current?.contains(next)) return
        if (!next) return // 焦点去了 body（窗口失焦 / 点在空白）：点外面那条已经管了
        close()
      }}
      // 多行浮动面板 = 圆角 12（浮动外观三档）
      style={menuRect ? { left: Math.max(8, Math.min(menuRect.left, window.innerWidth - 368)), top: menuRect.bottom + 4 } : undefined}
      className={
        menuRect
          ? 'fixed z-overlay w-[360px] max-w-[92vw] rounded-lg bg-surface p-3 shadow-pop'
          : 'absolute left-1/2 top-12 z-overlay w-[360px] max-w-[92vw] -translate-x-1/2 rounded-lg bg-surface p-3 shadow-pop'
      }
    >
      <QuickNameBody busyRef={busyRef} headingId={headingId} />
    </div>
  )
}
