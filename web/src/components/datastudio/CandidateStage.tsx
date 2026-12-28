import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Check, ChevronRight, Sparkles } from '@/components/ui/icons'
import { cn } from '@/lib/utils'
import { basisOf, groupBasisOf, joinBasisSentences, isTrendCode, xScaleOf, yScaleOf, type BasisSentence } from '@/lib/dataBasis'
import type { AiDataGroupLevels, AiDataPreparedInfo, AiDataWhyNotCode, AiDataWide } from '@/lib/api'
import { previewOf, type Candidate, type ThumbState } from '@/lib/dataFigureAdapter'
import { reducedNumbers } from '@/lib/dataFigure'
import { OptionGrid } from '@/components/inspector/controls/OptionGrid'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataFeedbackLink } from './DataFeedbackLink'
import { FigureThumb } from './FigureThumb'
import { useWhyNotTexts } from './useWhyNotTexts'
import { currentLocale } from '@/i18n'

const KNOWN_CANDIDATES = [
  'field_map', 'heatmap', 'heatmap_corr', 'heatmap_square', 'forest', 'bubble', 'event_raster', 'beeswarm', 'signal_stack', 'ridgeline', 'radar', 'sankey', 'network', 'pie', 'curves_3d', 'ridges_3d', 'shap_dashboard', 'tauc', 'offset_lines', 'volcano', 'peak_fit', 'peak_fit_raised', 'ranking_dots', 'ranking_points', 'ranking_bar',
  'points_mean', 'box_points', 'violin_points', 'ecdf_groups', 'bar_error', 'line_points', 'line_band',
  'line_units', 'step_line', 'km_curve', 'points_err', 'line_err', 'bar_err', 'trend_facets', 'paired_lines', 'stacked_bar', 'grouped_bar', 'scatter_identity', 'scatter_fit', 'scatter', 'hist', 'ecdf', 'density', 'box_points_single',
]

/** 依据行里的行内切换（改用线性刻度 / 分别绘制各列）：跟在句子后面的带下划线文字，不另占一行 */
const BASIS_SWITCH = 'ml-2 whitespace-nowrap rounded-sm text-ink-2 underline underline-offset-2 outline-none hover:text-ink focus-visible:focus-ring'

/** 出图超过这么久还没回来：换一句话，让人知道没卡住 */
const SLOW_MS = 8000

/** 出图中的状态句：正常「正在画…」，超过 8 秒换成慢提示 */
export function useDrawingLine(active: boolean): string {
  const { t } = useTranslation('ai')
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    setSlow(false)
    if (!active) return
    const id = window.setTimeout(() => setSlow(true), SLOW_MS)
    return () => window.clearTimeout(id)
  }, [active])
  return t(slow ? 'dataFigureV2.working.slow' : 'dataFigureV2.working.drawing')
}

/** 切换排最多几列（合画最多 8 张候选 = 两行） */
/** 切换排里一格的宽度（px） */
const SWITCH_CELL_PX = 150

/** 主图的最大高度：容器（临时标签的内容区，`containerType: size`）高度减去标题行 / 说明 / 依据 / 切换排与间距，一屏放得下；再小也留 240px */
const STAGE_MAX_H = 'max(240px, calc(100cqh - 250px))'
/** 多一行「为什么不是这张」小字（约 20px）时主图让出这一行，免得整块比现在更高 */
const STAGE_MAX_H_WHY_NOT = 'max(240px, calc(100cqh - 270px))'
/** 助手对话里（面板宽约 360px，没有尺寸容器）：主图矮一些、切换格窄一些 */
const COMPACT_MAX_H = '200px'
const COMPACT_CELL_PX = 112

/**
 * 主图：保持图自己的宽高比（`object-contain`，不拉伸、不裁切），高度 = 可用高度（不看图的自然尺寸，见 img 上的注释）。
 * 还没到时是同宽的静态骨架（图一到换上去）；取不到是 `.hatch-box` 占位。出图中那一张带扫光。
 */
