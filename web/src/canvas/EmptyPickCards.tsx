import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { Card } from '@/components/ui/Card'
import { Button } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { FileCodeCorner } from '@/components/ui/icons'
import { Spinner } from '@/components/ui/Spinner'
import { SUBTLE_LINK_CLASS } from '@/components/ui/subtleLink'
import { CardMeta, CardPreview } from '@/components/left/assetCardParts'
import { WelcomePickDialog } from '@/components/WelcomePickDialog'
import { formatOf } from '@/lib/assetCardText'
import { panelSrc, type PanelInfo } from '@/lib/api'
import { statusLabel } from '@/lib/readinessText'
import { formatCm } from '@/lib/units'
import { cn } from '@/lib/utils'
import { pendingCount, welcomeItemKey, type WelcomeItem } from '@/lib/welcomeItems'
import { addFigureToLayout } from '@/store/workspace'
import { addWelcomeItems, openWelcomeSingle } from '@/store/welcomeActions'
import { useBatchPrepareStore, type BatchItem } from '@/store/batchPrepareStore'

/** 一张卡的宽（px）：要完整放下「PDF · 7.3 × 5.8 cm」 */
export const CARD_W = 136
const GAP = 14
/** 批量生成进度卡的宽（px）：完整放下 `fit_decay_cached.py` 这样的文件名 + 右侧「生成中…」 */
const BATCH_CARD_W = 208
/** 提示面板的内边距（px） */
const PAD = 16

