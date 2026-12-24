import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from 'react'
import { t } from '@/i18n'
import { normalizeHex, pushRecentColor, useColorFieldHost, useRecentColors } from './colorPalette'
import { ChevronRight } from './icons'
import { ICON_SIZE } from './Icon'
import { Popover } from './Popover'
import { DURATION } from '@/lib/motion'
import { cn } from '@/lib/utils'
import {
  FIELD_BOX as BOX_CLASS,
  FIELD_DISABLED as BOX_DISABLED,
  FIELD_FOCUS as BOX_FOCUS,
  FIELD_FOCUS_WITHIN as BOX_FOCUS_WITHIN,
  FIELD_INVALID as BOX_INVALID,
} from './fieldBox'

/**
 * 输入框的「框」在 `fieldBox.ts`（全站一份）：单独的 `TextInput` 直接把它画在 `<input>`
 * 上；带后缀的输入框把它画在外壳上、里面的 `<input>` 透明——两种形态同一套状态。
 */

export interface TextInputProps extends InputHTMLAttributes<HTMLInputElement> {
  /** 校验不过：红边 + `aria-invalid`；错误文案由调用方用 `aria-describedby` 指过去 */
  invalid?: boolean
  /**
   * 框内后缀：`[ 393.7      mm ]`——单位坐在框里、靠右，与数字形成稳定结构，
   * 而不是 `[393.7] mm` 那样漂在框外。给了它输入文字自动右对齐（数字的读法）；
   * 要左对齐传 `align="left"`。
   */
  suffix?: ReactNode
  align?: 'left' | 'right'
}

export const TextInput = forwardRef<HTMLInputElement, TextInputProps>(function TextInput(
  { className, invalid, suffix, align, disabled, ...props },
  ref,
) {
  const alignRight = align === 'right' || (align == null && suffix != null)
  if (suffix == null) {
    return (
      <input
        ref={ref}
        disabled={disabled}
        aria-invalid={invalid || undefined}
        className={cn(
          'h-7 w-full min-w-0 px-2 placeholder:text-ink-3 outline-none',
          BOX_CLASS,
          BOX_FOCUS,
          alignRight && 'text-right tabular-nums',
          invalid && BOX_INVALID,
          disabled && BOX_DISABLED,
          className,
        )}
        {...props}
      />
    )
  }
  return (
    // 外壳是「框」，输入框透明：hover / focus 状态挂在外壳上，后缀也在框里
    <span
      className={cn(
        'flex h-7 w-full min-w-0 items-center',
        BOX_CLASS,
        BOX_FOCUS_WITHIN,
        invalid && BOX_INVALID,
        disabled && BOX_DISABLED,
        className,
      )}
    >
      <input
        ref={ref}
        disabled={disabled}
        aria-invalid={invalid || undefined}
        className={cn(
          'h-full min-w-0 flex-1 bg-transparent pl-2 pr-1 text-inherit placeholder:text-ink-3 outline-none',
          alignRight && 'text-right tabular-nums',
        )}
        {...props}
      />
      <span className="shrink-0 select-none whitespace-nowrap pr-2 text-ink-3">{suffix}</span>
    </span>
  )
})

/**
 * TextInput 的多行版：样式同源，供可含换行的文本字段（如图内文字）使用。
 *
 * **名字是类型必填的**（与 `Toggle` / `ColorField` 同一条纪律）。`<textarea>` 不像
 * `<input>` 那样常被 `<label htmlFor>` 指着——属性栏里它坐在 `Row` 的标签列旁边，
 * 那句标签是个 `<span>`，不给它取名；axe 在属性页签上报的正是这一条 `label`
 * critical（2026-09-12 critique），而 e2e 门禁当时只扫画布页签所以没看见。
 * 两种给法二选一：`aria-labelledby` 指向可见标签的 id；`aria-label` 要传渲染那句
 * 可见文字的**同一个表达式**，别另写一句同义的。
 *
 * **高度跟着内容走**（2026-09-14 二审 A1）：此前三个调用点各自 `rows={text.split('\n').length}`
 * ——只数硬换行。图例名 `Catalyst (k = 0.125 $\mathrm{min^{-1}}$)` 是一行源码、两行显示，
 * 于是第二行被裁掉只剩字顶（实测 scrollHeight 40 / clientHeight 24），用户看不全也编辑不到。
 * 现在按 `scrollHeight` 自适应，封顶 `maxRows` 行后内部滚动；`rows` 只是没有 JS 时的起点。
 * 用 JS 而不用 `field-sizing: content`：桌面壳是 WKWebView，那条 CSS 在那里还没有。
 */
type TextAreaName =
  | { 'aria-label': string; 'aria-labelledby'?: never }
  | { 'aria-labelledby': string; 'aria-label'?: never }

/** 最多长到几行；再多就在框内滚动。默认 4：属性栏一格的合理上限 */
const TEXTAREA_MAX_ROWS = 4

