// 临时：盲评渲染页（不提交）。?i=<序号>&theme=dark
import '@/index.css'
import { createRoot } from 'react-dom/client'
import { initI18n } from '@/i18n'
import { Markdown } from '@/components/ai/Markdown'
import { AnswerBlocks } from '@/components/changePlan/AnswerBlocks'
import pairs from './pairs.json'
const q = new URLSearchParams(location.search)
initI18n('zh-CN')
if (q.get('theme') === 'dark') document.documentElement.setAttribute('data-theme', 'dark')
const p = (pairs as any[])[Number(q.get('i') ?? 0)]
function Side({ label, s }: { label: string; s: any }) {
  return (
    <div className="flex w-[352px] flex-col gap-2" data-side={label}>
      <div className="type-caption text-ink-3">{label}</div>
      <div className="flex flex-col gap-3 rounded-panel bg-surface px-3 py-4 shadow-card">
        <div className="flex flex-col items-end">
          <div className="flex max-w-[85%] flex-col items-end rounded-lg bg-surface-hover px-3 py-2">
            <p className="type-reading whitespace-pre-wrap break-words">{p.q}</p>
          </div>
        </div>
        <div className="flex flex-col items-start gap-1">
          {s.answer ? <AnswerBlocks answer={s.answer} onSay={() => {}} interactive /> : <Markdown text={s.reply} />}
        </div>
      </div>
    </div>
  )
}
createRoot(document.getElementById('root')!).render(
  <div className="inline-flex gap-6 bg-canvas p-6" data-shot>
    <Side label="A" s={p.A} />
    <Side label="B" s={p.B} />
  </div>,
)
