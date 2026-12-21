import { AttachmentBubble } from '@/components/ai/AttachCards'
import type { PlanEntry } from '@/store/changePlanStore'
import { useLayoutArrangeStore } from '@/store/layoutArrangeStore'

/**
 * 助手里用户一侧的那条指令（改图助手先出修改方案卡时，这一轮没有会话，用户的原话由这个气泡承担）：
 * 右对齐、底与会话里的用户气泡（`Transcript.UserBubble`）同一档。没有「重新发送」之类的操作——失败 / 不满意走卡片自己的下一步。
 */
export function AssistantNoteBubble({ entry }: { entry: PlanEntry }) {
  // 画布级请求扇出来的卡：气泡是用户在整张画布上说的原话（`instruction` 是发给这张图的那条改写）
  const text = entry.request.canvasInstruction ?? entry.instruction
  // 画布回合（LayoutArrangeTurn）还在对话里时那句话它已画过一次，这里不重复
  const turnShown = useLayoutArrangeStore((s) => !!entry.request.canvasInstruction && s.order.some((k) => s.turns[k]?.fanned && s.turns[k]?.instruction === entry.request.canvasInstruction))
  if (!text || turnShown) return null
  return (
    <div data-change-plan-user className="flex flex-col items-end">
      <div className="flex max-w-[85%] flex-col items-end rounded-lg bg-surface-hover px-3 py-2">
        <p className="type-reading line-clamp-3 self-stretch select-text whitespace-pre-wrap break-words">{text}</p>
      </div>
      {/* 参考图是第二个气泡（与直写那条路的对话同一个组件）：在卡片外面，不撑大方案卡；只在本页发起的那一轮有缩略图 */}
      {entry.request.refViews?.length ? (
        <div className="mt-1 flex w-full flex-col items-end">
          <AttachmentBubble views={entry.request.refViews} />
        </div>
      ) : null}
    </div>
  )
}