/**
 * 把 textarea 的高度调到正好装下内容（不超过 maxRows 行）。
 * jsdom 里 scrollHeight 恒为 0、行高读不出数——那就什么都不动，保持 `rows` 的起点。
 */
export function fitTextAreaHeight(el: HTMLTextAreaElement, maxRows: number): void {
  const cs = getComputedStyle(el)
  const line = parseFloat(cs.lineHeight)
  if (!Number.isFinite(line) || line <= 0) return
  const chrome =
    parseFloat(cs.paddingTop) +
    parseFloat(cs.paddingBottom) +
    parseFloat(cs.borderTopWidth) +
    parseFloat(cs.borderBottomWidth)
  const max = line * maxRows + chrome
  // 先收到最小，scrollHeight 才是「内容真正需要的高度」而不是「上一次的高度」
  el.style.height = 'auto'
  const need = el.scrollHeight
  if (need <= 0) {
    el.style.height = ''
    return
  }
  el.style.height = `${Math.min(need, max)}px`
  el.style.overflowY = need > max ? 'auto' : 'hidden'
}

export const TextArea = forwardRef<
  HTMLTextAreaElement,
  Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'aria-label' | 'aria-labelledby'> &
    TextAreaName & { maxRows?: number }
>(function TextArea({ className, maxRows = TEXTAREA_MAX_ROWS, rows = 1, value, ...props }, ref) {
  const inner = useRef<HTMLTextAreaElement | null>(null)
  // 值变了（包括受控更新、撤销、换选中对象）就重新量一次；不只在 onChange 里量
  useLayoutEffect(() => {
    if (inner.current) fitTextAreaHeight(inner.current, maxRows)
  }, [value, maxRows])
  return (
    <textarea
      ref={(node) => {
        inner.current = node
        if (typeof ref === 'function') ref(node)
        else if (ref) ref.current = node
      }}
      rows={rows}
      value={value}
      className={cn(
        'w-full min-w-0 resize-none px-2 py-1.5 leading-relaxed',
        BOX_CLASS,
        BOX_FOCUS,
        'placeholder:text-ink-3 outline-none',
        className,
      )}
      {...props}
    />
  )
})

/** 停笔多久自动生效（`commitOnIdle`） */
export const IDLE_COMMIT_MS = 600

interface NumberFieldProps {
  value: number
  onChange: (v: number) => void
  /** 手输后按回车或离开输入框是一次定稿；方向键和拖动仍可连续调值。 */
  onSubmitValue?: (v: number) => void
  /** 拖动 / 方向键的步长 */
  step?: number
  min?: number
  max?: number
  /** 小数位，仅影响显示 */
  precision?: number
  prefix?: ReactNode
  /**
   * 前缀坐进框里（2026-09-15 打磨批次 C）：只给单字符 / 符号的几何标记（X / Y / W / H、θ）——
   * 框外的灰色单字母读作与框无关的孤立字符，Figma / Sketch 的几何字段都是「字母 + 数字 + 单位」
   * 在同一个框里。词语前缀（「字号」）仍放框外，那是行首的说明文字。仍可横向拖动改数。
   */
  prefixInside?: boolean
  /**
   * 框内单位：`[ 393.7      mm ]`。数字右对齐、单位靠右坐在同一个框里，
   * 一列数字框的单位就排成一条稳定的竖线（Design Constitution 第五节）。
   * 框外的 `suffix`（`[393.7] mm`）是 1.0 前的形态，2026-09-11 全部迁完后删掉——
   * 单位漂在框外是「控件漂在空白里」的最小形态，新代码没有这个选项。
   */
  unit?: ReactNode
  /** 撑满所在格：框吃掉剩余宽度（X / Y / W / H 这类网格里的字段），默认只包住数字 */
  fill?: boolean
  /**
   * 占所在行的一半宽（属性栏行网格的「半列」档，2026-10-07 设计审计 §9.2 P0-2）：
   * 控件只有 full（`fill`）/ half 两档，数字框不再按内容各定一个宽。
   */
  half?: boolean
  disabled?: boolean
  /** 多选且取值不一致：留空并显示占位符，而不是谎报一个数 */
  mixed?: boolean
  /**
   * `mixed` 时的占位文字，缺省「多个值」。留空的原因不是「几处不一样」时换掉它：设置 › 样式页
   * 里留空是「这份样式没管这一项」，写「多个值」就是在说一件不存在的事
   */
  mixedPlaceholder?: string
  /**
   * 给了它，清空框就是一个值：「这一项回到没设置」（设置 › 样式页，删掉这个键，不写 0）。
   * 清空后 Enter / 失焦提交；框本来就是空的（`mixed`，比如样式里写着一个认不出的数）时，
   * 在空框里按 Backspace / Delete 也算。不给时空框照旧还原（属性页：数不能「没有」）
   */
  onClear?: () => void
  /**
   * 停笔自动生效（新手夜跑 n7，2026-12-21 维护者批）：敲完数字不回车也不失焦时，停 `IDLE_COMMIT_MS`
   * 后若数值合法（是数、落在 min / max 之内、与当前显示不同）就提交一次；敲到一半的中间值
   * （要敲 18 先出现的 1，低于 min 时）不提交。Enter / 失焦仍然立即提交。
   * 一轮编辑里的多次自动生效包在同一对 `onScrubStart` / `onScrubEnd` 里，撤销只算一步。
   * 默认关：只给字号这类「数字 + 单位」的属性字段打开，几何 / 数组 / 设置里的数字框行为不变。
   */
  commitOnIdle?: boolean
  /** ⇧ 时步长乘几（方向键与拖标签同一个）；缺省 10 */
  shiftMult?: number
  className?: string
  title?: string
  /** 无障碍名。缺省时从字符串 prefix/unit 推导（"X (mm)"）；prefix 不是
   *  字符串又不给这个的话，屏幕阅读器只会念「编辑文本」——axe critical */
  ariaLabel?: string
  /** 拖动改数时把连续修改合并成一条撤销记录 */
  onScrubStart?: () => void
  onScrubEnd?: () => void
  /** 只预览的几何控件在系统取消 / Esc / 卸载时丢弃本轮；缺省仍正常收尾已有事务。 */
  onScrubCancel?: () => void
  /** 中性的稳定定位属性（data-inspector-prop）——测试与引导用，不进业务逻辑 */
  dataProp?: string
  /** Esc 还原框内文字并失焦之后通知上层（框自己已 stopPropagation，外层的键盘监听收不到）。缺省无事发生 */
  onEscape?: () => void
}