function StageImage({ src, onSettled, sweeping, maxH }: { src: string; onSettled: (ok: boolean) => void; sweeping: boolean; maxH: string }) {
  const [state, setState] = useState<'wait' | 'ok' | 'bad'>('wait')
  return (
    <span data-candidate-image={state} className={cn('relative mx-auto block overflow-hidden rounded-md', state === 'ok' ? 'w-fit max-w-full' : 'aspect-16/10 w-full max-w-[860px]', state === 'bad' ? 'hatch-box' : state === 'wait' ? 'bg-surface-active' : 'bg-paper')}>
      {state !== 'bad' && (
        <img
          src={src}
          alt=""
          draggable={false}
          onLoad={() => {
            setState('ok')
            onSettled(true)
          }}
          onError={() => {
            setState('bad')
            onSettled(false)
          }}
          className={cn('block max-w-full object-contain', state === 'ok' ? 'animate-fade-in' : 'absolute inset-0 size-full opacity-0')}
          // 高度直接等于可用高度、宽度按图自己的宽高比算（object-contain：被宽度夹住时不拉伸）。不用图的「自然尺寸」：
          // WebKit（Safari / 桌面壳）按 PNG 里的 pHYs 分辨率换算自然尺寸，matplotlib 存的 1440×1080 @ 457 dpi 会被当成
          // 226×169 原样摆出来，主图缩成一小块（12-07 beta：引导出图站除推荐那张外都这样）；宽高比不受分辨率影响
          style={state === 'ok' ? { height: maxH, width: 'auto' } : undefined}
        />
      )}
      {sweeping && <span aria-hidden className="pointer-events-none absolute inset-y-0 left-0 w-1/3 animate-sweep bg-linear-to-r from-transparent via-paper/70 to-transparent" />}
    </span>
  )
}

/**
 * 候选画法：**一张主图 + 一排轻量切换**（ADR 0178 修订）。切换只是预览（不发请求、不创建），点「创建可编辑图」才出图（`onCreate`）。
 *
 *  - 主图 = 选中的那一张（默认推荐的第一张）：标题 +「推荐」+ 一句说明 + 一行「依据」（`lib/dataBasis`，按后端给的数拼；没有 facts 就没有这一行）；
 *    主按钮在标题行右端。1 张候选时不显示切换排。
 *  - 切换排：小缩略图 + 标题；选中那一项浮成白底 + `shadow-thumb` + 600（与 `OptionGrid` / `Segmented` 同一副皮，无左侧竖线）；图没到的项不可选。
 *    ←→ 在项之间移动并预览，Enter / 空格 / 点击同样只预览。成对的合画候选靠 `variant` 那一行分清。
 *  - 出图期间：主图带扫光，切换项与按钮置灰。候选没出来之前（`pending`）画骨架（1 张主图 + 3 个切换项，尺寸与最终一致）。
 */
