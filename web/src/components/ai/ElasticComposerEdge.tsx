import { useCallback, useEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { prefersReducedMotion } from '@/lib/motion'
import { buildRing, landAt, RANGE, ringPath, stepSpring, targetsFor, type EdgePoint } from './elasticEdge'

/** 外鼓画在输入框外的这圈留白里（= `-inset-3` = 12px，与 `data-ai-composer-dock` 的 px-3 / pb-3 同宽） */
const PAD = 12
/** 系统文件拖拽没有 dragend：这么久没收到 dragover 就当拖走了（Esc、拖出窗口）。
 *  HTML 拖放处理模型只保证每 350ms ±200ms 至少一次 dragover（光标停着不动时就是这个节拍），所以要比 550ms 长 */
const IDLE_MS = 600

const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer?.types ?? []).includes('Files')

/**
 * 改图助手输入框的弹性边（用户 2026-11-30 拍板，ADR 0175 修订）：拖着文件靠近输入框时边朝光标鼓起，进框收拢，
 * 松手在落点轻轻一陷再回来。几何与弹簧在 `elasticEdge.ts`。
 *
 * **静止时 DOM 一点不变**：只在拖拽进行中与回弹收尾时 `active`，这时调用方把输入框自己的底 / 投影 / 模糊 / 接收态
 * outline 让给这层 SVG 画（形状会变，矩形的 CSS 画不出来）；一停下就卸掉这层、回到原来的 CSS。
 *
 * 只**读**拖拽坐标：window 捕获阶段监听 dragover / dragleave / drop，不 preventDefault、不设 dropEffect——
 * 收不收文件仍只由输入框自己的 onDragOver / onDrop 决定（画布、主页的拖放行为不受影响）。
 * `enabled` 与输入框收文件的条件同一个（有面板、有可用 AI）；减少动态效果时整套不启动，接收态照旧是 `ui/dropZone`。
 */
export function useElasticComposerEdge({
  hostRef,
  enabled,
  accepting,
}: {
  hostRef: RefObject<HTMLElement | null>
  enabled: boolean
  accepting: boolean
}): { active: boolean; layer: ReactNode } {
  const [active, setActive] = useState(false)
  const [box, setBox] = useState<{ w: number; h: number } | null>(null)
  const pts = useRef<EdgePoint[]>([])
  const size = useRef({ w: 0, h: 0 })
  const cursor = useRef<{ x: number; y: number } | null>(null)
  const raf = useRef(0)
  const last = useRef(0)
  const idle = useRef<ReturnType<typeof setTimeout> | null>(null)
  const paths = useRef<(SVGPathElement | null)[]>([])
  const enabledRef = useRef(enabled)
  enabledRef.current = enabled

  const draw = useCallback(() => {
    const d = ringPath(pts.current)
    for (const p of paths.current) p?.setAttribute('d', d)
  }, [])

  const step = useCallback(
    (now: number) => {
      const dt = Math.min(32, now - last.current) / (1000 / 60)
      last.current = now
      const { w, h } = size.current
      const moving = stepSpring(pts.current, targetsFor(pts.current, w, h, cursor.current), dt)
      draw()
      if (moving || cursor.current) {
        raf.current = requestAnimationFrame(step)
        return
      }
      raf.current = 0
      setActive(false)
    },
    [draw],
  )

  const kick = useCallback(() => {
    if (raf.current) return
    last.current = performance.now()
    raf.current = requestAnimationFrame(step)
  }, [step])

  /** 第一次有反应时按输入框此刻的尺寸 / 圆角建点 */
  const arm = useCallback((host: HTMLElement) => {
    if (raf.current && pts.current.length) return
    const w = host.offsetWidth
    const h = host.offsetHeight
    const r = parseFloat(getComputedStyle(host).borderTopLeftRadius) || 0
    size.current = { w, h }
    pts.current = buildRing(w, h, r)
    setBox({ w, h })
    setActive(true)
  }, [])

  useEffect(() => {
    const release = () => {
      cursor.current = null
      if (idle.current) clearTimeout(idle.current)
      idle.current = null
      if (pts.current.length) kick()
    }
    const onOver = (e: DragEvent) => {
      const host = hostRef.current
      if (!host || !enabledRef.current || !hasFiles(e) || prefersReducedMotion()) return
      const r = host.getBoundingClientRect()
      const at = { x: e.clientX - r.left, y: e.clientY - r.top }
      const near = at.x > -RANGE && at.x < r.width + RANGE && at.y > -RANGE && at.y < r.height + RANGE
      if (!near && !raf.current) return
      if (near) arm(host)
      cursor.current = near ? at : null
      kick()
      if (idle.current) clearTimeout(idle.current)
      idle.current = setTimeout(release, IDLE_MS)
    }
    const onLeave = (e: DragEvent) => {
      // 拖出窗口：relatedTarget 为 null（在元素之间穿行时不是）
      if (e.relatedTarget === null) release()
    }
    const onDrop = () => {
      // 落在输入框里才「接住」（输入框外松手不会收这个文件，也就不陷）
      const at = cursor.current
      const { w, h } = size.current
      if (at && pts.current.length && at.x >= 0 && at.x <= w && at.y >= 0 && at.y <= h) landAt(pts.current, w, h, at)
      release()
    }
    window.addEventListener('dragover', onOver, true)
    window.addEventListener('dragleave', onLeave, true)
    window.addEventListener('drop', onDrop, true)
    return () => {
      window.removeEventListener('dragover', onOver, true)
      window.removeEventListener('dragleave', onLeave, true)
      window.removeEventListener('drop', onDrop, true)
      if (idle.current) clearTimeout(idle.current)
      if (raf.current) cancelAnimationFrame(raf.current)
      raf.current = 0
    }
  }, [hostRef, arm, kick])

  // 这层刚挂上：先按当前点画一帧，免得第一帧空白
  useEffect(() => {
    if (active) draw()
  }, [active, box, draw])

  const layer =
    active && box ? (
      // 画的是输入框外框本身，不是图标：iconography.test 的内联 svg 豁免表登记 1 个
      <svg
        aria-hidden
        data-ai-composer-elastic
        data-accepting={accepting || undefined}
        className="pointer-events-none absolute -inset-3 overflow-visible"
        viewBox={`${-PAD} ${-PAD} ${box.w + 2 * PAD} ${box.h + 2 * PAD}`}
      >
        {(['glow', 'body', 'edge', 'ring'] as const).map((k, i) => (
          <path
            key={k}
            data-part={k}
            ref={(el) => {
              paths.current[i] = el
            }}
          />
        ))}
      </svg>
    ) : null

  return { active, layer }
}