/**
 * 紧凑数值输入：等宽字体，前缀标签可横向拖动改数（Figma 手感），
 * Enter/失焦提交，Esc 还原。
 */
export function NumberField({
  value,
  onChange,
  onSubmitValue,
  step = 1,
  min = -100000,
  max = 100000,
  precision = 1,
  prefix,
  prefixInside,
  unit,
  fill,
  half,
  disabled,
  mixed,
  mixedPlaceholder,
  onClear,
  shiftMult = 10,
  className,
  title,
  ariaLabel,
  onScrubStart,
  onScrubEnd,
  onScrubCancel,
  dataProp,
  onEscape,
  commitOnIdle,
}: NumberFieldProps) {
  const unitText = typeof unit === 'string' && unit ? unit : ''
  const derivedLabel =
    ariaLabel ??
    (typeof prefix === 'string' && prefix
      ? unitText
        ? `${prefix} (${unitText})`
        : prefix
      : (title ?? undefined))
  const [text, setText] = useState('')
  const [focused, setFocused] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  // Enter / Esc 自己决定提交与否，随后的 blur 不能再提交一次：
  // 重复提交会让每次输入多压一条撤销记录，Esc 也会变成「还原后又写回去」
  const skipBlurSubmit = useRef(false)
  const cancelScrub = useRef<(() => void) | null>(null)
  useEffect(() => () => cancelScrub.current?.(), [])
  // 停笔自动生效：计时器与「这一轮编辑是否已开事务」。回调放 ref，计时器触发时读的是最新的一份
  const idleTimer = useRef<number | undefined>(undefined)
  const sessionOpen = useRef(false)
  const live = useRef({ onChange, onScrubStart, onScrubEnd })
  live.current = { onChange, onScrubStart, onScrubEnd }
  const endSession = () => {
    window.clearTimeout(idleTimer.current)
    if (!sessionOpen.current) return
    sessionOpen.current = false
    if (inputRef.current) delete inputRef.current.dataset.idleSession
    live.current.onScrubEnd?.()
  }
  useEffect(
    () => () => {
      window.clearTimeout(idleTimer.current)
      if (sessionOpen.current) {
        sessionOpen.current = false
        live.current.onScrubEnd?.()
      }
    },
    [],
  )

  const display = mixed
    ? ''
    : Number.isFinite(value)
      ? String(Number(value.toFixed(precision)))
      : ''

  /** 框里只有占位的「多个值」：后面不跟单位；开始输入就回来 */
  const blankMixed = !!mixed && !text

  useEffect(() => {
    if (!focused) setText(display)
  }, [display, focused])

  const clampVal = useCallback(
    (v: number) => Math.min(max, Math.max(min, v)),
    [min, max],
  )
  // 提交的值被钳到上下界时框闪一下 warn（二审 E6）：此前输入 20 回车静默变成 12，
  // 用户不知道是自己按错还是有上限。只是边框颜色一次来回（slow 档），不摆动、不弹
  const [clamped, setClamped] = useState(false)
  const clampTimer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(clampTimer.current), [])
  const commit = (v: number, write = onChange) => {
    const next = clampVal(v)
    if (next !== v) {
      setClamped(true)
      window.clearTimeout(clampTimer.current)
      clampTimer.current = window.setTimeout(() => setClamped(false), DURATION.slow * 2)
    }
    write(next)
    return next
  }

  const scheduleIdleCommit = (typed: string) => {
    window.clearTimeout(idleTimer.current)
    if (!commitOnIdle) return
    idleTimer.current = window.setTimeout(() => {
      // 读到点时框里**此刻**的字；和敲下时不一样（别的路径改过它）就作废，不把旧草稿写进文档
      const raw = inputRef.current?.value ?? typed
      if (raw !== typed) return
      const parsed = Number(raw)
      if (raw.trim() === '' || !Number.isFinite(parsed) || parsed < min || parsed > max) return
      if (String(Number(parsed.toFixed(precision))) === display) return
      if (!sessionOpen.current) {
        sessionOpen.current = true
        // 标记给手势的安静计时看：这轮编辑由输入框自己收尾（Enter / 失焦），不按 450 ms 切成几步
        if (inputRef.current) inputRef.current.dataset.idleSession = 'open'
        live.current.onScrubStart?.()
      }
      live.current.onChange(parsed)
    }, IDLE_COMMIT_MS)
  }

  const submit = (raw: string) => {
    // 原文没动过就不提交：键盘用户 Tab 路过一个输入框（聚焦→失焦）不该
    // 产生 onChange——上层会把它记成一条“修改”历史，撤销时表现为
    // 「按了没反应」（issue #37 的纯键盘闭环实测撞见）。
    if (onClear && raw.trim() === '' && raw !== display) {
      onClear()
      return
    }
    if (raw === display) return
    const parsed = Number(raw)
    if (raw.trim() !== '' && Number.isFinite(parsed)) commit(parsed, onSubmitValue)
    else setText(display)
  }

  const startScrub = (e: React.PointerEvent) => {
    if (disabled) return
    e.preventDefault()
    window.clearTimeout(idleTimer.current) // 拖动改数接手：挂着的自动提交不再生效
    cancelScrub.current?.()
    const startX = e.clientX
    const startVal = value
    const target = e.currentTarget as HTMLElement
    target.setPointerCapture(e.pointerId)
    let moved = false
    let done = false

    const move = (ev: PointerEvent) => {
      const dx = ev.clientX - startX
      if (Math.abs(dx) < 2 && !moved) return
      if (!moved) onScrubStart?.()
      moved = true
      const mult = ev.shiftKey ? shiftMult : ev.altKey ? 0.1 : 1
      onChange(clampVal(startVal + dx * step * mult))
    }
    const finish = (cancelled: boolean) => {
      if (done) return
      done = true
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', cancel)
      window.removeEventListener('lostpointercapture', cancel)
      window.removeEventListener('keydown', keydown, true)
      cancelScrub.current = null
      // lostpointercapture 在调用前可能已经释放了捕获；不让它把取消出口变成异常。
      if (target.hasPointerCapture(e.pointerId)) target.releasePointerCapture(e.pointerId)
      if (moved) {
        if (cancelled && onScrubCancel) onScrubCancel()
        else onScrubEnd?.()
      } else if (!cancelled) inputRef.current?.select()
    }
    const up = () => finish(false)
    const cancel = () => finish(true)
    const keydown = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape' || !onScrubCancel) return
      ev.preventDefault()
      ev.stopPropagation()
      cancel()
    }
    cancelScrub.current = cancel
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', cancel)
    window.addEventListener('lostpointercapture', cancel)
    window.addEventListener('keydown', keydown, true)
  }

  return (
    // 外层只管排布：标签在框外，所以背景 / 边框 / focus 态都不在这一层。
    // 高度与禁用态仍写在这里——它是组件根，调用方的 className 也落在这里。
    <div
      title={title}
      className={cn(
        'group flex h-7 items-center gap-1.5',
        fill && 'w-full min-w-0',
        // 单位是一个词（「数据单位」）时半宽放不下数字，占满一列
        half && (unitText.length > 3 ? 'w-full min-w-0' : 'w-[calc((100%-0.375rem)/2)] min-w-0 shrink-0'),
        // 不用 pointer-events-none（宪法第五节）：它会把 title 与 tooltip 一起吞掉；
        // 点击本来就被原生 disabled 挡住，拖动改数在 startScrub 里自己判 disabled
        disabled && 'cursor-not-allowed opacity-40',
        className,
      )}
    >
      {prefix != null && !prefixInside && (
        // 标签放在框外：框只圈住真正可编辑的部分，「字号」这类词读作行首的
        // 说明文字，而不是框里的一截。仍然是拖动改数的手柄（startScrub 没动）。
        // `min-w-5` 保留单字符标记（X / Y / W）的 20px 对齐宽度；
        // `whitespace-nowrap` 保证两字及以上的标签横排、不被折成上下两行。
        <span
          data-number-scrub
          onPointerDown={startScrub}
          className="flex h-full min-w-5 shrink-0 cursor-ew-resize items-center justify-center whitespace-nowrap text-xs text-ink-3 select-none"
        >
          {prefix}
        </span>
      )}
      {/* 只有输入框才是「框」：hover / focus-within 挂在这一层，标签与单位都移到
          框外之后，焦点高亮只圈住真正可编辑的数字。框不再 flex-1 撑满整行——
          宽度由里面的输入框决定，刚好包住数字；min-w-0 让框在窄行里仍先让位
          （标签、单位都是 shrink-0）。框的样子来自 fieldBox（S8 甲：与文字框同一副）。 */}
      <div
        data-clamped={clamped || undefined}
        className={cn(
          'flex h-full min-w-0 items-center',
          BOX_CLASS,
          BOX_FOCUS_WITHIN,
          disabled && BOX_DISABLED,
          (fill || half) && 'flex-1',
          // 钳位那一刻：边框走 warn（盖过 hover / focus 的颜色），slow 档淡回去
          clamped && 'border-warn transition-colors duration-slow hover:border-warn focus-within:border-warn',
        )}
      >
        {prefix != null && prefixInside && (
          <span
            data-number-scrub
            onPointerDown={startScrub}
            className="type-number flex h-full min-w-5 shrink-0 cursor-ew-resize select-none items-center justify-center whitespace-nowrap pl-1.5 text-ink-3"
          >
            {prefix}
          </span>
        )}
        <input
          ref={inputRef}
          type="text"
          inputMode="decimal"
          data-inspector-prop={dataProp}
          aria-label={derivedLabel}
          disabled={disabled}
          value={text}
          placeholder={mixed ? (mixedPlaceholder ?? t('mixed')) : undefined}
          onChange={(e) => {
            setText(e.target.value)
            scheduleIdleCommit(e.target.value)
          }}
          onFocus={(e) => {
            setFocused(true)
            e.target.select()
          }}
          onBlur={() => {
            setFocused(false)
            window.clearTimeout(idleTimer.current)
            if (skipBlurSubmit.current) skipBlurSubmit.current = false
            else submit(text)
            endSession()
          }}
          onKeyDown={(e) => {
            e.stopPropagation()
            if (e.key === 'Enter') {
              window.clearTimeout(idleTimer.current)
              submit(text)
              skipBlurSubmit.current = true
              ;(e.target as HTMLInputElement).blur()
            } else if (onClear && mixed && (e.key === 'Backspace' || e.key === 'Delete') && text === '') {
              onClear()
            } else if (e.key === 'Escape') {
              window.clearTimeout(idleTimer.current)
              setText(display)
              skipBlurSubmit.current = true
              ;(e.target as HTMLInputElement).blur()
              onEscape?.()
            } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
              e.preventDefault()
              window.clearTimeout(idleTimer.current) // 步进接手：挂着的旧草稿不再生效（框与文档必须同值）
              // 修饰键与拖动改数同一张表：Shift ×10、Alt ×0.1（2026-09-14 审计 S13：此前键盘缺 Alt）
              const mult = e.shiftKey ? shiftMult : e.altKey ? 0.1 : 1
              const next = commit(value + (e.key === 'ArrowUp' ? step : -step) * mult)
              setText(String(Number(next.toFixed(precision))))
            }
          }}
          className={cn(
            'type-number h-full min-w-0 bg-transparent text-ink outline-none',
            prefix != null && prefixInside ? 'pl-1 pr-1.5' : fill || half ? 'pl-2 pr-1' : 'px-1.5',
            fill || half ? 'w-full' : 'w-[calc(4ch+0.75rem)]',
            'placeholder:font-sans placeholder:text-ink-3',
            // 栏内定宽框（fill / half 且无框内前缀）左对齐，与同列文字框 / 下拉 / 色号严格共线；紧凑 4ch 小框保留右对齐或居中
            (fill || half) && !(prefix != null && prefixInside)
              ? 'text-left'
              : unit != null
                ? 'pr-0.5 text-right'
                : 'text-center',
          )}
        />
        {unit != null && (
          /* 单位列至少 2 个字符宽：pt / mm / px / ° / % 的框在同一列里才一样宽、右缘对齐 */
          <span className={cn('type-number shrink-0 select-none whitespace-nowrap pr-2 text-right text-ink-3', !blankMixed && 'min-w-[2ch]')}>
            {!blankMixed && unit}
          </span>
        )}
      </div>
    </div>
  )
}

