import { useCallback, useEffect, useRef } from 'react'
import { RotateCcw } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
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
  const restore = (paths: string[]) => (
    <Tip label={st('restore')} side="left">
      <Button size="icon-xs" data-style-token-reset className="shrink-0 text-ink-2" aria-label={st('restore')} onClick={() => void setStyleTokens({ reset: paths })}>
        <RotateCcw size={ICON_SIZE.xs} />
      </Button>
    </Tip>
  )
  return (
    <div data-style-tokens className="flex flex-col gap-1.5" title={st('hint')}>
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
      {/* 两列色块的小标题：与下面每行的「填充 / 线色」两个色块对齐 */}
      <Row labelWidth={INSPECTOR_LABEL_W}>
        <span className="flex min-w-0 flex-1 type-caption">{st('fill')}</span>
        <span className="flex min-w-0 flex-1 type-caption">{st('line')}</span>
      </Row>
      {ROLES.map((role) => (
        <div key={role} data-style-token-role={role} title={usage(`roles.${role}.fill`, `roles.${role}.line`, `roles.${role}.stroke`)}>
          <Row
            label={st(`roles.${role}`)}
            labelWidth={INSPECTOR_LABEL_W}
            status={roleOverridden(values, role) ? restore([`roles.${role}.fill`, `roles.${role}.line`, `roles.${role}.stroke`]) : undefined}
          >
            <span className="flex min-w-0 flex-1">
              <ColorField ariaLabel={`${st(`roles.${role}`)} ${st('fill')}`} value={String(eff[`roles.${role}.fill`])} onChange={(v) => set(`roles.${role}.fill`, v)} onGestureEnd={g.end} />
            </span>
            <span className="flex min-w-0 flex-1">
              <ColorField ariaLabel={`${st(`roles.${role}`)} ${st('line')}`} value={String(eff[`roles.${role}.line`])} onChange={(v) => set(`roles.${role}.line`, v)} onGestureEnd={g.end} />
            </span>
          </Row>
        </div>
      ))}
      {NEUTRALS.map((path) => (
        <div key={path} data-style-token={path} title={usage(path)}>
          <Row label={st(`neutral.${path}`)} labelWidth={INSPECTOR_LABEL_W} status={path in values ? restore([path]) : undefined}>
            <ColorField ariaLabel={st(`neutral.${path}`)} value={String(eff[path])} onChange={(v) => set(path, v)} onGestureEnd={g.end} />
          </Row>
        </div>
      ))}
      <div data-style-token-strokes title={usage(...STROKES.map(([p]) => p), ...ROLES.map((r) => `roles.${r}.stroke`))}>
        <Row
          label={st('stroke')}
          labelWidth={INSPECTOR_LABEL_W}
          status={STROKES.some(([p]) => p in values) ? restore(STROKES.map(([p]) => p)) : undefined}
        >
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
        </Row>
      </div>
    </div>
  )
}