const pk = (key: string, values?: Record<string, unknown>) =>
  translate(`stage.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 一张卡的高（px，3:2 缩略图 ≈ 91 + 名字 + 元数据 + 内边距，与左栏素材卡同一套外观）与欢迎状态其余部分（内边距 + 标题 + 说明 + 「以及另外 N 张」+ 按钮行 + 间距，实测 144，带「以及另外」一行 176）的高 */
const CARD_H = 144
const CHROME_H = 176

/** 纸面放得下几行；一行都放不下（窄窗口 / 缩得很小）就是 0：只留标题与按钮，不让卡片撑出纸面 */
export function pickRows(paperH: number): number {
  const rows = Math.floor((paperH - CHROME_H + GAP) / (CARD_H + GAP))
  // 一行：外圈留白可以让出来，内容本身仍在纸面内
  return rows >= 1 ? rows : paperH >= CHROME_H + CARD_H - PAD * 2 ? 1 : 0
}

/** 纸面放得下几列：先尽量一排放下；一排放不下才折行，折行时每行张数均衡（4→2+2；3 张纸面只容两列时 2+1，末行居中） */
export function pickColumns(paperW: number, count: number): number {
  const fit = (cols: number) => cols * CARD_W + (cols - 1) * GAP + PAD * 2 <= paperW
  let maxFit = 1
  while (maxFit < count && fit(maxFit + 1)) maxFit++
  if (count <= maxFit) return Math.max(1, count)
  return Math.ceil(count / Math.ceil(count / maxFit))
}

/**
 * 空画布上的欢迎状态（体验报告 v3.1 第 1 条，取代 2026-10-31 审计 B5 的「最多 4 张选图卡」）：打开文件夹后，空画布中央先呈现**这个文件夹的全部图**，
 * 一步「全部添加到画布」。清单 = 已有的图 ∪ 尚未生成的脚本（`lib/welcomeItems`，计数与列出的项数恒等）；纸面放不下的以「以及另外 N 张」说明。
 * 只有 1 项时主按钮是「打开」，直接进单图编辑。欢迎状态本身不触发任何运行。
 *
 * 点单张卡（已有的图）= 放上画布；卡片依次浮入（`motion-safe` 才有位移）；点过的卡变淡，直到欢迎状态随第一个对象出现而消失。
 *
 * 接入状态与素材卡同一条规则：可编辑是默认，不标；只有不可编辑的图在缩略图角上打状态小标签。悬停 / 聚焦在这种卡上时，
 * 卡片尺寸不变，说明那一行换成「只能整体移动、缩放、裁剪」。素材在放上画布之前没有元素清单（manifest 要渲染之后才有），
 * 所以这里**不画**「能改哪些元素」的框——没有真实数据就不画假框。
 */
export function EmptyPickCards({ items, paperW, paperH }: { items: readonly WelcomeItem[]; paperW: number; paperH: number }) {
  useTranslation('workspace')
  const [placed, setPlaced] = useState<ReadonlySet<string>>(new Set())
  const [layoutOnlyHover, setLayoutOnlyHover] = useState(false)
  const [choosing, setChoosing] = useState(false)
  // 面板整块落在纸面内：列数按纸宽、行数按纸高，放不下的卡不摆（以「以及另外 N 张」说明；素材库里都在）
  const cols = pickColumns(paperW, items.length)
  const shown = items.slice(0, cols * pickRows(paperH))
  const rest = items.length - shown.length
  const pending = pendingCount(items)
  const single = items.length === 1
  return (
    <div data-empty-pick data-welcome-count={items.length} className="grid justify-items-center gap-3.5" style={{ padding: PAD }}>
      <h4 className="type-title" data-welcome-title>
        {pk('welcomeTitle', { count: items.length })}
      </h4>
      {/* 只在有新信息时说一句（仅可排版的图、还在后台画的张数）；「添加后即可排版与编辑」是按钮自己就说明了的事，不再写（2026-12-17 维护者：去掉不必要的说明文字） */}
      {(layoutOnlyHover || pending > 0) && (
        <p className="type-caption" data-empty-pick-note>
          {layoutOnlyHover
            ? pk('pickLayoutOnly')
            : pending === items.length
              ? pk('welcomeNoteAll')
              : pk('welcomeNote', { count: pending })}
        </p>
      )}
      {shown.length > 0 && <div className="flex flex-wrap justify-center" style={{ width: cols * CARD_W + (cols - 1) * GAP, gap: GAP }}>
        {shown.map((it, i) =>
          it.kind === 'figure' ? (
            <PickCard
              key={welcomeItemKey(it)}
              panel={it.panel}
              index={i}
              placed={placed.has(it.panel.id)}
              onHint={setLayoutOnlyHover}
              onPlace={() => {
                setPlaced((s) => new Set(s).add(it.panel.id))
                addFigureToLayout(it.panel.id)
              }}
            />
          ) : (
            <PendingCard key={welcomeItemKey(it)} script={it.script} index={i} onAdd={() => addPendingScript(it)} />
          ),
        )}
      </div>}
      {/* 放不下的那几张里常常就有要找的脚本：这一行本身就能打开完整清单（与下面「选择要添加的图…」同一个框） */}
      {shown.length > 0 && rest > 0 && (
        <button type="button" className={cn(SUBTLE_LINK_CLASS, 'type-caption')} data-welcome-more={rest} onClick={() => setChoosing(true)}>
          {pk('welcomeMore', { count: rest })}
        </button>
      )}
      <div className="flex items-center gap-2">
        <Button
          variant="primary"
          size="lg"
          data-welcome-primary={single ? 'open' : 'add-all'}
          onClick={() => (single ? openWelcomeSingle(items[0]) : addWelcomeItems(items))}
        >
          {single ? pk('welcomeOpen') : pk('welcomeAddAll')}
        </Button>
        {!single && (
          <Button variant="ghost" size="lg" data-welcome-choose onClick={() => setChoosing(true)}>
            {pk('welcomeChoose')}
          </Button>
        )}
      </div>
      {choosing && <WelcomePickDialog items={items} onClose={() => setChoosing(false)} />}
    </div>
  )
}

/**
 * 单击一张脚本卡 = 只选了这一张的「全部添加到画布」：同一个 `addWelcomeItems`，运行许可、安全档位与要回答的事一样不少。
 * 本批已经在跑时不再发起（连点两下只运行一次）。
 */
function addPendingScript(item: WelcomeItem): void {
  if (useBatchPrepareStore.getState().active) return
  addWelcomeItems([item])
}

/**
 * 尚未生成的图：脚本图标 + 脚本名。给了 `onAdd`（欢迎状态）时与已有图的卡同样可点：点一下只把这一张交给
 * 「全部添加到画布」的同一条路（`addWelcomeItems`，后台运行这个脚本）。不给（批量生成进度卡）只是状态展示。
 */
function PendingCard({
  script,
  index,
  meta,
  busy,
  onAdd,
  width = CARD_W,
}: {
  script: string
  index: number
  meta?: string
  busy?: boolean
  onAdd?: () => void
  width?: number
}) {
  const name = script.split('/').pop() ?? script
  const body = (
    <>
      <CardPreview empty>
        {busy ? (
          <Spinner size={ICON_SIZE.lg} className="text-ink-2" />
        ) : (
          <FileCodeCorner size={ICON_SIZE.lg} className="text-ink-3" aria-hidden />
        )}
      </CardPreview>
      {/* 批量生成里的卡：状态直接落在名字右侧（卡片尺寸不变；元数据平时只进 title） */}
      <CardMeta
        name={name}
        selected={false}
        parts={[meta ?? pk('pendingFigure')]}
        used={0}
        marker={meta ? <span className="shrink-0 pr-1.5 text-xs text-ink-3" data-pending-status>{meta}</span> : undefined}
      />
    </>
  )
  return (
    <div
      data-pick-slot
      data-welcome-pending={script}
      className="min-w-0 shrink-0 motion-safe:animate-rise-in"
      style={{ width, animationDelay: `${index * 70}ms`, animationFillMode: 'both' }}
    >
      <Card appearance="raised" padding="none" interactive={!!onAdd} className="overflow-hidden">
        {onAdd ? (
          <button
            type="button"
            data-pick-script={script}
            title={pk('welcomePendingAdd', { script })}
            onClick={onAdd}
            className="block w-full min-w-0 text-left outline-none"
          >
            {body}
          </button>
        ) : (
          <div title={script}>{body}</div>
        )}
      </Card>
    </div>
  )
}

/**
 * 「全部添加到画布」之后、第一张图落地之前的空画布：把还没落地的脚本逐个摆出来，每张卡说自己这一刻的状态（排队中 / 生成中 / 需要处理 / 未能生成）。
 * 生成好的图一落地就在画布上出现、这块随第一个对象消失（与欢迎状态同一条规则）；状态来自批量生成队列（`batchPrepareStore`），这里只翻译不判断。
 */
export function BatchProgressCards({ items, paperW }: { items: readonly BatchItem[]; paperW: number }) {
  useTranslation('workspace')
  const shown = items.filter((it) => it.state !== 'placed')
  // 居中网格，最多 3 列、放不下就折行；卡比选图卡宽，放得下完整文件名 + 右侧状态（右边留 ≥ 12px）
  let cols = 1
  while (cols < Math.min(3, shown.length) && (cols + 1) * BATCH_CARD_W + cols * GAP + PAD * 2 <= paperW) cols++
  return (
    <div data-batch-progress className="grid justify-items-center" style={{ padding: PAD }}>
      <div className="flex flex-wrap justify-center" style={{ width: cols * BATCH_CARD_W + (cols - 1) * GAP, gap: GAP }}>
        {shown.map((it, i) => (
          <div key={it.key} data-batch-progress-item={it.script} data-batch-state={it.state}>
            <PendingCard script={it.script} index={i} meta={pk(`batchItem.${it.state}`)} busy={it.state === 'running'} width={BATCH_CARD_W} />
          </div>
        ))}
      </div>
    </div>
  )
}

function PickCard({
  panel,
  index,
  placed,
  onHint,
  onPlace,
}: {
  panel: PanelInfo
  index: number
  placed: boolean
  onHint: (on: boolean) => void
  onPlace: () => void
}) {
  const name = panel.id.split('/').pop() ?? panel.id
  const cap = panel.capability
  const abnormal = !!cap && cap.status !== 'editable'
  const src = panelSrc(panel.id, panel.kind, 400, panel.mtime)
  const hint = (on: boolean) => abnormal && onHint(on)
  return (
    // 宽度与 pickColumns 的版面计算同一个 CARD_W：长文件名 / 大缩略图撑不开卡，名字交给 MiddleEllipsis 按这个宽截断
    <div
      data-pick-slot
      className="min-w-0 shrink-0 motion-safe:animate-rise-in"
      style={{ width: CARD_W, animationDelay: `${index * 70}ms`, animationFillMode: 'both' }}
    >
      {/* 外观与左栏素材卡同一套（`CardPreview` + `CardMeta`）：3:2 满幅缩略图、底边细线、下面名字 + 元数据两行 */}
      <Card
        appearance="raised"
        padding="none"
        interactive
        className={cn('overflow-hidden transition-opacity', placed && 'pointer-events-none opacity-40')}
      >
        <button
          type="button"
          data-pick-card={panel.id}
          title={panel.id}
          onClick={onPlace}
          onMouseEnter={() => hint(true)}
          onMouseLeave={() => hint(false)}
          onFocus={() => hint(true)}
          onBlur={() => hint(false)}
          className="block w-full min-w-0 text-left outline-none"
        >
          <CardPreview>
            {src && (
              <img loading="lazy" src={src} alt="" draggable={false} className="h-full w-full object-contain p-1" />
            )}
            {abnormal && (
              <span
                data-card-status={cap.status}
                className="pointer-events-none absolute bottom-1.5 left-1.5 rounded-full bg-thumb px-1.5 type-meta text-paper-ink-2 shadow-thumb"
              >
                {statusLabel(cap.status)}
              </span>
            )}
          </CardPreview>
          <CardMeta
            name={name}
            selected={false}
            parts={[
              formatOf(panel),
              translate('measure.cmSize', { w: formatCm(panel.native_w_mm), h: formatCm(panel.native_h_mm) }),
            ]}
            used={0}
          />
        </button>
      </Card>
    </div>
  )
}
