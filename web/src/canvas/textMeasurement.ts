/**
 * 画布上实际排好版的文本，量它未经变换的 border-box。文字外框的 padding 已经含了
 * 面板描边所需的空间。整像素 offsetHeight 会把 10.5 pt 的单行从 17.5 舍入到 18，
 * 边读边写使得打开一份图就能改变里面成百个标注的尺寸。
 */
import { anchoredRect, type Rect } from '@/lib/geometry'
import { WRITING_MODE_VERTICAL } from '@/lib/typography'
import type { TextObject } from '@/types/document'

type Axis = 'width' | 'height'

/**
 * 临时量 max-content 和首次挂载时没有 ResizeObserverEntry。
 * CSSOM 的 used value 是未缩放、未旋转的 CSS px，保留小数。
 * 不把百分数、auto 或空串解作像素。仅在确实有 border-box 时采用这个值。
 */
export function borderPixels(el: HTMLElement, axis: Axis): number | null {
  const style = el.ownerDocument.defaultView?.getComputedStyle(el)
  if (style?.boxSizing !== 'border-box') return null
  const px = style[axis]
  if (!px.endsWith('px')) return null
  const value = Number(px.slice(0, -2))
  return Number.isFinite(value) && value > 0 ? value : null
}

/**
 * 横排随内容长高，竖排随列数长宽。ResizeObserver 的 blockSize 已按排向选好了轴，
 * 没有这个读数的环境和初次同步测量共用 CSSOM。尺寸为零的隐藏对象留待下次。
 */
export function blockPixels(
  el: HTMLElement,
  vertical: boolean,
  entry?: ResizeObserverEntry,
): number {
  const measured = entry?.target === el ? entry.borderBoxSize?.[0]?.blockSize : undefined
  if (measured !== undefined && Number.isFinite(measured) && measured >= 0) return measured
  const size = borderPixels(el, vertical ? 'width' : 'height')
  return size ?? (vertical ? el.offsetWidth : el.offsetHeight)
}

/**
 * 改变行长和行数都沿用拖柄的页面坐标换算。用当前对象来算，不能在量宽时把先前量高
 * 得到的位移覆盖掉（字号变化常同时影响两个方向）。
 *
 * 横排第一行贴上边，竖排第一列贴右边。行内沿 align 保持原来的左端 / 中点 / 右端。
 * 这同时保证了只有行高变化时，旋转过的标签也不会离开引线。角度为 0 时只做局部换算。
 */
export function measuredTextRect(obj: TextObject, w: number, h: number): Rect {
  const vertical = obj.writingMode === WRITING_MODE_VERTICAL
  const start = obj.align === 'left' ? 0 : obj.align === 'right' ? 1 : 0.5
  const next = {
    x: obj.x + (obj.w - w) * (vertical ? 1 : start),
    y: obj.y + (obj.h - h) * (vertical ? start : 0),
    w,
    h,
  }
  return anchoredRect(obj, next, vertical ? 'w' : 's', obj.rotationDeg ?? 0)
}
