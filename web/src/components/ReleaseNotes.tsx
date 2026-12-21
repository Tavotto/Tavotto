import { useTranslation } from 'react-i18next'
import { buildReleaseNotesView, type ReleaseNotesView } from '@/lib/releaseNotes'
import { Markdown } from './ai/Markdown'
import { Details, Summary } from './ui/Details'

/**
 * 更新内容（ADR 0232 §四）：有结构化日志就按组画——一句总述、亮点、「升级前须知」默认展开、
 * 新功能 / 改进 / 修复默认收起且标题带条数；没有就照旧把双语摘要当 markdown 画。
 *
 * 只画内容，不定高度：外面的滚动框（弹窗里最高 14rem、设置页的折叠行）决定占多大，
 * 展开再多也只在框内滚动，不撑大卡片。组名与「安全」字样取自日志本身（与日志同一种语言）。
 */
export function ReleaseNotes({
  docs,
  truncated,
  text,
}: {
  /** 壳取回的几版 notes.json（新的在前）；null = 没有结构化日志 */
  docs: unknown[] | null
  truncated?: boolean
  /** 退路：latest.json / Release 正文里的那段 markdown */
  text: string | null
}) {
  const { i18n } = useTranslation()
  const view = docs ? buildReleaseNotesView(docs, i18n.language, truncated) : null
  if (view) return <StructuredNotes view={view} />
  return text ? <Markdown text={text} /> : null
}

function StructuredNotes({ view }: { view: ReleaseNotesView }) {
  // 两条竖向参考线：外线对齐总述与折叠箭头，内线（18px = 箭头 12px + 间距 6px）对齐亮点文字、组名与条目
  const hasLead = !!view.intro || view.highlights.length > 0
  return (
    <div data-release-notes lang={view.lang} className="flex flex-col gap-3 text-sm">
      {hasLead && (
        <div className="flex flex-col gap-1.5">
          {view.intro && <p className="leading-relaxed text-ink-2">{view.intro}</p>}
          {view.highlights.length > 0 && (
            <ul data-release-highlights className="flex list-disc flex-col gap-1 pl-[18px] text-ink marker:text-ink-3">
              {view.highlights.map((h) => (
                <li key={h}>{h}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div className={hasLead ? 'border-t border-border pt-1.5' : undefined}>
        {view.groups.map((g) => (
          <Details key={g.level} open={g.level === 'breaking'} data-release-group={g.level}>
            <Summary className="min-h-7 cursor-pointer gap-1.5 font-medium text-ink-2 hover:text-ink">
              <span>{g.label}</span>
              <span className="text-xs font-normal tabular-nums text-ink-3">{g.items.length}</span>
            </Summary>
            <ul className="flex flex-col gap-2.5 pb-2.5 pl-[18px] pt-0.5">
              {g.items.map((it) => (
                <li key={it.id} data-release-item>
                  <p className="font-medium text-ink">
                    {it.security && <span className="font-normal text-ink-3">{view.securityLabel} · </span>}
                    {it.title}
                    {it.version && (
                      <span className="ml-2 font-mono text-[11px] font-normal text-ink-3">{it.version}</span>
                    )}
                  </p>
                  {it.body && (
                    <div className="mt-0.5 [&_li]:text-ink-2 [&_p]:text-ink-2">
                      <Markdown text={it.body} />
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </Details>
        ))}
      </div>
    </div>
  )
}
