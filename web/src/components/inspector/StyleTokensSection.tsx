import { useCallback, useEffect, useRef, type ReactNode } from 'react'
import { RotateCcw } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
import { cn } from '@/lib/utils'
import { checkValue, effective, usageCount } from '@/lib/styleTokens'
import { setStyleTokens } from '@/store/styleTokenActions'
import { useDocumentStore } from '@/store/documentStore'
import { getHistoryMode } from '@/store/svgPreviewStore'
import type { StyleTokens } from '@/types/document'
import { Button } from '../ui/Button'
import { Row } from '../ui/Field'
import { ColorField, NumberField } from '../ui/Input'
import { Segmented } from '../ui/Segmented'
import { Tip } from '../ui/Tooltip'
import { INSPECTOR_LABEL_W } from './layout'

/** 文案 inspector:canvas.styleTokens.* */
const st = (key: string, values?: Record<string, unknown>) =>
  translate(`canvas.styleTokens.${key}`, { ns: 'inspector', ...(values ?? {}) })

const ROLES = ['membrane', 'membrane_protein', 'soluble', 'nucleic', 'organelle', 'accent'] as const
const NEUTRALS = ['text.color', 'text.muted', 'arrow.line', 'arrow.accent', 'container.line'] as const
const STROKES = [
  ['stroke.thin', 'strokeThin'],
  ['stroke.normal', 'strokeNormal'],
  ['stroke.bold', 'strokeBold'],
] as const

/** 一轮连续改动（取色盘拖动、数字拖拽）的静默收尾：整轮压成一步历史 */
const QUIET_MS = 700

/** 收起时的一句摘要：缺省 / 灰阶 / 已修改 N 项 */
export function styleTokensSummary(over: StyleTokens | undefined): string {
  const n = Object.keys(over?.values ?? {}).length
  if (n) return st('summaryChanged', { count: n })
  return over?.preset === 'gray' ? st('summaryGray') : st('summaryDefault')
}

/** 连续改动合成一个事务：第一次改动开事务，静默 / 取色结束 / 卸载时收尾 */
function useTokenGesture() {
  const open = useRef(false)
  const timer = useRef<number | undefined>(undefined)
  const end = useCallback(() => {
    window.clearTimeout(timer.current)
    timer.current = undefined
    if (!open.current) return
    open.current = false
    if (getHistoryMode() === 'gesture') useDocumentStore.getState().endTxn()
  }, [])
  const run = useCallback(
    (fn: () => void) => {
      if (!open.current) {
        open.current = true
        if (getHistoryMode() === 'gesture') useDocumentStore.getState().beginTxn(msg('history.setStyleTokens', undefined, 'workspace'))
      }
      fn()
      window.clearTimeout(timer.current)
      timer.current = window.setTimeout(end, QUIET_MS)
    },
    [end],
  )
  useEffect(() => end, [end])
  return { run, end }
}

/**
 * 色块：24px（可点区域不低于 24）、描边用比普通边框更实的 `ink-3`——深色下近黑的「文字」「箭头」与浅色下纯白的「核酸」才看得清边界；
 * 两列各 64px 定宽，三个数字框合起来与两列同宽（`--style-token-cols`）。
 */
const SWATCH = '[--style-token-cols:8.375rem] [&_[data-color-field]]:h-6 [&_[data-color-field]>div]:size-6 [&_[data-color-field]>div]:border-ink-3'
const COL = 'flex w-16 shrink-0 justify-center'
/**
 * 「外框」列的色块做成方环：外形、圆角、24px 与实心块一致。**环就是色块容器自己的 4px `border`**（颜色取 `--ring`）——浏览器按
 * 「内圈圆角半径 = 外圈圆角半径 − 边宽」画，四边和四个转角的环宽完全一致，中间镂空透出面板底色。外侧那圈 1px 细线是不带模糊的
 * 扩散阴影（`0 0 0 1px ink-3`），与环同心、不叠出更粗的角（深色下近黑的线色也看得见外沿）。取色盘用负内边距撑满整个 24×24 点击区域
 * （容器 `overflow` 放开，否则只剩中间镂空那一块可点）。
 */
// 类名必须是完整的字面串（Tailwind 按源码文本扫描，拼接出来的类名不会生成）
const RING =
  '[&_[data-color-field]>div]:border-4! [&_[data-color-field]>div]:border-[color:var(--ring)]! [&_[data-color-field]>div]:shadow-[0_0_0_1px_var(--color-ink-3)] [&_[data-color-field]>div]:overflow-visible! [&_[data-color-field]>div>div:first-child]:bg-transparent! [&_[data-color-field]>div>input]:-inset-1!'

const roleOverridden = (values: Record<string, unknown>, role: string) => ['fill', 'line', 'stroke'].some((k) => `roles.${role}.${k}` in values)

/**
 * 画布页的「样式变量」面板（ADR 0223 §五）：预设 + 每个角色的填充 / 线色 + 中性色 + 三档线宽。改一个值，所有引用它的对象一起更新
 * （一次修改 = 一步历史，`setStyleTokens`）；手动改过的对象保持不变。每行的 title 写有多少对象在用。
 */
