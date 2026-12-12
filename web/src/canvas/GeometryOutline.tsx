import type { ElementGeometry } from '@/lib/api'
import { geomPathD } from '@/lib/pathGeom'

const HOVER = { strokeOpacity: 'var(--sel-hover-opacity)' } as const

/**
 * 沿**真实路径**的选中 / hover 描示（曲线、fill_between、多边形、PathPatch）。
 *
 * 为什么不是矩形：这些图形的包围盒里绝大部分是空白，画成矩形用户根本认不出
 * 选中的是哪一个（两条交叉曲线的框一模一样）。**只描边、不着色**（2026-10-07 设计审计 §10.1）：
 * 此前填充类补一层 12% 的蓝，改颜色的时候用户看到的是偏蓝的色。
 *
 * `clip` 是引擎给的矩形裁剪框：曲线的数据可能伸到子图之外，matplotlib 画的
 * 时候裁掉了，轮廓不裁就会在图上多出一截根本不存在的墨迹。
 */
export function GeometryOutline({
  id,
  geom,
  toPoint,
  hover,
}: {
  id: string
  geom: ElementGeometry
  toPoint: (p: [number, number]) => { x: number; y: number }
  hover?: boolean
}) {
  const d = geomPathD(geom, toPoint)
  if (!d) return null
  const clipId = `mmclip-${id.replace(/[^A-Za-z0-9_-]/g, '_')}`
  const c = geom.clip
  const a = c ? toPoint([c[0], c[1]]) : null
  const b = c ? toPoint([c[0] + c[2], c[1] + c[3]]) : null
  return (
    <>
      {c && a && b && (
        <clipPath id={clipId}>
          <rect
            x={Math.min(a.x, b.x)}
            y={Math.min(a.y, b.y)}
            width={Math.abs(b.x - a.x)}
            height={Math.abs(b.y - a.y)}
          />
        </clipPath>
      )}
      <path
        data-element-outline={hover ? 'hover' : 'selected'}
        d={d}
        clipPath={c ? `url(#${clipId})` : undefined}
        fill="none"
        stroke="var(--color-sel)"
        strokeWidth={1.5}
        strokeLinejoin="round"
        strokeLinecap="round"
        style={hover ? HOVER : undefined}
      />
    </>
  )
}
