import { useEffect } from 'react'
import { applyBrushTo, useBrushStore } from '@/store/brushStore'

const CURSOR = `url("data:image/svg+xml,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" fill="white" stroke="black" stroke-width="1.6" stroke-linejoin="round"><path d="M3 21c0-4 1-7 5-7 2 0 3 1.5 3 3 0 3-4 4-8 4z"/><path d="M9.5 13.5 19 3.5c1-1 3 .8 2 2L12 15.5z"/></svg>',
)}") 3 21, crosshair`

/** 拿着样式刷时：画布上点哪张图就刷哪张，不触发选中与拖动；Esc 放下 */
export function BrushArm() {
  const armed = useBrushStore((s) => !!s.armed)
  const waiting = useBrushStore((s) => s.waiting.length > 0 || !!s.batch)
  useEffect(() => {
    if (!armed) return
    const target = (e: Event) => (e.target as HTMLElement).closest?.<HTMLElement>('[data-object-id]')
    const down = (e: PointerEvent) => {
      const el = target(e)
      if (!el || e.button !== 0) return
      e.preventDefault()
      e.stopPropagation()
      void applyBrushTo(el.dataset.objectId!)
    }
    const swallow = (e: MouseEvent) => { if (target(e)) { e.preventDefault(); e.stopPropagation() } }
    window.addEventListener('pointerdown', down, true)
    window.addEventListener('click', swallow, true)
    window.addEventListener('dblclick', swallow, true)
    return () => {
      window.removeEventListener('pointerdown', down, true)
      // 这一下 pointerdown 之后的 click 仍要吞掉，否则会选中目标图
      setTimeout(() => {
        window.removeEventListener('click', swallow, true)
        window.removeEventListener('dblclick', swallow, true)
      }, 350)
    }
  }, [armed])
  // 放下之后，点过的图、批量套用的图可能还在读取：Esc 照样能停
  const holding = armed || waiting
  useEffect(() => {
    if (!holding) return
    const key = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing) return
      e.preventDefault()
      e.stopPropagation()
      useBrushStore.getState().cancel()
    }
    window.addEventListener('keydown', key, true)
    return () => window.removeEventListener('keydown', key, true)
  }, [holding])
  return armed ? (
    <style>{`[data-object-id],[data-object-id] *{cursor:${CURSOR}!important}[data-object-id]:hover{outline:1.5px solid var(--color-accent);outline-offset:3px}`}</style>
  ) : null
}
