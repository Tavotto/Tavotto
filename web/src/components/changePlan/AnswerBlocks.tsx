/**
 * 改图助手「提问」回答的结构块（ADR 0245）：后端 `answerblocks.clean` 规整过的 `answer` → 一句结论 + 至多一块主体 + 下一步 + 出处。
 *
 * 只画、不判断：条目、默认值、配色的名称与色值都由后端定（前端不查第二份配色目录）。可点的东西（方案行、配色、下一步、表单「确定」）
 * 一律只把一句话交给 `onSay`——等于用户自己说了那句话，之后照常出修改方案卡、应用、一步撤销；结构块本身不改图。
 * 不是最新一轮的回答（`interactive` 为假）照样显示，但不可点。
 *
 * 版式守设计宪法第十八节：回答是阅读面不装卡；正文 `type-reading`；整段至多一颗实心主按钮；状态只用图标颜色，不用底色块与左侧竖线。
 */
import { colormapGradient } from '@/components/inspector/controls/colormapStops'
import { useEffect, useRef, useState } from 'react'
import { Markdown } from '@/components/ai/Markdown'
import { Badge } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { NumberField } from '@/components/ui/Input'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { Segmented } from '@/components/ui/Segmented'
import { Select } from '@/components/ui/Select'
import { Check as CheckIcon, ChevronRight, Minus, Plus, TriangleAlert, X } from '@/components/ui/icons'
import { listRowClass } from '@/components/ui/listRow'
import type { ChangePlanAnswer, ChangePlanAnswerField, ChangePlanAnswerTune } from '@/lib/api'
import { useInteractionStore } from '@/store/interactionStore'
import { useUiStore } from '@/store/uiStore'
import { cn } from '@/lib/utils'
import { AnswerSketch } from './answerSketches'
import { cp } from './changePlanModel'

const STATUS = {
  // 通过的退到 ink-3，视觉重心留给不通过的行与数值
  ok: { Icon: CheckIcon, cls: 'text-ink-3' },
  warn: { Icon: TriangleAlert, cls: 'text-warn' },
  fail: { Icon: X, cls: 'text-danger' },
} as const

// 不是最新一轮（`onPick` 为空）：画成普通的行、不是按钮——旧回答只供回看，点它没有意义，也不画成置灰控件
function OptionRow({ title, detail, recommended, colors, gradient, onPick, point }: { title: string; detail: string; recommended?: boolean; colors?: string[]; gradient?: string | null; onPick?: () => void; point?: PointProps }) {
  const body = (
    <>
      <span className="flex items-center gap-2">
        <span className="type-reading font-medium text-ink">{title}</span>
        {recommended && (
          <Badge tone="accent" data-answer-recommended>
            {cp('answer.recommended')}
          </Badge>
        )}
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          {gradient && <span className="h-3 w-16 rounded-xs inset-ring inset-ring-border" style={{ background: gradient }} aria-hidden />}
          {colors && colors.length > 0 && (
            <span className="flex gap-0.5" aria-hidden>
              {colors.map((c, i) => (
                <span key={i} className="size-3 rounded-xs inset-ring inset-ring-border" style={{ background: c }} />
              ))}
            </span>
          )}
          {onPick && <ChevronRight size={ICON_SIZE.xs} className="text-ink-faint" />}
        </span>
      </span>
      {detail && <span className="type-caption">{detail}</span>}
    </>
  )
  const cls = '-mx-1 flex w-[calc(100%+8px)] flex-col items-stretch gap-1 px-1 text-left'
  if (!onPick)
    return (
      <div className={cn(cls, 'py-1.5')} data-answer-option {...point}>
        {body}
      </div>
    )
  return (
    <button type="button" onClick={onPick} className={cn(listRowClass({ size: 'md' }), cls)} data-answer-option {...point}>
      {body}
    </button>
  )
}

// `onChange` 为空 = 不是最新一轮：只写出默认值，不画控件
function Field({ f, value, onChange }: { f: ChangePlanAnswerField; value: string; onChange?: (v: string) => void }) {
  const short = f.options.length <= 3 && f.options.every((o) => o.length <= 8)
  return (
    <div className="flex min-h-7 items-center gap-2" data-answer-field>
      {/* 参数名不截断（ADR 0245 纠正不丢字）：长了就换行 */}
      <span className="type-body w-16 shrink-0 break-words text-ink-2">
        {f.label}
      </span>
      <div className="min-w-0 flex-1">
        {f.options.length === 1 || !onChange ? (
          // 只有一个选项：不是问题，只是告诉用户「用的是它」
          <span className="type-control text-ink">{onChange ? f.options[0] : value}</span>
        ) : short ? (
          <Segmented value={value} onChange={onChange} items={f.options.map((o) => ({ value: o, label: o }))} ariaLabel={f.label} />
        ) : (
          <Select value={value} onChange={onChange} options={f.options.map((o) => ({ value: o, label: o }))} ariaLabel={f.label} className="w-full" />
        )}
      </div>
    </div>
  )
}