/** 引擎侧「没有颜色」的取值（`engine/overrides.NO_COLOR`，严格同源，`tests/test_no_color_pair.py`） */
export const NO_COLOR = 'none'

export function ColorField({
  value,
  onChange,
  onGestureEnd,
  className,
  ariaLabel,
  mixed,
  disabled,
  swatchOnly,
  popoverAlign = 'start',
  onPalette,
  dataProp,
}: {
  value: string
  onChange: (v: string) => void
  /** 取色面板底部的「配色 ›」：给了才出现（数据系列的颜色字段），点了关面板再调用 */
  onPalette?: () => void
  /**
   * 多选且颜色不一致（2026-10-07 审计 §9.2 P0）：色块**不画任何一个颜色**——画成中性底 +
   * 居中一道短横（与开关的「多个值」同一个记号），title 与可达描述都说「多个值」。
   * 此时 `value` 只当取色盘的起点（调用方给第一个成员的真色即可），绝不被画出来；
   * 之前批量行把 mixed 画成 #000000、标注画成 #1B1B18，色块在谎报一个谁都不是的公共色。
   * 取色照旧写给全部成员（由调用方的 onChange 决定）。
   */
  mixed?: boolean
  /**
   * 这一轮取色结束（取色盘失焦）。取色是连续动作：系统取色盘拖着走会发一串
   * change，调用方靠它把整轮压成一条历史 + 一次定稿渲染。原生对话框不保证发
   * blur，所以调用方另有安静计时兜底——这里只管报告确实发生了的失焦。
   * hex 框回车 / 面板里点一格是离散的一次：onChange 之后紧跟着就报一次。
   */
  onGestureEnd?: () => void
  className?: string
  /**
   * 无障碍名，**必填**。外面那行可见标签不是 `<label for>`，取色盘的名字只能
   * 显式给。2026-09-07 之前 18 个调用点一个都没给，读屏里它们全是「编辑文本」
   * （axe `label` critical）；类型必填才是不会烂掉的那种纪律。
   *
   * chromium 上一直是绿的，webkit（Windows）第一次跑就报出来：`input[type=color]`
   * 在那儿退化成普通文本框，axe 的 `label` 规则才落到它头上。
   */
  ariaLabel: string
  /**
   * 真禁用（2026-10-07 审计 §9.3：画布页透明背景时的背景色）：色块、hex、取色盘一起禁用、opacity-40。
   * 此前调用方用 `pointer-events-none opacity-40` 假禁用——键盘照样能 Tab 进去改色。
   */
  disabled?: boolean
  /**
   * 只要色块、不要 hex 框（一行里还挤着别的控件时，如边框行的「色块 + 线宽」）：
   * 取色面板照旧（宿主挂了的话），只是不占那一截宽度
   */
  swatchOnly?: boolean
  /**
   * 取色面板相对色块的对齐（默认 `start`：从色块左缘往右展开）。贴着属性栏右边的色块（渐变行的止端色块）
   * 用 `end`，否则面板伸出右边被裁掉一截
   */
  popoverAlign?: 'start' | 'end'
  /** 中性的稳定定位属性（data-inspector-prop），与 `NumberField` 同名——测试与引导用 */
  dataProp?: string
}) {
  // 引擎报 `none` = 这条没有颜色（没设边色的形状、`fill` 关着的面、空心 marker），
  // 不是黑色（#427 之前 `to_hex` 丢掉 alpha，透明黑显示成 #000000，检查器摆出一条
  // 并不存在的黑边）。色块画成「无」：白底一道斜线，与画布图形「无填充」同一个记号；
  // 取色盘本身只吃合法色号，喂它黑色当起点，用户一取色就是一个真的颜色。
  const none = !mixed && value === NO_COLOR
  const mixedId = useId()
  // 宿主（属性栏）挂了取色面板时：色块旁是可编辑的 hex，点色块开面板；没挂时（浮动栏）
  // 只剩一块色块，点它直接开系统取色盘（2026-10-07 设计审计 §9.2 P1）
  const host = useColorFieldHost()
  const rich = !!host?.rich
  const nativeRef = useRef<HTMLInputElement>(null)
  // 系统取色器（showPicker）选定时只发原生 change，焦点可能从没进过这个隐藏的框、也就没有 blur：
  // 「最近」在原生 change（取色器关闭、值落定）时记一笔，不靠 blur（Codex #829 P2）。React 的 onChange 是逐帧的 input，不用它记
  useEffect(() => {
    const el = nativeRef.current
    if (!el) return
    const commit = () => pushRecentColor(el.value)
    el.addEventListener('change', commit)
    return () => el.removeEventListener('change', commit)
  }, [])
  const [open, setOpen] = useState(false)
  const shown = mixed || none ? '' : value.toUpperCase()

  const pick = (c: string) => {
    onChange(c)
    onGestureEnd?.()
    if (c !== NO_COLOR) pushRecentColor(c)
  }

  const swatchFill = mixed ? (
    // 中性底 + 居中短横：不是任何一个成员的颜色；记号是装饰，名字在下面的描述里
    <div className="absolute inset-0 flex items-center justify-center bg-surface-2" aria-hidden="true">
      <span className="h-0.5 w-3 rounded-full bg-ink-3" />
    </div>
  ) : none ? (
    <div className="absolute inset-0 bg-surface" style={{ backgroundImage: NONE_STROKE }} />
  ) : (
    <div className="absolute inset-0" style={{ background: value }} />
  )

  return (
    <div
      data-color-field
      data-inspector-prop={dataProp}
      className={cn('flex h-7 min-w-0 items-center gap-1.5', rich && !swatchOnly && 'flex-1', disabled && 'opacity-40', className)}
    >
      <div
        title={mixed ? t('mixed') : none ? t('colorField.none') : value.toUpperCase()}
        data-none={none || undefined}
        data-mixed={mixed || undefined}
        className={cn(
          // 只剩色块时取色盘是**透明盖在色块上的真控件**；带面板时盖着的是面板触发钮。
          // 两种都在这一层画焦点环（overflow-hidden 只裁子元素，不吃这一层自己的 outline）
          'relative h-7 w-7 shrink-0 overflow-hidden rounded-sm border border-border transition-colors has-[:focus-visible]:focus-ring',
          // 坐在胶囊（浮动工具条，祖先带 data-capsule）里是一枚与控件同高的圆：胶囊左端是半圆，28 的圆在 p-1 里与它同心
          // （2026-10-13 用户：「左侧的颜色可以改成圆形了」；输入框同一条规则在 fieldBox）
          'in-data-capsule:size-7 in-data-capsule:rounded-full',
          disabled ? 'cursor-not-allowed' : 'hover:border-border-strong',
          // 取色面板开着时焦点在面板里：色块留着同一道环，一行好几个色块时看得出改的是哪一个（agy 审，2026-12-14）
          open && 'focus-ring',
        )}
      >
        {swatchFill}
        <input
          ref={nativeRef}
          type="color"
          value={none || !normalizeHex(value) ? '#000000' : normalizeHex(value)!}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
          onBlur={(e) => {
            onGestureEnd?.()
            pushRecentColor(e.target.value)
          }}
          aria-label={t('colorField.picker', { label: ariaLabel })}
          aria-describedby={mixed ? mixedId : undefined}
          // 带面板时系统取色盘退到面板里的「系统取色器…」：这个原生框只在后台，不盖色块、不进 Tab 顺序
          tabIndex={rich ? -1 : undefined}
          className={cn('absolute inset-0 opacity-0', rich && 'pointer-events-none', disabled && 'cursor-not-allowed')}
        />
        {rich && (
          <Popover
            open={open}
            onOpenChange={setOpen}
            align={popoverAlign}
            width={208}
            offset={4}
            ariaLabel={ariaLabel}
            trigger={
              <button
                type="button"
                data-color-swatch
                disabled={disabled}
                aria-label={t('colorField.open', { label: ariaLabel })}
                aria-describedby={mixed ? mixedId : undefined}
                className="absolute inset-0 outline-none disabled:cursor-not-allowed"
              />
            }
          >
            <ColorPanel
              value={mixed ? null : value}
              documentColors={host?.documentColors ?? []}
              figureColors={host?.figureColors ?? []}
              recommended={host?.recommended ?? null}
              onPick={(c) => {
                pick(c)
                setOpen(false)
              }}
              onPalette={
                onPalette
                  ? () => {
                      setOpen(false)
                      onPalette()
                    }
                  : undefined
              }
              onSystem={() => {
                setOpen(false)
                const el = nativeRef.current
                if (!el) return
                // showPicker 在不支持的引擎上不存在 / 会抛：退回 click（WKWebView）
                try {
                  if (typeof el.showPicker === 'function') el.showPicker()
                  else el.click()
                } catch {
                  el.click()
                }
              }}
            />
          </Popover>
        )}
        {mixed && (
          <span id={mixedId} className="sr-only">
            {t('mixed')}
          </span>
        )}
      </div>
      {rich && !swatchOnly && (
        <HexInput
          value={shown}
          disabled={disabled}
          ariaLabel={t('colorField.hex', { label: ariaLabel })}
          placeholder={mixed ? t('mixed') : none ? t('colorField.none') : undefined}
          onCommit={pick}
        />
      )}
    </div>
  )
}