export function CandidateStage({
  items,
  thumbs,
  glyphGaps,
  pending,
  drawingId,
  previewKey,
  onPreview,
  onCreate,
  onThumb,
  purposeCode,
  prepared,
  groupLevels,
  xNotes,
  yNote,
  roleNotes,
  yDefaultShown,
  xScale,
  yScale,
  yScaleNote,
  replicates,
  wideAuto,
  ai,
  compact = false,
  footerEnd,
}: {
  /** 放在助手对话里（ADR 0236 §三）：主图与切换格缩小；其余与数据页逐字相同 */
  compact?: boolean
  /** 对话里页脚那一行右端的次级入口（「在数据页调整」），与主按钮同一行 */
  footerEnd?: ReactNode
  /**
   * AI 此刻在不在为这份数据出力（12-07 用户：先出规则图、几秒后才出 AI 参与的图，中间看不出 AI 在起作用）：
   * `thinking` = 「读懂数据」在跑；`scripting` = AI 正在写 / 跑整理脚本；`applied` / `confirmed` = 刚给出结论（停留几秒）。
   * 这里只管主图描边流光；那一行字由 `DataDraft` 放进主图上方已有的固定高度提示行（`AiLine`），不撑卡片
   */
  ai?: 'thinking' | 'scripting' | 'applied' | 'confirmed' | null
  /** 当前看图目的（响应的 `purpose.code`）：「你选的是……」那句要写它的文案 */
  purposeCode?: string | null
  /** 还没被去掉的候选（取不到图的已经不在里面）；第一张带「推荐」 */
  items: Candidate[]
  /** 每张缩略图各自的就绪状态 */
  thumbs: Record<string, ThumbState>
  /** 画好的缩略图里还有字形画不出的文字（会显示成方框）的候选 id */
  glyphGaps?: Record<string, boolean>
  /** 候选的文字还没回来：画骨架 */
  pending?: boolean
  drawingId: string | null
  /** 预览的那一张的画法身份（`candidateIdentity`）；null = 第一张 */
  previewKey: string | null
  onPreview: (id: string) => void
  onCreate: (id: string) => void
  /** 一张图取到了 / 取不到 */
  onThumb: (id: string, ok: boolean) => void
  /** 这批候选读的是 AI 整理好的表（B 档）：「依据」那一行如实写明，来源证明的数放在它的 title 里 */
  prepared?: AiDataPreparedInfo | null
  /** 响应的 `group_levels`：分组列水平很多时，用了子集的备选 / 被拒时的全部备选，「依据」行末尾接上它的那一句（`basis` 码 + 参数，句子在 `dataFigureV2.groupLevels.*`） */
  groupLevels?: AiDataGroupLevels | null
  /** 点名的横轴没被采用的说明（编号列 / 只有一个取值）：接在「依据」那一行最后；没有依据的数时这一行只有它 */
  xNotes?: { column: string; why: 'id_like' | 'single_valued' }[]
  /** 点名了多列纵轴、后端只采用了其中一部分时，实际画出的列名（`yNotAdopted`）：依据行末尾多一句「所选的几列无法画在同一张图里，已只画「…」。」；没有 = null */
  yNote?: string[] | null
  /** 依据行末尾的两句：横轴凭什么定下（`x_basis`）、宽表系列多于默认列数时只画了前几列；已翻译好，没有 = 空 */
  roleNotes?: string[]
  /** 宽表只画了前几列（`roleNotes` 里那句）：有数据没画上，依据不收起 */
  yDefaultShown?: boolean
  /** 横轴按倍数取值时趋势图此刻的刻度（`roles.x_scale`）：依据行末尾一句说明 + 行内「改用……刻度」；别的表 = null */
  xScale?: 'log' | 'linear' | null
  /** 纵轴刻度（`roles.y_scale`，AI 按分析需求建议对数或用户改过）：对数时依据行末尾一句说明 + 行内切换；含 0 / 负数退回线性时只说明原因 */
  yScale?: 'log' | 'linear' | null
  yScaleNote?: 'nonpositive' | null
  /** 几列被认成重复测量：此刻合并画（`merged`）还是用户点了分别绘制（`split`）；别的表 = null */
  replicates?: 'merged' | 'split' | null
  /** 「读懂数据」自动套用了数据排布：依据行里已有一句说明（在 `roleNotes`），这里给行内「改为手动选列」；没有 = null */
  wideAuto?: AiDataWide | null
}) {
  // 首选图照参考图来画时，标题旁不写「推荐」，写它的来处
  const byReference = useDataFigureStore((st) => st.lookResult?.matched === true)
  const { t, i18n } = useTranslation('ai')
  // 「依据」一行默认收起，点说明末尾的「依据 ›」展开（内容不变，只是默认不占位）
  const [basisOpen, setBasisOpen] = useState(false)
  // 「为什么不是这张」：有线上文字用线上的（ADR 0257），没有就用应用里的译文
  const online = useWhyNotTexts(currentLocale())
  const whyNot = (code: AiDataWhyNotCode) => {
    const purpose = purposeCode ? t(`dataFigureV2.purpose.${purposeCode}`) : ''
    return online[code]?.replaceAll('{{purpose}}', () => purpose) ?? t(`dataFigureV2.whyNot.${code}`, { purpose })
  }
  const known = (c: string) => KNOWN_CANDIDATES.includes(c)
  // 依据里的一句：多个误差列各加引号（写法随语言，在 `basis.colQuote`），两列用「和」（`basis.colAnd`）、更多用顿号（`basis.colJoin`）相连；多个系列的数量用 `basis.countJoin` 相连
  const sentenceText = (b: BasisSentence) =>
    t(
      `dataFigureV2.basis.${b.key}`,
      Array.isArray(b.values.columns)
        ? { columns: b.values.columns.map((c) => t('dataFigureV2.basis.colQuote', { column: c })).join(t(b.values.columns.length === 2 ? 'dataFigureV2.basis.colAnd' : 'dataFigureV2.basis.colJoin')) }
        : Array.isArray(b.values.counts)
          ? { ...b.values, counts: b.values.counts.join(t('dataFigureV2.basis.countJoin')) }
          : b.values,
    )
  const title = (c: string) => (known(c) ? t(`dataFigureV2.candidate.${c}.title`) : t('dataFigureV2.candidate.other.title'))
  // 指标、误差来源或坐标编号取自原表。主图、缩略图和读屏名称都要能区分它们。
  const optionName = (it: Candidate) => [title(it.title_code), it.quantity].filter(Boolean).join(' · ')
  // 带误差线 / 误差带的画法：说明里写的是这张图**实际**画的那一种（用户在「需要你确认」里改过就跟着变），没有这一项的按默认的标准差说
  // 取自表里现成误差列的两种画法（`points_err` / `line_err`）说明里写列名（用户数据，只当文本），不写误差种类（`unknown` 时没法写）
  const why = (c: string, error?: string | null, column?: string, multi = false, barPoints = false) =>
    known(c) ? t(`dataFigureV2.candidate.${c}.${multi && (c === 'ranking_dots' || c === 'ranking_points') ? 'why_multi' : barPoints && c === 'bar_error' ? 'why_points' : 'why'}`, { error: t(`dataFigureV2.errorName.${error === 'sem' || error === 'ci95' ? error : 'sd'}`), column: column ?? '' }) : t('dataFigureV2.candidate.other.why')
  const variantText = (v: NonNullable<Candidate['variant']>) => (v.kind === 'split' ? t('dataFigureV2.variant.split', { column: v.column }) : t('dataFigureV2.variant.by_file'))
  // 换回去的那一张：纵轴只有一列就写出它（与「第一列是结果」同一种说法），多列才说「恢复初始选列」
  const readingText = (it: Candidate) => {
    const ys = it.values?.y
    const y = it.reading?.code === 'first_result' ? it.reading.answers.y : it.reading?.code === 'columns' && !it.reading.answers.sem && Array.isArray(ys) && ys.length === 1 ? String(ys[0]) : null
    return y ? t('dataFigureV2.reading.first_result', { column: y }) : t(`dataFigureV2.reading.${it.reading!.code}`)
  }
  // 大表的候选带 `reduced`（整表行数 / 画出的点数）：安静的一小段灰字 + 悬停说明；没少画（小表 / kept ≥ rows）就没有
  const reducedOf = (it: Candidate) => {
    const n = reducedNumbers(it.reduced, i18n.language)
    return n ? { text: t('dataFigureV2.reduced.text', n), hint: t('dataFigureV2.reduced.hint', n) } : null
  }

  if (pending) {
    return (
      <div data-candidate-stage className="mx-auto flex w-full min-w-0 max-w-[860px] flex-col gap-3">
        <div data-candidate-skeleton className="flex flex-col">
          <span aria-hidden className="block h-5 w-1/4 rounded-sm bg-surface-active" />
          <FigureThumb src={null} alt="" className="mt-3 aspect-16/10" />
          <span aria-hidden className="mt-3 block h-4 w-3/5 rounded-sm bg-surface-active" />
        </div>
        <div className="flex gap-2">
          {[0, 1, 2].map((i) => (
            <div key={i} data-candidate-skeleton className={cn('shrink-0', compact ? 'w-24' : 'w-36')}>
              <FigureThumb src={null} alt="" className="aspect-16/10" />
            </div>
          ))}
        </div>
      </div>
    )
  }

  const sel = previewOf(items, thumbs, previewKey)
  if (!sel) return null
  const busy = drawingId != null
  const mine = drawingId === sel.id
  const ready = thumbs[sel.id] === 'ready'
  const red = reducedOf(sel)
  const basis = basisOf(sel)
  // 依据行末尾可以依次接多句各自成句的话（中文句号后直接连、英文空一格，`joinBasisSentences`）；后面再有新的一句只往这个数组里加
  const groupBasis = groupBasisOf(groupLevels)
  const groupSentence = groupBasis && (groupLevels!.status === 'rejected' || Array.isArray(sel.values?.group_keep)) ? t(groupBasis.key, groupBasis.params) : null
  const scale = xScaleOf({ xScale }, sel.title_code)
  const yScl = yScaleOf({ yScale }, sel.title_code)
  const yNonPositive = yScaleNote === 'nonpositive' && isTrendCode(sel.title_code)
  // 算出来的误差线缺了哪几处：只放在整句的 title 里（最多 8 个，多了加「等」），灰字本身仍是一行
  // 只有一处时句子里已经点了名，不再用 title 重复一遍
  const missingTip = basis && basis.missingFor.length > 1
    ? basis.missingFor.slice(0, 8).join(t('dataFigureV2.basis.listJoin')) + (basis.missingFor.length > 8 ? t('dataFigureV2.basis.etc') : '')
    : undefined

  const hasBasisLine = !!(basis || prepared || groupSentence || yNote || (xNotes?.length ?? 0) > 0 || (roleNotes?.length ?? 0) > 0 || scale || yScl || yNonPositive || replicates || wideAuto)
  // 带行内操作（改为手动选列 / 分别绘制 / 改刻度）或「没采用」提示的依据行不收：那些是要用户看见、可能要点的；「横轴采用…」这类说明照收
  // 常显：行内操作，以及一切「有数据没画上」的提示——跳过的行、误差缺口 / 缺失、没采用的列、只画了前几列（Codex #3025 P1）
  const omits = !!(basis && (basis.skipped || basis.errGap || basis.errMissing))
  const basisMustShow = !!(yNote || (xNotes?.length ?? 0) > 0 || scale || yScl || yNonPositive || replicates || wideAuto || omits || groupSentence || yDefaultShown || sel.facts?.analytes)

  const createButton = (
    <Button variant="primary" size="lg" data-candidate-create disabled={busy || !ready} className="shrink-0" onClick={() => onCreate(sel.id)}>
      {t('dataFigureV2.draft.create')}
    </Button>
  )

  return (
    <div data-candidate-stage className="mx-auto flex w-full min-w-0 max-w-[860px] flex-col gap-3">
      <div>
        <div className="flex items-center gap-2">
          <span data-candidate-title className="min-w-0 truncate text-base font-medium text-ink" title={optionName(sel)}>{optionName(sel)}</span>
          {sel.id === items[0]?.id && <span className="type-meta text-ink-2">{t(byReference ? 'dataFigureV2.reference.tag' : 'dataFigureV2.pick.recommended')}</span>}
          <span className="flex-1" />
          {red && (
            <span data-candidate-reduced className="shrink-0 whitespace-nowrap text-xs tabular-nums text-ink-3" title={red.hint}>
              {red.text}
            </span>
          )}
          {!compact && createButton}
        </div>
        {sel.variant && (
          <p data-candidate-variant={sel.variant.kind} className="mt-1 truncate text-sm font-medium text-ink-2" title={variantText(sel.variant)}>
            {variantText(sel.variant)}
          </p>
        )}
      </div>
      <StageImage key={sel.thumb} src={sel.thumb} sweeping={mine || ai === 'thinking' || ai === 'scripting'} maxH={compact ? COMPACT_MAX_H : sel.why_not ? STAGE_MAX_H_WHY_NOT : STAGE_MAX_H} onSettled={(ok) => onThumb(sel.id, ok)} />
      <div>
        <div className="flex items-baseline gap-3.5">
          <p className="min-w-0 flex-1 text-sm text-ink-2">
            <span data-candidate-why>{sel.why_code === 'trend_facets' && Array.isArray(sel.values?.pairs) && sel.values.pairs.length > 1
              ? t('dataFigureV2.candidate.trend_facets.why_pairs')
              : why(sel.why_code, sel.error, sel.error_column, Array.isArray(sel.values?.y) && sel.values.y.length > 1, sel.bar_points)}</span>
            {hasBasisLine && !basisMustShow && (
              <button
                type="button"
                data-candidate-basis-toggle
                aria-expanded={basisOpen}
                onClick={() => setBasisOpen((v) => !v)}
                className="ml-2 inline-flex items-center gap-0.5 whitespace-nowrap rounded-sm align-baseline text-xs text-ink-3 outline-none hover:text-ink focus-visible:focus-ring"
              >
                {t('dataFigureV2.basis.toggle')}
                <ChevronRight size={ICON_SIZE.xs} aria-hidden className={cn('transition-transform duration-base ease-standard', basisOpen && 'rotate-90')} />
              </button>
            )}
          </p>
          <DataFeedbackLink flush />
        </div>
        {hasBasisLine && (
          <p
            data-candidate-basis
            hidden={!basisOpen && !basisMustShow}
            {...(prepared ? { 'data-candidate-basis-tier': prepared.tier } : {})}
            className="mt-1 text-xs text-ink-3"
            title={[prepared ? t('dataFigureV2.prepare.facts', { read: prepared.rows_read, written: prepared.rows_written, dropped: prepared.rows_dropped }) : null, missingTip].filter(Boolean).join('\n') || undefined}
          >
            {joinBasisSentences(
              [
                basis || prepared
                  ? t('dataFigureV2.basis.line', {
                      text: [
                        prepared ? t('dataFigureV2.prepare.basisB') : null,
                        // 旧的多 y 响应没有数可写：主句是空的，不留空段
                        basis && basis.main.length ? basis.main.map(sentenceText).join(t('dataFigureV2.basis.then')) : null,
                        // 缺误差值的位置数跟在「误差线取自哪几列」后面（先说来源、再说缺几处）；没有那半句时单独成句
                        basis?.errColumn && basis.errGap
                          ? t('dataFigureV2.basis.errGapTail', { text: sentenceText(basis.errColumn), count: Number(basis.errGap.values.count) })
                          : basis && (basis.errColumn ?? basis.errGap) && sentenceText((basis.errColumn ?? basis.errGap)!),
                        ...(basis ? [basis.unitMeans, basis.skipped, basis.errMissing].map((b) => b && sentenceText(b)) : []),
                      ].filter((x) => x != null).join(t('dataFigureV2.basis.join')),
                    })
                  : null,
                ...(xNotes ?? []).map((n) => t(n.why === 'id_like' ? 'dataFigureV2.basis.xNotUsedId' : 'dataFigureV2.basis.xNotUsedSingle', { column: n.column })),
                yNote ? t('dataFigureV2.basis.yNotAdopted', { columns: yNote.join(t('dataFigureV2.basis.listJoin')) }) : null,
                ...(roleNotes ?? []),
                groupSentence,
                scale === 'log' ? t('dataFigureV2.basis.xLog') : null,
                yScl === 'log' ? t('dataFigureV2.basis.yLog') : null,
                yNonPositive ? t('dataFigureV2.basis.yNonPositive') : null,
              ],
              i18n.language,
            )}
            {wideAuto && (
              <button
                type="button"
                data-candidate-wide-revert={wideAuto}
                disabled={busy}
                onClick={() => useDataFigureStore.getState().revertWide()}
                className={BASIS_SWITCH}
              >
                {t('dataFigureV2.basis.wideRevert')}
              </button>
            )}
            {replicates && (
              <button
                type="button"
                data-candidate-replicates={replicates}
                disabled={busy}
                onClick={() => useDataFigureStore.getState().setReplicates(replicates === 'split')}
                className={BASIS_SWITCH}
              >
                {t(replicates === 'merged' ? 'dataFigureV2.basis.replicatesSplit' : 'dataFigureV2.basis.replicatesMerge')}
              </button>
            )}
            {scale && (
              <button
                type="button"
                data-candidate-x-scale={scale}
                disabled={busy}
                onClick={() => useDataFigureStore.getState().setXScale(scale === 'log' ? 'linear' : 'log')}
                className={BASIS_SWITCH}
              >
                {t(scale === 'log' ? 'dataFigureV2.basis.xToLinear' : 'dataFigureV2.basis.xToLog')}
              </button>
            )}
            {yScl && !yNonPositive && (
              <button
                type="button"
                data-candidate-y-scale={yScl}
                disabled={busy}
                onClick={() => useDataFigureStore.getState().setYScale(yScl === 'log' ? 'linear' : 'log')}
                className={BASIS_SWITCH}
              >
                {t(yScl === 'log' ? 'dataFigureV2.basis.yToLinear' : 'dataFigureV2.basis.yToLog')}
              </button>
            )}
          </p>
        )}
        {/* 图上还有字形画不出的文字（随包中文字体的子集没有的字、或没有任何可用字体）：只在当前预览的这张有缺字时出现，独立一行小灰字，没有就不占位 */}
        {glyphGaps?.[sel.id] && (
          <p data-candidate-glyph-gap className="mt-1 text-xs text-ink-3">
            {t('dataFigureV2.glyphGap')}
          </p>
        )}
        {/* 为什么不是这张：只有当前预览的这张带 `why_not` 才出现，独立一行、不带开头、同样的小灰字；没有就不占位 */}
        {sel.why_not && (
          <p data-candidate-whynot={sel.why_not.code} className="mt-1 text-xs text-ink-3">
            {whyNot(sel.why_not.code)}
          </p>
        )}
      </div>
      {items.length > 1 && (
        // 切换排 = 公共的 `OptionGrid`（选中浮成白底 + 阴影 + 600、方向键漫游即预览都是它自带的）。每格竖排：小缩略图 + 画法名 + （合画）variant 一行。
        // **永远一行**：候选多了（合画最多 8 张）就在这一排里横向滚动，不换行——换行会把这块区域撑高、把主图挤小（用户 2026-11-06：新控件不许撑大原有的区域）。
        // 单格宽 150px：外层限宽并横向滚动，内层按「候选数 × 150」定宽；候选少时这一排不撑满整行
        <div data-candidate-switch className={cn('max-w-full overflow-x-auto', compact ? 'w-full' : 'self-start', busy && 'opacity-60')}>
          <div style={{ width: items.length * (compact ? COMPACT_CELL_PX : SWITCH_CELL_PX), minWidth: compact ? '100%' : undefined }}>
          <OptionGrid
            value={sel.id}
            ariaLabel={t('dataFigureV2.draft.switchLabel')}
            columns={items.length}
            previewHasLabel
            framed
            cellClassName="h-auto flex-col items-stretch justify-start gap-1 p-1.5 text-left text-sm"
            onChange={(id) => {
              const reading = items.find((it) => it.id === id)?.reading
              // 另一种理解不是同一批里换一张看：换过去，右栏与依据才对得上
              if (reading) useDataFigureStore.getState().takeReading(reading)
              else onPreview(id)
            }}
            options={items.map((it) => ({
              value: it.id,
              label: optionName(it),
              // 图没到的项不可选：选了也没有东西可看；出图期间整排不可选
              disabled: busy || thumbs[it.id] !== 'ready',
              preview: (
                <>
                  <FigureThumb src={it.thumb} alt="" onSettled={(ok) => onThumb(it.id, ok)} className="aspect-16/10" />
                  <span className="truncate">{title(it.title_code)}</span>
                  {it.quantity && <span data-candidate-quantity className="truncate text-xs font-normal text-ink-3">{it.quantity}</span>}
                  {it.reading && (
                    <span data-candidate-reading={it.reading.code} className="truncate text-xs font-normal text-ink-3" title={readingText(it)}>
                      {readingText(it)}
                    </span>
                  )}
                  {it.variant && (
                    <span data-candidate-variant={it.variant.kind} className="truncate text-xs font-normal text-ink-3" title={variantText(it.variant)}>
                      {variantText(it.variant)}
                    </span>
                  )}
                </>
              ),
            }))}
          />
          </div>
        </div>
      )}
      {/* 对话里面板窄：先选画法，再到页脚动手——主按钮在左、次级入口在右 */}
      {compact && (
        <div data-candidate-footer className="flex flex-wrap items-center justify-between gap-2">
          {createButton}
          {footerEnd}
        </div>
      )}
    </div>
  )
}

/** 主图上方那一行：AI 在做什么 / 刚做了什么（书面语、一句话） */
export function AiLine({ state }: { state: 'thinking' | 'scripting' | 'applied' | 'confirmed' }) {
  const { t } = useTranslation('ai')
  const busy = state === 'thinking' || state === 'scripting'
  return (
    <p data-candidate-ai={state} role="status" aria-live="polite" className="flex h-5 min-w-0 animate-fade-in items-center gap-1.5 text-base text-ink-2">
      {busy ? <Sparkles size={ICON_SIZE.sm} aria-hidden className="shrink-0 text-ink-3" /> : <Check size={ICON_SIZE.sm} aria-hidden className="shrink-0 text-ink-3" />}
      <span className={cn('truncate', busy && 'text-shimmer')}>{t(`dataFigureV2.ai.${state}`)}</span>
    </p>
  )
}
