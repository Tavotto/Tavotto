import { useCallback, useEffect, useRef, type ReactNode } from 'react'
import { RotateCcw } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
import { cn } from '@/lib/utils'
import { checkValue, effective, usageCount } from '@/lib/styleTokens'
import { setStyleTokens } from '@/store/styleTokenActions'
import { useDocumentStore } from '@/store/documentStore'
import { finishActiveGesture, registerGesture } from '@/store/gestureCoordinator'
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
/** 有线宽数字框的单色行：箭头（箭头与强调箭头共用 stroke.bold）、容器线 */
const NEUTRAL_STROKE: Record<string, string | undefined> = { 'arrow.line': 'stroke.bold', 'container.line': 'container.stroke' }
const NEUTRAL_STROKE_TITLE: Record<string, string> = { 'stroke.bold': 'strokeArrow', 'container.stroke': 'strokeContainer' }

/** 一轮连续改动（取色盘拖动、数字拖拽）的静默收尾：整轮压成一步历史 */
const QUIET_MS = 700

/** 文档里有没有东西用到样式变量：没有对象引用、也没改过任何值时，画布页整组不出现 */
export function styleTokensInUse(objects: readonly { styleRefs?: unknown }[], over: StyleTokens | undefined): boolean {
  if (over?.preset === 'gray' || Object.keys(over?.values ?? {}).length > 0) return true
  return objects.some((o) => {
    const refs = o.styleRefs as Record<string, { ref?: string } | null | undefined> | undefined
    return !!refs && Object.values(refs).some((r) => !!r?.ref)
  })
}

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
  /** gestureCoordinator 的注销函数：收尾时一起解掉，否则登记表挂着野引用 */
  const unregister = useRef<(() => void) | null>(null)
  const end = useCallback(() => {
    window.clearTimeout(timer.current)
    timer.current = undefined
    unregister.current?.()
    unregister.current = null
    if (!open.current) return
    open.current = false
    if (getHistoryMode() === 'gesture') useDocumentStore.getState().endTxn()
  }, [])
  const run = useCallback(
    (fn: () => void) => {
      if (!open.current) {
        open.current = true
        if (getHistoryMode() === 'gesture') useDocumentStore.getState().beginTxn(msg('history.setStyleTokens', undefined, 'workspace'))
        // 登记给 gestureCoordinator（web/AGENTS.md「撤销防线」）：之后任何离散动作（切预设、撤销、对齐…）先喊 finishActiveGesture()，
        // 走的正是这里的 end()——数字框回车不报「拖动结束」，没有这一步事务会再开 700 ms，紧接着的动作会被并进同一步撤销
        unregister.current = registerGesture(end)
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
 * 三列（46 + 46 + 44 px，列距 6）合起来与上方「预设」分段控件同宽、左右边缘对齐，「恢复缺省」在行尾状态槽里紧随第三列。
 */
const SWATCH = '[&_[data-color-field]]:h-6 [&_[data-color-field]>div]:size-6 [&_[data-color-field]>div]:border-ink-3'
const COL = 'flex w-[2.875rem] shrink-0 justify-center'
const NUM = 'flex w-11 shrink-0'
/**
 * 「外框」列的色块做成方环：外形、圆角、24px 与实心块一致。**环就是色块容器自己的 4px `border`**（颜色取 `--ring`）——浏览器按
 * 「内圈圆角半径 = 外圈圆角半径 − 边宽」画，四边和四个转角的环宽完全一致，中间镂空透出面板底色。外侧那圈 1px 细线是不带模糊的
 * 扩散阴影（`0 0 0 1px border-strong`，比实心块的 ink-3 描边淡，近黑的环在深色下不再出灰白光晕），与环同心、不叠出更粗的角（深色下近黑的线色也看得见外沿）。取色盘用负内边距撑满整个 24×24 点击区域
 * （容器 `overflow` 放开，否则只剩中间镂空那一块可点）。
 */
// 类名必须是完整的字面串（Tailwind 按源码文本扫描，拼接出来的类名不会生成）
const RING =
  '[&_[data-color-field]>div]:border-4! [&_[data-color-field]>div]:border-[color:var(--ring)]! [&_[data-color-field]>div]:shadow-[0_0_0_1px_var(--color-border-strong)] [&_[data-color-field]>div]:overflow-visible! [&_[data-color-field]>div>div:first-child]:bg-transparent! [&_[data-color-field]>div>input]:-inset-1!'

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
  /** 离散动作（切预设、恢复缺省）：先收掉进行中的手势（数字框回车后事务还开着），再各自成一步撤销 */
  const once = (change: Parameters<typeof setStyleTokens>[0]) => {
    finishActiveGesture()
    void setStyleTokens(change)
  }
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
        <Button size="icon-xs" data-style-token-reset className="shrink-0 text-ink-2" aria-label={st('restore')} onClick={() => once({ reset: paths })}>
          <RotateCcw size={ICON_SIZE.xs} />
        </Button>
      </Tip>
    ) : (
      <span aria-hidden className="w-6 shrink-0" /> // 没改过也占着位：各行的「恢复缺省」落在同一个位置
    )
  /** 两列定宽的色块槽（色块居中）；单色行只用第一列，第二列留空，保证控件与「恢复缺省」的位置各行一致 */
  const slot = (node: ReactNode) => <span className={COL}>{node}</span>
  /** 线宽数字框（pt；单位写在 title 里）：没有这一项的行留空位，各行的数字框与「恢复缺省」都在同一列 */
  const num = (path: string | undefined, subject: string, title: string) => (
    <span className={NUM}>
      {path && (
        <NumberField
          className="min-w-0 flex-1"
          ariaLabel={`${subject} ${st('strokeShort')}`}
          title={title}
          value={Number(eff[path])}
          min={0.05}
          max={20}
          step={0.05}
          precision={2}
          onChange={(v) => set(path, Math.round(v * 100) / 100)}
          onScrubEnd={g.end}
        />
      )}
    </span>
  )
  /** 外框列：方环色块（`--ring` 记当前线色） */
  const ring = (color: string, node: ReactNode) => (
    <span data-ring className={cn(COL, RING)} style={{ ['--ring' as string]: color }}>
      {node}
    </span>
  )
  const divider = <div aria-hidden data-style-token-divider className="h-px bg-border/70" />
  /**
   * 角色行（界面上叫「颜色 1–5」与「强调」，编号按 `ROLES` 固定，不随哪几行出现而变；键名 `membrane` 等是落盘协议，不改）只为文档里真有对象在用、或改过的那几个角色出现（2026-12-17 维护者：不是所有人都需要知道膜、核酸，
   * 预制图元已经不做了）。数据与协议不动（ADR 0220 修订），只是不在用的角色不占画布页。
   */
  const roles = ROLES.filter(
    (role) => roleOverridden(values, role) || ['fill', 'line', 'stroke'].some((k) => usageCount(objects, `roles.${role}.${k}`) > 0),
  )
  return (
    <div data-style-tokens className={cn('flex flex-col gap-1', SWATCH)} title={st('hint')}>
      <Row label={st('preset')} labelWidth={INSPECTOR_LABEL_W}>
        <Segmented
          ariaLabel={st('preset')}
          value={over?.preset === 'gray' ? 'gray' : 'color'}
          onChange={(v) => once({ preset: v === 'gray' ? 'gray' : 'color' })}
          items={[
            { value: 'color', label: st('presetDefault') },
            { value: 'gray', label: st('presetGray') },
          ]}
        />
      </Row>
      {roles.length > 0 && divider}
      {/* 第一段：用到的角色，每个两个色块（填充 = 实心，外框 = 方环，线宽 = 数字框；三列的小标题与控件同宽、居中对齐） */}
      {roles.length > 0 && (
      <Row labelWidth={INSPECTOR_LABEL_W}>
        {slot(<span className="type-caption">{st('fill')}</span>)}
        {slot(<span className="type-caption">{st('line')}</span>)}
        <span className={cn(NUM, 'justify-center')}>
          <span className="type-caption">{st('width')}</span>
        </span>
      </Row>
      )}
      {roles.map((role) => {
        const paths = [`roles.${role}.fill`, `roles.${role}.line`, `roles.${role}.stroke`]
        return (
          <div key={role} data-style-token-role={role} title={usage(...paths)}>
            <Row label={st(`roles.${role}`)} labelWidth={INSPECTOR_LABEL_W} status={restore(paths, roleOverridden(values, role))}>
              {slot(<ColorField swatchOnly ariaLabel={`${st(`roles.${role}`)} ${st('fill')}`} value={String(eff[paths[0]])} onChange={(v) => set(paths[0], v)} onGestureEnd={g.end} />)}
              {ring(String(eff[paths[1]]), <ColorField swatchOnly ariaLabel={`${st(`roles.${role}`)} ${st('line')}`} value={String(eff[paths[1]])} onChange={(v) => set(paths[1], v)} onGestureEnd={g.end} />)}
              {num(paths[2], st(`roles.${role}`), st('strokeRole'))}
            </Row>
          </div>
        )
      })}
      {divider}
      {/* 第二段：五个单色（文字 / 箭头 / 容器线）；箭头与容器线另有线宽数字框，与角色行的数字框同一列 */}
      {NEUTRALS.map((path) => {
        const stroke = NEUTRAL_STROKE[path]
        const paths = stroke ? [path, stroke] : [path]
        return (
          <div key={path} data-style-token={path} title={path === 'arrow.accent' ? `${usage(...paths)} · ${st('sameAsArrow')}` : usage(...paths)}>
            <Row label={st(`neutral.${path}`)} labelWidth={INSPECTOR_LABEL_W} status={restore(paths, paths.some((p) => p in values))}>
              {slot(<ColorField swatchOnly ariaLabel={st(`neutral.${path}`)} value={String(eff[path])} onChange={(v) => set(path, v)} onGestureEnd={g.end} />)}
              {roles.length > 0 && slot(null)}
              {num(stroke, st(`neutral.${path}`), stroke ? st(NEUTRAL_STROKE_TITLE[stroke]) : '')}
            </Row>
          </div>
        )
      })}
    </div>
  )
}