/** 「无」的记号：白底一道斜线（与画布图形「无填充」同一个记号） */
const NONE_STROKE =
  'linear-gradient(to top right, transparent calc(50% - 0.75px), var(--color-danger) calc(50% - 0.75px), var(--color-danger) calc(50% + 0.75px), transparent calc(50% + 0.75px))'

/** 可编辑的色号：回车 / 失焦提交，不合法就退回原值；Esc 放弃 */
function HexInput({
  value,
  onCommit,
  ariaLabel,
  placeholder,
  disabled,
}: {
  value: string
  onCommit: (c: string) => void
  ariaLabel: string
  placeholder?: string
  disabled?: boolean
}) {
  const [text, setText] = useState(value)
  const [focused, setFocused] = useState(false)
  const skip = useRef(false)
  useEffect(() => {
    if (!focused) setText(value)
  }, [value, focused])
  // 「改没改」比的是**颜色**不是字面：两边都过 normalizeHex（大小写、# 有无、首尾空白、三位简写）。
  // 框里显示大写、引擎发来的常是小写——只比字面的话聚焦再离开就会白写一条 override（Codex #829 P2）
  const submit = () => {
    const c = normalizeHex(text)
    if (c && c !== normalizeHex(value)) onCommit(c)
    else setText(value)
  }
  return (
    <input
      type="text"
      data-color-hex
      spellCheck={false}
      autoComplete="off"
      aria-label={ariaLabel}
      disabled={disabled}
      value={text}
      placeholder={placeholder}
      onChange={(e) => setText(e.target.value)}
      onFocus={(e) => {
        setFocused(true)
        e.target.select()
      }}
      onBlur={() => {
        setFocused(false)
        if (skip.current) skip.current = false
        else submit()
      }}
      onKeyDown={(e) => {
        e.stopPropagation()
        if (e.key === 'Enter') {
          submit()
          skip.current = true
          ;(e.target as HTMLInputElement).blur()
        } else if (e.key === 'Escape') {
          setText(value)
          skip.current = true
          ;(e.target as HTMLInputElement).blur()
        }
      }}
      className={cn(
        'type-number h-7 w-full min-w-0 flex-1 px-2 uppercase outline-none placeholder:font-sans placeholder:normal-case placeholder:text-ink-3',
        BOX_CLASS,
        BOX_FOCUS,
        disabled && BOX_DISABLED,
      )}
    />
  )
}

