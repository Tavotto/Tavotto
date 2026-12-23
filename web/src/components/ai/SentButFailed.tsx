import { useTranslation } from 'react-i18next'
import { sentButFailedLines } from '@/lib/aiDoneSummary'
import type { AiOutward } from '@/lib/api'

/** 「已经发出，但任务没有全部完成」：对话里的失败提示下面与任务历史行共用（ADR 0248 §五） */
export function SentButFailed({ status, outward, className }: { status: string; outward?: AiOutward[] | null; className: string }) {
  useTranslation('ai')
  return sentButFailedLines(status, outward).map((line) => (
    <p key={line} data-ai-sent-but-failed className={className}>
      {line}
    </p>
  ))
}