function Ask({ fields, say, onSay }: { fields: ChangePlanAnswerField[]; say: string; onSay?: (t: string) => void }) {
  const [values, setValues] = useState<string[]>(() => fields.map((f) => f.initial))
  const submit = () => {
    const picked = fields.map((f, i) => `${f.label}：${values[i]}`).join('；')
    onSay?.(say ? `${say}（${picked}）` : picked)
  }
  return (
    <div className="flex flex-col gap-1.5 py-1" role="group" data-answer-ask>
      {fields.map((f, i) => (
        <Field key={f.label} f={f} value={values[i]} onChange={onSay ? (v) => setValues((old) => old.map((x, j) => (j === i ? v : x))) : undefined} />
      ))}
      {onSay && (
        <div className="pt-1">
          <Button variant="primary" onClick={submit} data-answer-submit>
            {cp('answer.confirm')}
          </Button>
        </div>
      )}
    </div>
  )
}

type PointProps = { onMouseEnter: () => void; onMouseLeave: () => void; onFocus: () => void; onBlur: () => void; 'data-answer-point': string }

/**
 * 指向图中元素（第二期）：行上带 gid（后端只放当前元素表里的）时，鼠标停上 / 键盘聚焦 = 画布上那个元素的悬停框（同画布自己的 hover）。
 * 只在回答所属的那张图正处于图内编辑时才指；离开、卸载时收回自己设的那一个，不动别人的。
 */
function usePoint(panelId: string | undefined) {
  const mine = useRef<string | null>(null)
  useEffect(
    () => () => {
      if (mine.current && useInteractionStore.getState().hoverGid === mine.current) useInteractionStore.getState().setHoverGid(null)
    },
    [],
  )
  return (gid: string | undefined): PointProps | undefined => {
    if (!gid || !panelId) return undefined
    const on = () => {
      if (useUiStore.getState().elementPanelId !== panelId) return
      mine.current = gid
      useInteractionStore.getState().setHoverGid(gid)
    }
    const off = () => {
      if (mine.current && useInteractionStore.getState().hoverGid === mine.current) useInteractionStore.getState().setHoverGid(null)
      mine.current = null
    }
    return { onMouseEnter: on, onMouseLeave: off, onFocus: on, onBlur: off, 'data-answer-point': gid }
  }
}

const fmt = (v: number) => String(Math.round(v * 100) / 100)
const stepOf = (t: ChangePlanAnswerTune) => (t.unit === 'mm' ? 1 : 0.5)

// 可调数值（第二期）：建议值进步进框，可再调；右边是真实大小的样字 / 线；「确定」把调好的值接在那句话后面发回助手
function Tune({ items, say, onSay }: { items: ChangePlanAnswerTune[]; say: string; onSay?: (t: string) => void }) {
  const [values, setValues] = useState<number[]>(() => items.map((t) => t.to))
  const submit = () => {
    const picked = items.map((t, i) => `${t.label}：${fmt(values[i])}${t.unit ? ` ${t.unit}` : ''}`).join('；')
    onSay?.(say ? `${say}（${picked}）` : picked)
  }
  return (
    <div className="flex flex-col gap-1.5 py-1" role="group" data-answer-tune>
      {items.map((t, i) => (
        <div key={i} className="flex min-h-7 items-center gap-2" data-answer-tune-row>
          <span className="type-body w-16 shrink-0 break-words text-ink-2">{t.label}</span>
          <span className="type-meta w-14 shrink-0 text-right">{t.from !== undefined ? `${fmt(t.from)}${t.unit ? ` ${t.unit}` : ''} →` : ''}</span>
          {onSay ? (
            <span className="flex items-center gap-0.5">
              <IconButton label={cp('answer.tuneDown')} iconSize="sm" variant="ghost" onClick={() => setValues((old) => old.map((x, j) => (j === i ? Math.max(0, x - stepOf(t)) : x)))} data-answer-tune-down>
                <Minus size={ICON_SIZE.sm} />
              </IconButton>
              <NumberField
                value={values[i]}
                onChange={(v) => setValues((old) => old.map((x, j) => (j === i ? v : x)))}
                step={stepOf(t)}
                min={0}
                max={t.unit === 'mm' ? 500 : 100}
                precision={2}
                unit={t.unit || undefined}
                ariaLabel={t.label}
                className="w-20"
              />
              <IconButton label={cp('answer.tuneUp')} iconSize="sm" variant="ghost" onClick={() => setValues((old) => old.map((x, j) => (j === i ? x + stepOf(t) : x)))} data-answer-tune-up>
                <Plus size={ICON_SIZE.sm} />
              </IconButton>
            </span>
          ) : (
            <span className="type-number text-ink">{fmt(t.to)}{t.unit ? ` ${t.unit}` : ''}</span>
          )}
          {/* 样字 / 样线紧挨着步进框：调数 → 旁边跟着变（agy 审后） */}
          <span className="ml-3 flex h-7 min-w-10 shrink-0 items-center" aria-hidden>
            {t.sample === 'text' && t.unit === 'pt' && <span className="leading-none text-ink" style={{ fontSize: `${values[i]}pt` }}>{cp('answer.tuneSample')}</span>}
            {t.sample === 'line' && t.unit === 'pt' && <span className="w-10 rounded-full bg-ink" style={{ height: `${values[i]}pt` }} />}
          </span>
        </div>
      ))}
      {onSay && (
        <div className="pt-1">
          <Button variant="primary" onClick={submit} data-answer-submit>
            {cp('answer.confirm')}
          </Button>
        </div>
      )}
    </div>
  )
}

