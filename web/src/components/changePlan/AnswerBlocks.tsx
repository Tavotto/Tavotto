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
import { useState } from 'react'
import { Markdown } from '@/components/ai/Markdown'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Segmented } from '@/components/ui/Segmented'
import { Select } from '@/components/ui/Select'
import { Check as CheckIcon, ChevronRight, TriangleAlert, X } from '@/components/ui/icons'
import { listRowClass } from '@/components/ui/listRow'
import type { ChangePlanAnswer, ChangePlanAnswerField } from '@/lib/api'
import { cn } from '@/lib/utils'
import { cp } from './changePlanModel'

const STATUS = {
  // 通过的退到 ink-3，视觉重心留给不通过的行与数值
  ok: { Icon: CheckIcon, cls: 'text-ink-3' },
  warn: { Icon: TriangleAlert, cls: 'text-warn' },
  fail: { Icon: X, cls: 'text-danger' },
} as const

// 不是最新一轮（`onPick` 为空）：画成普通的行、不是按钮——旧回答只供回看，点它没有意义，也不画成置灰控件
function OptionRow({ title, detail, recommended, colors, gradient, onPick }: { title: string; detail: string; recommended?: boolean; colors?: string[]; gradient?: string | null; onPick?: () => void }) {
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
      <div className={cn(cls, 'py-1.5')} data-answer-option>
        {body}
      </div>
    )
  return (
    <button type="button" onClick={onPick} className={cn(listRowClass({ size: 'md' }), cls)} data-answer-option>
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

/** 「先问清」表单：改图助手的结构块与数据出图的提问共用（ADR 0245 第三期） */
export function AskForm({ fields, say, onSay }: { fields: ChangePlanAnswerField[]; say: string; onSay?: (t: string) => void }) {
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

export function AnswerBlocks({ answer, onSay, interactive }: { answer: ChangePlanAnswer; onSay?: (text: string) => void; interactive: boolean }) {
  const say = (t: string) => onSay?.(t)
  const off = !interactive || !onSay
  const main = answer.main
  const hasPrimary = main?.kind === 'ask'
  return (
    <div className="flex w-full flex-col gap-2" data-answer-blocks={main?.kind ?? 'lead'}>
      {answer.lead && <p className="type-reading font-medium text-ink">{answer.lead}</p>}
      {main?.kind === 'checks' && (
        <div className="divide-y divide-border border-y border-border">
          {main.items.map((c, i) => {
            const st = c.status ? STATUS[c.status] : undefined
            return (
              <div key={i} className="flex items-start gap-2 py-1.5" data-answer-check={c.status ?? 'none'}>
                {st ? <st.Icon size={ICON_SIZE.sm} className={cn('mt-[2px] shrink-0', st.cls)} /> : <span className="size-4 shrink-0" />}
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
            <OptionRow key={i} title={o.title} detail={o.detail} recommended={o.recommended} onPick={off ? undefined : () => say(o.say)} />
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
      {main?.kind === 'ask' && <AskForm fields={main.fields} say={main.say} onSay={off ? undefined : say} />}
      {main?.kind === 'text' && (
        <div className="flex flex-col gap-2">
          <Markdown text={main.text} />
        </div>
      )}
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