export function StyleTokensRows() {
  const over = useDocumentStore((s) => s.doc.styleTokens)
  const objects = useDocumentStore((s) => s.doc.objects)
  const eff = effective(over)
  const values = (over?.values ?? {}) as Record<string, unknown>
  const g = useTokenGesture()
  const set = (path: string, v: string | number) => {
    if (checkValue(path, v)) g.run(() => setStyleTokens({ tokens: { [path]: v } }))
  }
  const usage = (...paths: string[]) => {
    const n = new Set(paths.flatMap((p) => objects.filter((o) => usageCount([o], p) > 0).map((o) => o.id))).size
    return n ? st('usage', { count: n }) : st('usageNone')
  }
  const restore = (paths: string[], on: boolean) =>
    on ? (
      <Tip label={st('restore')} side="left">
        <Button size="icon-xs" data-style-token-reset className="shrink-0 text-ink-2" aria-label={st('restore')} onClick={() => void setStyleTokens({ reset: paths })}>
          <RotateCcw size={ICON_SIZE.xs} />
        </Button>
      </Tip>
    ) : (
      <span aria-hidden className="w-6 shrink-0" /> // 没改过也占着位：各行的「恢复缺省」落在同一个位置
    )
  /** 两列定宽的色块槽（色块居中）；单色行只用第一列，第二列留空，保证控件与「恢复缺省」的位置各行一致 */
  const slot = (node: ReactNode) => <span className={COL}>{node}</span>
  /** 外框列：方环色块（`--ring` 记当前线色） */
  const ring = (color: string, node: ReactNode) => (
    <span data-ring className={cn(COL, RING)} style={{ ['--ring' as string]: color }}>
      {node}
    </span>
  )
  const divider = <div aria-hidden data-style-token-divider className="h-px bg-border/70" />
  return (
    <div data-style-tokens className={cn('flex flex-col gap-1', SWATCH)} title={st('hint')}>
      <Row label={st('preset')} labelWidth={INSPECTOR_LABEL_W}>
        <Segmented
          ariaLabel={st('preset')}
          value={over?.preset === 'gray' ? 'gray' : 'color'}
          onChange={(v) => void setStyleTokens({ preset: v === 'gray' ? 'gray' : 'color' })}
          items={[
            { value: 'color', label: st('presetDefault') },
            { value: 'gray', label: st('presetGray') },
          ]}
        />
      </Row>
      {divider}
      {/* 第一段：六个角色，每个两个色块（填充 = 实心，外框 = 方环；两列的小标题与色块同宽、居中对齐） */}
      <Row labelWidth={INSPECTOR_LABEL_W}>
        {slot(<span className="type-caption">{st('fill')}</span>)}
        {slot(<span className="type-caption">{st('line')}</span>)}
      </Row>
      {ROLES.map((role) => {
        const paths = [`roles.${role}.fill`, `roles.${role}.line`, `roles.${role}.stroke`]
        return (
          <div key={role} data-style-token-role={role} title={usage(...paths)}>
            <Row label={st(`roles.${role}`)} labelWidth={INSPECTOR_LABEL_W}>
              {slot(<ColorField ariaLabel={`${st(`roles.${role}`)} ${st('fill')}`} value={String(eff[paths[0]])} onChange={(v) => set(paths[0], v)} onGestureEnd={g.end} />)}
              {ring(String(eff[paths[1]]), <ColorField ariaLabel={`${st(`roles.${role}`)} ${st('line')}`} value={String(eff[paths[1]])} onChange={(v) => set(paths[1], v)} onGestureEnd={g.end} />)}
              {restore(paths, roleOverridden(values, role))}
            </Row>
          </div>
        )
      })}
      {divider}
      {/* 第二段：五个单色（文字 / 箭头 / 容器线） */}
      {NEUTRALS.map((path) => (
        <div key={path} data-style-token={path} title={usage(path)}>
          <Row label={st(`neutral.${path}`)} labelWidth={INSPECTOR_LABEL_W}>
            {slot(<ColorField ariaLabel={st(`neutral.${path}`)} value={String(eff[path])} onChange={(v) => set(path, v)} onGestureEnd={g.end} />)}
            {slot(null)}
            {restore([path], path in values)}
          </Row>
        </div>
      ))}
      {divider}
      {/* 第三段：三档线宽（三个数字框合起来与两列色块同宽） */}
      <div data-style-token-strokes title={usage(...STROKES.map(([p]) => p), ...ROLES.map((r) => `roles.${r}.stroke`))}>
        <Row label={st('stroke')} labelWidth={INSPECTOR_LABEL_W}>
          <span className="flex w-[var(--style-token-cols)] shrink-0 gap-1">
            {STROKES.map(([path, key]) => (
              <NumberField
                key={path}
                className="min-w-0 flex-1"
                ariaLabel={`${st('stroke')} ${st(key)}`}
                title={st(key)}
                value={Number(eff[path])}
                min={0.05}
                max={20}
                step={0.05}
                precision={2}
                onChange={(v) => set(path, Math.round(v * 100) / 100)}
                onScrubEnd={g.end}
              />
            ))}
          </span>
          {restore(STROKES.map(([p]) => p), STROKES.some(([p]) => p in values))}
        </Row>
      </div>
    </div>
  )
}