export function AnswerBlocks({ answer, onSay, interactive, panelId }: { answer: ChangePlanAnswer; onSay?: (text: string) => void; interactive: boolean; panelId?: string }) {
  const point = usePoint(panelId)
  const say = (t: string) => onSay?.(t)
  const off = !interactive || !onSay
  const main = answer.main
  const hasPrimary = main?.kind === 'ask' || main?.kind === 'tune'
  return (
    <div className="flex w-full flex-col gap-2" data-answer-blocks={main?.kind ?? 'lead'}>
      {answer.lead && <p className="type-reading font-medium text-ink">{answer.lead}</p>}
      {main?.kind === 'checks' && (
        <div className="divide-y divide-border border-y border-border">
          {main.items.map((c, i) => {
            const st = c.status ? STATUS[c.status] : undefined
            const pt = point(c.gid)
            return (
              <div key={i} className={cn('flex items-start gap-2 py-1.5', pt && 'rounded-sm outline-none focus-visible:focus-ring')} data-answer-check={c.status ?? 'none'} tabIndex={pt ? 0 : undefined} {...pt}>
                {st ? (
                  <IconSlot className="text-sm">
                    <st.Icon size={ICON_SIZE.sm} className={st.cls} />
                  </IconSlot>
                ) : (
                  <span className="size-4 shrink-0" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline gap-2">
                    <span className="type-body text-ink">{c.label}</span>
                    <span className="type-number ml-auto shrink-0 text-ink-2">{c.value}</span>
                  </div>
                  {c.hint && <div className="type-meta mt-0.5">{c.hint}</div>}
                </div>
              </div>
            )
          })}
        </div>
      )}
      {main?.kind === 'options' && (
        <div className="flex flex-col">
          {main.items.map((o, i) => (
            <OptionRow key={i} title={o.title} detail={o.detail} recommended={o.recommended} onPick={off ? undefined : () => say(o.say)} point={point(o.gid)} />
          ))}
        </div>
      )}
      {main?.kind === 'palettes' && (
        <div className="flex flex-col">
          {main.items.map((p) => (
            // 点一套 = 用户说「换成这套」，色值写进话里：助手按这几个颜色出方案卡
            <OptionRow key={p.id} title={p.name} detail={p.why} recommended={p.recommended} colors={p.colors} onPick={off ? undefined : () => say(cp('answer.usePalette', { name: p.name, colors: p.colors.join('、') }))} />
          ))}
        </div>
      )}
      {main?.kind === 'colormaps' && (
        <div className="flex flex-col">
          {main.items.map((c) => (
            // 点一条 = 用户说「把色条的色带换成 X」：助手按名字改色图（色图名就是 matplotlib 的名字，原样写进话里）
            <OptionRow key={c.id} title={c.id} detail={c.why} recommended={c.recommended} gradient={colormapGradient(c.id)} onPick={off ? undefined : () => say(cp('answer.useColormap', { name: c.id }))} />
          ))}
        </div>
      )}
      {main?.kind === 'ask' && <Ask fields={main.fields} say={main.say} onSay={off ? undefined : say} />}
      {main?.kind === 'tune' && <Tune items={main.items} say={main.say} onSay={off ? undefined : say} />}
      {main?.kind === 'text' && (
        <div className="flex flex-col gap-2">
          <Markdown text={main.text} />
        </div>
      )}
      {answer.sketch && (!main || main.kind === 'text') && <AnswerSketch id={answer.sketch} />}
      {/* 下一步按钮只在最新一轮出现：旧回答里的下一步已经过时，不留置灰按钮 */}
      {!off && answer.next && answer.next.length > 0 && (
        <div className="flex flex-wrap gap-1.5 pt-2" data-answer-next>
          {answer.next.map((n, i) => (
            <Button key={i} variant={!hasPrimary && i === 0 ? 'primary' : 'secondary'} onClick={() => say(n.say)}>
              {n.label}
            </Button>
          ))}
        </div>
      )}
      {answer.note && <p className="type-caption">{answer.note}</p>}
    </div>
  )
}
