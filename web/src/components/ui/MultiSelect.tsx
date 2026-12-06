import { useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { Check, ChevronDown } from './icons'
import { ICON_SIZE } from './Icon'
import { Popover } from './Popover'
import { SearchInput } from './SearchInput'
import { SELECT_CHEVRON, SELECT_ROW, SELECT_TRIGGER } from './Select'
import { cn } from '@/lib/utils'

export interface MultiSelectOption {
  value: string
  label: ReactNode
  /** 行右端的次级灰字（如峰值）；装饰性数字走 tabular-nums */
  hint?: string
  /** 这一项原生 title（长名字的全文、不可选的原因） */
  title?: string
  /** 不可选（置灰；已选中的不受它影响，仍可取消） */
  disabled?: boolean
  /** 筛选时比对的文字；`label` 不是纯文字时必须给 */
  searchText?: string
}

/** 比对用的规范形：不分大小写、不看空格 */
const norm = (s: string) => s.toLocaleLowerCase().replace(/\s+/g, '')

interface MultiSelectProps {
  /** 已确认的选择（顺序无关）；打开时拿它当草稿的起点 */
  values: string[]
  /**
   * 关闭浮层时选择有变化才调用，参数按 `options` 的顺序；浮层里当前的勾选正好是 `defaultValues` 而提交前不是缺省（`isDefault` 为假）时参数是 `null`
   * （= 恢复默认，调用方去掉自己的选择）
   */
  onCommit: (values: string[] | null) => void
  /** 缺省选中的那一组（顺序无关）：浮层里当前的勾选与它相同时「恢复默认」置灰 */
  defaultValues: string[]
  /** 已确认的选择此刻就是缺省（不是用户选的） */
  isDefault: boolean
  options: MultiSelectOption[]
  /** 最多选几个：到了之后未选项置灰 */
  max: number
  /** 至少选几个（默认 1）：只剩这么多时它们不可取消 */
  min?: number
  /**
   * 选择的**先后顺序**有意义（如排序点图按「第一个点名的列」排）：`onCommit` 的参数按点选顺序（已选的保持原位、新点的接在后面、取消的拿掉），不是 `options` 的顺序；
   * 只换了顺序（取消再点回来）也算有变化。不给 = 与从前相同（顺序无关、按 `options` 的顺序）
   */
  keepPickOrder?: boolean
  /** 收起时触发器里的文字：参数是此刻的已选个数（浮层打开期间是浮层里当前勾选的个数，关闭才提交） */
  triggerLabel: (count: number) => ReactNode
  /** 触发器的原生 title */
  title?: string
  ariaLabel: string
  /** 筛选框的可达名与占位 */
  searchLabel: string
  /** 筛空时的一句话 */
  emptyLabel: string
  /** 选项超过这么多个才给筛选框（缺省 12） */
  searchMin?: number
  /** 只剩 `min` 个时那几项的 title（说明为什么取消不了） */
  minTitle?: string
  /** 列表下方左侧的一句次级灰字（如「最多 8 个」） */
  note?: string
  /** 列表下方右侧的「恢复默认」：点了浮层里的勾选立刻回到 `defaultValues`（不关浮层、不发请求），关闭时才提交；已经是缺省时置灰 */
  resetLabel?: string
  /** 行右侧那一列（`hint`）的列头，固定在列表上方、右对齐；没有 hint 的列表不给 */
  hintHeader?: string
  disabled?: boolean
  /** 请求进行中：只给读屏（`aria-busy`），不改外观，免得这一行跳 */
  busy?: boolean
  className?: string
  /** 稳定的测试 / 定位锚点（落在触发器上） */
  dataAnchor?: string
}

/**
 * 多选下拉：触发器与 `Select` / `SearchSelect` 同一副（`SELECT_TRIGGER`），弹层是 `Popover` + 可滚动的多选列表（`role="listbox" aria-multiselectable`）。
 * 已选项是对勾（与单选下拉同一枚 `Check`，不是复选框）。
 *
 * 草稿与提交：浮层里的点选只改草稿，**关闭**（点外面 / Esc / 再点触发器）时选择有变化才 `onCommit` 一次，所以点十下也只发一次请求；
 * 浮层里的 `action` 例外，点了直接生效。键盘：焦点在搜索框（选项多时）或列表上，↑↓ / Home / End 移高亮，回车切换（列表上空格也行；
 * 搜索框里空格是打字），Esc 关闭。
 */
export function MultiSelect({
  values,
  onCommit,
  options,
  max,
  min = 1,
  keepPickOrder,
  triggerLabel,
  title,
  ariaLabel,
  searchLabel,
  emptyLabel,
  searchMin = 12,
  minTitle,
  note,
  resetLabel,
  hintHeader,
  defaultValues,
  isDefault,
  disabled,
  busy,
  className,
  dataAnchor,
}: MultiSelectProps) {
  const [open, setOpen] = useState(false)
  // 草稿住在 ref 里：关闭那一刻要读到最新的，而浮层内容（列表）关闭时已在卸载；`bump` 让触发器与「恢复默认」跟着草稿即时变
  const draft = useRef<Set<string>>(new Set(values))
  const [, bump] = useState(0)
  const sameSet = (a: Set<string>, b: string[]) => a.size === b.length && b.every((x) => a.has(x))

  const onOpenChange = (v: boolean) => {
    if (v) {
      draft.current = new Set(values)
    } else {
      const known = new Set(options.map((o) => o.value))
      const next = keepPickOrder ? [...draft.current].filter((v) => known.has(v)) : options.filter((o) => draft.current.has(o.value)).map((o) => o.value)
      if (next.length >= min) {
        if (!keepPickOrder && sameSet(draft.current, defaultValues)) {
          if (!isDefault) onCommit(null)
        } else if (keepPickOrder ? next.length !== values.length || next.some((v, i) => v !== values[i]) : !sameSet(draft.current, values)) onCommit(next)
      }
    }
    setOpen(v)
  }
  const shownCount = open ? draft.current.size : values.length

  return (
    <Popover
      open={open}
      onOpenChange={onOpenChange}
      align="start"
      width="trigger"
      ariaLabel={ariaLabel}
      // 浮层紧贴触发器、圆角收到 md：下一行（「目的」）的框只隔 4px，6px 的间距加 12px 的圆角会在浮层上缘两侧露出它的角
      offset={2}
      className="rounded-md"
      trigger={
        <button
          type="button"
          role="combobox"
          aria-expanded={open}
          aria-label={ariaLabel}
          aria-busy={busy || undefined}
          data-select-trigger
          data-multi-select-trigger={dataAnchor ?? ''}
          data-state={open ? 'open' : 'closed'}
          disabled={disabled}
          title={title}
          className={cn(SELECT_TRIGGER, className)}
        >
          <span className="min-w-0 flex-1 truncate text-left tabular-nums">{triggerLabel(shownCount)}</span>
          <ChevronDown size={ICON_SIZE.xs} className={SELECT_CHEVRON} />
        </button>
      }
    >
      <MultiList
        options={options}
        draft={draft}
        onDraft={() => bump((n) => n + 1)}
        defaultValues={defaultValues}
        hintHeader={hintHeader}
        max={max}
        min={min}
        ariaLabel={ariaLabel}
        searchLabel={searchLabel}
        emptyLabel={emptyLabel}
        searchMin={searchMin}
        minTitle={minTitle}
        note={note}
        resetLabel={resetLabel}
      />
    </Popover>
  )
}

/** 浮层内容：打开时才挂载，筛选词与高亮随关闭一起没了 */
function MultiList({
  options,
  draft,
  max,
  min,
  ariaLabel,
  searchLabel,
  emptyLabel,
  searchMin,
  minTitle,
  note,
  resetLabel,
  hintHeader,
  defaultValues,
  onDraft,
}: {
  options: MultiSelectOption[]
  draft: RefObject<Set<string>>
  onDraft: () => void
  defaultValues: string[]
  hintHeader?: string
  max: number
  min: number
  ariaLabel: string
  searchLabel: string
  emptyLabel: string
  searchMin: number
  minTitle?: string
  note?: string
  resetLabel?: string
}) {
  const uid = useId()
  const [query, setQuery] = useState('')
  const shown = useMemo(() => {
    const q = norm(query)
    if (!q) return options
    return options.filter((o) => norm(o.searchText ?? (typeof o.label === 'string' ? o.label : o.value)).includes(q))
  }, [options, query])
  const [active, setActive] = useState(() => Math.max(0, options.findIndex((o) => draft.current.has(o.value))))
  const listRef = useRef<HTMLDivElement>(null)
  const hasSearch = options.length > searchMin || query !== ''
  const count = draft.current.size

  useLayoutEffect(() => {
    listRef.current?.querySelector('[data-active]')?.scrollIntoView?.({ block: 'nearest' })
  }, [active, shown])

  const toggle = (o: MultiSelectOption | undefined) => {
    if (!o) return
    const set = draft.current
    if (set.has(o.value)) {
      if (set.size <= min) return
      set.delete(o.value)
    } else {
      if (o.disabled || set.size >= max) return
      set.add(o.value)
    }
    onDraft()
  }
  const atDefault = draft.current.size === defaultValues.length && defaultValues.every((x) => draft.current.has(x))
  const resetDraft = () => {
    draft.current.clear()
    for (const x of defaultValues) draft.current.add(x)
    onDraft()
  }

  const onKeyDown = (e: KeyboardEvent) => {
    // 输入法组字中：回车是确认候选词、方向键是在候选里选
    if (e.nativeEvent.isComposing || e.keyCode === 229) return
    const n = shown.length
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      if (n) setActive((a) => (Math.min(a, n - 1) + (e.key === 'ArrowDown' ? 1 : -1) + n) % n)
    } else if (e.key === 'Home' && e.target === listRef.current) {
      e.preventDefault()
      setActive(0)
    } else if (e.key === 'End' && e.target === listRef.current) {
      e.preventDefault()
      setActive(Math.max(0, n - 1))
    } else if (e.key === 'Enter' || (e.key === ' ' && e.target === listRef.current)) {
      // 底栏的「恢复默认」等按钮：回车 / 空格是它自己的原生激活，别拦下来改成切换高亮项
      if (e.target instanceof Element && e.target.closest('button')) return
      e.preventDefault()
      toggle(shown[Math.min(active, n - 1)])
    }
  }

  const idOf = (i: number) => `${uid}-opt-${i}`
  const activeIdx = Math.min(active, Math.max(0, shown.length - 1))
  const activeId = shown.length ? idOf(activeIdx) : undefined
  return (
    <div onKeyDown={onKeyDown} className="flex flex-col gap-1">
      {hasSearch && (
        <SearchInput
          data-multi-select-search
          value={query}
          onValueChange={(q) => {
            setQuery(q)
            setActive(0)
          }}
          onKeyDown={onKeyDown}
          role="searchbox"
          aria-label={searchLabel}
          aria-activedescendant={activeId}
          placeholder={searchLabel}
          autoComplete="off"
          spellCheck={false}
        />
      )}
      {hintHeader && (
        // 列头固定在列表上方（不随列表滚动）：右缘与行右侧数字列的右缘对齐（同为 pr-2）
        <div aria-hidden data-multi-select-hint-header className="flex h-5 items-center justify-end pr-2 text-xs text-ink-3">
          {hintHeader}
        </div>
      )}
      <div
        ref={listRef}
        role="listbox"
        aria-multiselectable="true"
        aria-label={ariaLabel}
        aria-activedescendant={activeId}
        tabIndex={0}
        className="max-h-66 overflow-y-auto outline-none"
      >
        {shown.map((o, i) => {
          const on = draft.current.has(o.value)
          // 置灰 = 没选上、且不让选（名字不合格 / 已到上限）；已选的从不置灰（只剩 min 个时它只是取消不了，title 说明）
          const blocked = !on && (o.disabled || count >= max)
          const pinned = on && count <= min
          return (
            <div
              key={o.value}
              id={idOf(i)}
              role="option"
              aria-selected={on}
              aria-disabled={blocked || pinned || undefined}
              data-multi-option={o.value}
              data-active={i === activeIdx ? '' : undefined}
              title={blocked ? (o.title ?? undefined) : pinned ? (minTitle ?? o.title) : o.title}
              // 焦点留在搜索框 / 列表上，点选不把它带走（否则键盘接不上）
              onMouseDown={(e) => e.preventDefault()}
              onPointerMove={() => setActive(i)}
              onClick={() => toggle(o)}
              className={cn(SELECT_ROW, 'data-[active]:bg-surface-hover', on && 'font-medium', blocked && 'text-ink-3')}
            >
              {on && (
                <span className="absolute left-1.5 flex items-center">
                  <Check size={ICON_SIZE.sm} />
                </span>
              )}
              <span className="min-w-0 flex-1 truncate">{o.label}</span>
              {o.hint && <span data-multi-hint className="min-w-8 shrink-0 pl-2 text-right text-xs font-normal tabular-nums text-ink-3">{o.hint}</span>}
            </div>
          )
        })}
        {shown.length === 0 && <div className="px-2 py-1.5 text-sm text-ink-3">{emptyLabel}</div>}
      </div>
      {(note || resetLabel) && (
        // 底栏：定高 36、与列表之间一条发丝线（出血到浮层两侧）；左右同一字号 text-xs，垂直居中；右侧文字右缘与行右侧数字列右缘对齐（都在浮层内缩 16px 处）
        <div data-multi-select-footer className="-mx-2 -mb-2 mt-1 flex h-9 items-center justify-between gap-2 border-t border-border px-2">
          <span className="min-w-0 truncate pl-2 text-xs text-ink-3">{note}</span>
          {resetLabel && (
            <button
              type="button"
              data-multi-select-action
              disabled={atDefault}
              onClick={resetDraft}
              className="h-6 shrink-0 rounded-md px-2 text-xs text-ink outline-none hover:bg-surface-hover focus-visible:focus-ring disabled:cursor-not-allowed disabled:text-ink-3 disabled:hover:bg-transparent"
            >
              {resetLabel}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
