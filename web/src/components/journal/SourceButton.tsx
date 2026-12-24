import { Fragment, useState, type ReactNode } from 'react'
import { snapshotUrl, useJournalCatalogStore } from '@/store/journalCatalogStore'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { ArrowUpRight, BookOpen } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button, IconButton } from '../ui/Button'
import { SnapshotThumb } from './SnapshotThumb'
import { isV2Source, journalFactSnapshotUrl, v2StrengthNote } from '@/lib/journalV2'
import { Popover } from '../ui/Popover'
import { SUBTLE_LINK_CLASS } from '../ui/subtleLink'
import type { JournalFieldSource } from '@/lib/journals'
import { tipForSource } from '@/lib/journalTip'
import { useJournalV2Store } from '@/store/journalV2Store'
import { journalTipsAvailable, useContactStore } from '@/store/contactStore'
import {
  adviceSentence,
  cardConclusion,
  highlightQuote,
  sourceHost,
  strengthLabel,
} from '@/lib/journalPick'

const jt = (key: string, values?: Record<string, unknown>) =>
  translate(`journal.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 摘录（没有快照时顶部的那一块）：排在白「纸」上（深色主题里纸也是白的），命中的数用 `<mark>` 标出，
 * 荧光笔浅黄、字仍是正文墨色（`highlightQuote`：数据给了 `mark` 就用它，不猜）。
 */
function Quote({ source }: { source: JournalFieldSource }) {
  return (
    <blockquote data-journal-quote className="bg-paper px-3.5 py-3 text-sm leading-5 text-paper-ink">
      {highlightQuote(source.quote, source).map((seg, i) =>
        seg.hit ? (
          <mark key={i} className="rounded-xs bg-paper-highlight px-0.5 text-paper-ink">
            {seg.text}
          </mark>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </blockquote>
  )
}

/**
 * 原网页高亮截图（采集时渲染、已裁成那一段）：满卡宽、贴顶贴边、无内框；最高约 210px，更高就裁；
 * 底边 28px 渐隐到纸白。纸在深色主题里也是白的。加载失败由调用方退回摘录——不显示任何错误态。
 */
function Snapshot({ source, onFail }: { source: JournalFieldSource; onFail: () => void }) {
  const base = useJournalCatalogStore((s) => s.assetBase)
  const snap = source.snapshot!
  return (
    <div data-journal-snapshot className="relative max-h-[210px] overflow-hidden bg-paper">
      <img
        src={snapshotUrl(base, snap.file)}
        width={snap.width}
        height={snap.height}
        alt={source.quote}
        onError={onFail}
        className="block h-auto w-full"
      />
      <div
        aria-hidden
        className="pointer-events-none absolute inset-x-0 bottom-0 h-7"
        style={{ backgroundImage: 'linear-gradient(to bottom, transparent, var(--color-paper))' }}
      />
    </div>
  )
}

/** 一条出处的「证据」：快照图优先，没有或加载失败退回摘录 */
function Evidence({ source }: { source: JournalFieldSource }) {
  const [failed, setFailed] = useState(false)
  // v2 的截图不在随包资产里：它只以缩略图出现在卡片底部（`SnapshotThumb`），顶上仍是摘录
  if (source.snapshot && !failed && !isV2Source(source)) return <Snapshot source={source} onFail={() => setFailed(true)} />
  return <Quote source={source} />
}

/** 一条来源的域名、采集日期与类型，不暗示期刊归属。 */
function SourceMeta({ source }: { source: JournalFieldSource }) {
  const v2 = isV2Source(source)
  const parts = [
    v2 ? sourceHost(source.url).replace(/^www\./, '') : sourceHost(source.url),
    source.retrieved,
    source.kind === 'pdf' ? 'PDF' : source.kind === 'doc' ? 'Word' : '',
    v2 ? jt('card.fromV2') : '',
  ].filter(Boolean)
  return (
    <p data-journal-meta className="type-caption flex flex-wrap gap-x-1">
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && ' '}
          <span className="whitespace-nowrap">{part}{i < parts.length - 1 && ' ·'}</span>
        </Fragment>
      ))}
    </p>
  )
}

/** 某条 v2 事实的署名（ADR 0213 三期）：称呼是别的用户自填的文字，引擎与 `journalV2.checkPatch` 已各校验过一遍。v1 条目、没有署名、取不到都是 undefined。 */
function useThanks(source: JournalFieldSource, journalId?: string): string | undefined {
  const name = useJournalV2Store((s) =>
    journalId && source.fact_id ? s.byJournal[journalId]?.thanks?.[source.fact_id] : undefined,
  )
  return name && isV2Source(source) ? name : undefined
}

const THANKS_MARK = '\u0000'

/** 「感谢 <称呼> 提示」：前缀弱灰、人名提半档；只当 React 文本节点画（绝不 innerHTML），一行放不下就省略，title 给完整称呼。 */
function Thanks({ name }: { name: string }) {
  const [pre, post = ''] = jt('card.thanks', { name: THANKS_MARK }).split(THANKS_MARK)
  return (
    <p data-journal-thanks title={name} className="type-caption min-w-0 truncate whitespace-nowrap">
      {pre}
      <span className="font-medium text-ink-2">{name}</span>
      {post}
    </p>
  )
}

/**
 * 一块「文字 + 链接」：没有署名时文字列与右侧链接并排（高度同改动前）；有署名时文字通栏，
 * 底部另起一行——左边致谢、右边链接，baseline 对齐。
 */
function TextAndLinks({
  source,
  journalId,
  links,
  className = '',
  children,
}: {
  source: JournalFieldSource
  journalId?: string
  links: ReactNode
  className?: string
  children: ReactNode
}) {
  const name = useThanks(source, journalId)
  if (!name) {
    return (
      <div className={`flex items-end justify-between gap-3 ${className}`}>
        <div className="flex min-w-0 flex-col gap-0.5">{children}</div>
        {links}
      </div>
    )
  }
  return (
    <div className={`flex flex-col gap-0.5 ${className}`}>
      {children}
      <div className="mt-2 flex items-baseline justify-between gap-3">
        <Thanks name={name} />
        {links}
      </div>
    </div>
  )
}

/** 来源范围可能来自目录默认值；它不能证明该期刊采用了这条指南。 */
function SourceCoverage({ source }: { source: JournalFieldSource }) {
  // v2 事实已逐条复核、带摘录与截图：「范围未核实」那句既矛盾又堆字，不画
  if (isV2Source(source)) return null
  const coverage = source.coverage
  const key = coverage === 'publisher_general' ? 'publisher'
    : coverage === 'journal_specific' ? 'journal'
      : coverage === 'single_journal_sample' ? 'sample' : 'unknown'
  return <p data-journal-coverage className="type-caption">{jt(`card.coverage.${key}`)}</p>
}

/** 多条证据时给每个链接一个带来源序号的可访问名。 */
function SourceLinks({
  source,
  name,
  report,
}: {
  source: JournalFieldSource
  name?: string
  /** 这一条的「这条不对」要带的刊与规则键；缺刊 id（旧调用）或入口没开就不画 */
  report?: { journal: string; journalId?: string; path: string }
}) {
  const canReport = useContactStore((s) => journalTipsAvailable(s.capability))
  return (
    <div className="flex shrink-0 items-center gap-3 pb-0.5 text-sm">
      <a
        href={source.link}
        target="_blank"
        rel="noreferrer"
        data-journal-open
        aria-label={name ? `${name} — ${jt('card.open')}` : undefined}
        className="inline-flex items-center gap-0.5 font-medium text-info-content hover:underline"
      >
        {jt('card.open')}
        <ArrowUpRight size={ICON_SIZE.sm} aria-hidden />
      </a>
      {source.archive_url && (
        <a
          href={source.archive_url}
          target="_blank"
          rel="noreferrer"
          data-journal-archive
          aria-label={name ? `${name} — ${jt('card.archive')}` : undefined}
          className="text-ink-3 hover:text-ink-2 hover:underline"
        >
          {jt('card.archive')}
        </a>
      )}
      {canReport && report?.journalId && (
        <button
          type="button"
          data-journal-report
          title={jt('card.reportTitle')}
          onClick={() =>
            useContactStore.getState().openJournalTip(tipForSource(report.journal, report.journalId, report.path, source))
          }
          className={SUBTLE_LINK_CLASS}
        >
          {jt('card.report')}
        </button>
      )}
    </div>
  )
}

/** 单条保持原布局；多条证据分别标出对应来源和链接。 */
export function SourceCardBody({
  journal,
  entries,
  journalId,
}: {
  journal: string
  entries: [string, JournalFieldSource][]
  /** 期刊 id：v2 条目的原文截图经本地 `/api/journal-facts/snapshot` 取，要靠它；不给就不画缩略图 */
  journalId?: string
}) {
  const advice = adviceSentence(journal, Object.fromEntries(entries))
  const multi = entries.length > 1
  // 语气标签跟在结论后面（同一行、小号灰字）：建议性字号那一句取第一条的语气，其余每条各带各的
  const tag = (s: JournalFieldSource) => {
    const label = strengthLabel(s) ?? (isV2Source(s) ? v2StrengthNote(s.strength) : null)
    return label ? (
      <>
        {' '}
        <span data-journal-strength={s.strength} className="text-xs font-normal text-ink-3">
          {label}
        </span>
      </>
    ) : null
  }
  const conclusion = advice ? (
    <>
      {advice}
      {tag(entries[0][1])}
    </>
  ) : (
    entries.map(([path, s], i) => (
      <Fragment key={path}>
        {i > 0 && '；'}
        {cardConclusion(path, s)}
        {tag(s)}
      </Fragment>
    ))
  )
  return (
    <div data-journal-card className="flex flex-col">
      {entries.map(([path, source], index) => (
        <div key={path} data-journal-entry={path}>
          <Evidence source={source} />
          {multi && (
            <TextAndLinks
              source={source}
              journalId={journalId}
              className="px-3.5 py-2"
              links={
                <SourceLinks
                  source={source}
                  name={`${jt('card.aria')} ${index + 1}/${entries.length}`}
                  report={{ journal, journalId, path }}
                />
              }
            >
              <p className="type-caption">{jt('card.aria')} {index + 1}/{entries.length}</p>
              <SourceMeta source={source} />
              <SourceCoverage source={source} />
            </TextAndLinks>
          )}
        </div>
      ))}
      {multi ? (
        <div className="border-t border-border px-3.5 py-3">
          <p data-journal-sentence className="type-title">{conclusion}</p>
        </div>
      ) : (
        <TextAndLinks
          source={entries[0][1]}
          journalId={journalId}
          className="border-t border-border px-3.5 py-3"
          links={<SourceLinks source={entries[0][1]} report={{ journal, journalId, path: entries[0][0] }} />}
        >
          <p data-journal-sentence className="type-title">{conclusion}</p>
          <SourceMeta source={entries[0][1]} />
          <SourceCoverage source={entries[0][1]} />
        </TextAndLinks>
      )}
      {journalId &&
        entries.map(([path, source]) =>
          isV2Source(source) && source.snapshot ? (
            <SnapshotThumb
              key={path}
              src={journalFactSnapshotUrl(journalId, source.snapshot.file)}
              alt={source.quote}
              className="px-3.5 pb-3"
            />
          ) : null,
        )}
    </div>
  )
}

/**
 * 期刊值旁边的小「出处」按钮 → 悬浮卡。选择器的要求清单与预检结果行共用这一个。
 * 没有出处（`entries` 为空）不渲染——期刊没规定的项没有卡可开。
 */
export function SourceButton({
  journal,
  entries,
  name,
  compact = false,
  journalId,
}: {
  journal: string
  entries: [string, JournalFieldSource][]
  /** 期刊 id（v2 条目取原文截图用） */
  journalId?: string
  /** 这个值叫什么（可达名「<名>的出处」） */
  name: string
  /** 窄处（问题树的尾随格）：只画一枚小图标，文字「出处」留给可达名与悬停提示 */
  compact?: boolean
}) {
  useTranslation('dialogs')
  const [open, setOpen] = useState(false)
  if (!entries.length) return null
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      width={360}
      flush
      ariaLabel={jt('card.aria')}
      trigger={
        compact ? (
          <IconButton
            iconSize="xs"
            label={jt('sourceOf', { name })}
            data-journal-source={entries[0][0]}
            className="text-ink-3 hover:text-ink-2"
          >
            <BookOpen size={ICON_SIZE.sm} />
          </IconButton>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            data-journal-source={entries[0][0]}
            aria-label={jt('sourceOf', { name })}
            className="text-ink-2"
          >
            {jt('source')}
          </Button>
        )
      }
    >
      <SourceCardBody journal={journal} entries={entries} journalId={journalId} />
    </Popover>
  )
}