/**
 * 取色面板：排版里的颜色 / 最近 / 图内配色 / 推荐配色（色盲友好，ADR 0185 M3）/ 系统取色器。
 * 「无」与不透明度不在这里：能取「无」的属性各有自己的开关（形状填充、文字底色的 EffectToggle），
 * 不透明度各有自己的一行——同一个属性不出第二个控件。
 */
function ColorPanel({
  value,
  documentColors,
  figureColors,
  recommended,
  onPick,
  onSystem,
  onPalette,
}: {
  value: string | null
  documentColors: readonly string[]
  figureColors: readonly string[]
  recommended: { colors: readonly string[]; journal: string | null } | null
  onPick: (c: string) => void
  onSystem: () => void
  /** 有 = 面板顶部多一行「选择配色方案 ›」，跳到整张画布的配色方案（只给数据系列的颜色字段） */
  onPalette?: () => void
}) {
  const recentColors = useRecentColors()
  const cur = value == null ? null : value === NO_COLOR ? NO_COLOR : normalizeHex(value)
  const chip = (c: string, key: string) => {
    const on = cur === c
    const name = c === NO_COLOR ? t('colorField.none') : c.toUpperCase()
    return (
      <button
        key={key}
        type="button"
        data-color-chip={c}
        aria-label={name}
        aria-pressed={on}
        title={name}
        onClick={() => onPick(c)}
        className={cn(
          'relative h-5 w-5 overflow-hidden rounded-xs border outline-none focus-visible:focus-ring',
          // 选中不只靠颜色：外面多一圈 ink 环
          on ? 'border-ink ring-1 ring-ink ring-offset-1 ring-offset-surface' : 'border-border hover:border-border-strong',
        )}
      >
        <span
          aria-hidden
          data-color-chip-edge
          className="absolute inset-0"
          style={c === NO_COLOR ? { backgroundImage: NONE_STROKE } : { background: c }}
        />
      </button>
    )
  }
  const group = (title: string, colors: readonly string[], attr: string, tip?: string) =>
    colors.length > 0 && (
      <div data-color-group={attr} className="flex flex-col gap-1">
        <p className="type-meta" title={tip}>
          {title}
        </p>
        <div className="flex flex-wrap gap-1">{colors.map((c) => chip(c, `${attr}-${c}`))}</div>
      </div>
    )
  return (
    <div className="flex flex-col gap-3" data-color-panel>
      {/* 整套换配色的入口放在面板最上面、与下面「只改这一个颜色」的色块用分隔线隔开：两件事不同尺度，不再并排混在一起（新手夜跑 12-14 至 12-21） */}
      {onPalette && (
        <>
          <button
            type="button"
            data-color-palette-link
            onClick={onPalette}
            className="-mx-1 flex h-7 items-center justify-between rounded-md px-1 text-left text-sm text-ink outline-none hover:bg-surface-hover focus-visible:focus-ring"
          >
            {t('colorField.palette')}
            <ChevronRight size={ICON_SIZE.xs} aria-hidden className="shrink-0 text-ink-3" />
          </button>
          <div aria-hidden className="-mx-1 border-t border-border" />
        </>
      )}
      {group(t('colorField.documentColors'), documentColors.slice(0, 16), 'document')}
      {group(t('colorField.recent'), recentColors, 'recent')}
      {group(t('colorField.figureColors'), figureColors, 'figure')}
      {recommended &&
        group(
          t('colorField.recommended'),
          recommended.colors,
          'recommended',
          recommended.journal
            ? t('colorField.recommendedTipJournal', { journal: recommended.journal })
            : t('colorField.recommendedTip'),
        )}
      <button
        type="button"
        data-color-system
        onClick={onSystem}
        className="-mx-1 flex h-7 items-center rounded-md px-1 text-left text-sm text-ink outline-none hover:bg-surface-hover focus-visible:focus-ring"
      >
        {t('colorField.system')}
      </button>
    </div>
  )
}
