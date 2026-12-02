import { useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { Button } from './Button'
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
  /** 关闭浮层时选择有变化才调用，参数按 `options` 的顺序；点浮层里的 `action` 不走这里 */
  onCommit: (values: string[]) => void
  options: MultiSelectOption[]
  /** 最多选几个：到了之后未选项置灰 */
  max: number
  /** 至少选几个（默认 1）：只剩这么多时它们不可取消 */
  min?: number
  /** 收起时触发器里的文字 */
  triggerLabel: ReactNode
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
  /** 列表下方右侧的一个操作（如「恢复默认」）：点了直接生效并关闭，不看草稿 */
  action?: { label: string; disabled?: boolean; onClick: () => void }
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
  triggerLabel,
  title,
  ariaLabel,
  searchLabel,
  emptyLabel,
  searchMin = 12,
  minTitle,
  note,
  action,
  disabled,
  busy,
  className,
  dataAnchor,
}: MultiSelectProps) {
  const [open, setOpen] = useState(false)
  // 草稿住在 ref 里：关闭那一刻要读到最新的，而浮层内容（列表）关闭时已在卸载
  const draft = useRef<Set<string>>(new Set(values))
  const skipCommit = useRef(false)

  const onOpenChange = (v: boolean) => {
    if (v) {
      draft.current = new Set(values)
      skipCommit.current = false
    } else if (!skipCommit.current) {
      const next = options.filter((o) => draft.current.has(o.value)).map((o) => o.value)
      const same = next.length === values.length && values.every((x) => draft.current.has(x))
      if (!same && next.length >= min) onCommit(next)
    }
    setOpen(v)
  }

  return (
    <Popover
      open={open}
      onOpenChange={onOpenChange}
      align="start"
      width="trigger"
      ariaLabel={ariaLabel}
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
          <span className="min-w-0 flex-1 truncate text-left">{triggerLabel}</span>
          <ChevronDown size={ICON_SIZE.xs} className={SELECT_CHEVRON} />
        </button>
      }
    >
      <MultiList
        options={options}
        draft={draft}
        max={max}
        min={min}
        ariaLabel={ariaLabel}
        searchLabel={searchLabel}
        emptyLabel={emptyLabel}
        searchMin={searchMin}
        minTitle={minTitle}
        note={note}
        action={
          action
            ? {
                ...action,
                onClick: () => {
                  skipCommit.current = true
                  setOpen(false)
                  action.onClick()
                },
              }
            : undefined
        }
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
  action,
}: {
  options: MultiSelectOption[]
  draft: RefObject<Set<string>>
  max: number
  min: number
  ariaLabel: string
  searchLabel: string
  emptyLabel: string
  searchMin: number
  minTitle?: string
  note?: string
  action?: { label: string; disabled?: boolean; onClick: () => void }
}) {
  const uid = useId()
  const [query, setQuery] = useState('')
  const [, bump] = useState(0)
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
    bump((n) => n + 1)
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
      <div
        ref={listRef}
        role="listbox"
        aria-multiselectable="true"
        aria-label={ariaLabel}
        aria-activedescendant={activeId}
        tabIndex={0}
        className="max-h-72 overflow-y-auto outline-none"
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
              className={cn(SELECT_ROW, 'data-[active]:bg-surface-hover', on && 'font-medium', blocked && 'opacity-40')}
            >
              {on && (
                <span className="absolute left-1.5 flex items-center">
                  <Check size={ICON_SIZE.sm} />
                </span>
              )}
              <span className="min-w-0 flex-1 truncate">{o.label}</span>
              {o.hint && <span className="shrink-0 pl-2 text-xs font-normal tabular-nums text-ink-3">{o.hint}</span>}
            </div>
          )
        })}
        {shown.length === 0 && <div className="px-2 py-1.5 text-sm text-ink-3">{emptyLabel}</div>}
      </div>
      {(note || action) && (
        <div className="flex h-7 items-center justify-between gap-2 pl-2">
          <span className="min-w-0 truncate text-xs text-ink-3">{note}</span>
          {action && (
            <Button size="sm" data-multi-select-action disabled={action.disabled} onClick={action.onClick} className="-mr-1 shrink-0">
              {action.label}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
