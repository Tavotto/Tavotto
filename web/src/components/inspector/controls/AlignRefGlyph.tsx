import type { AlignRef } from '@/store/actions'

/**
 * 「对齐到」三档的小图：实线 = 对齐的基准，浅色块 = 被移动的对象。
 * 选区 = 虚线外框；关键对象 = 其中一个是实心；画布 = 实线页面。
 */
export function AlignRefGlyph({ kind }: { kind: AlignRef }) {
  return (
    <svg width={20} height={16} viewBox="0 0 20 16" fill="none" stroke="currentColor" strokeWidth={1.25} aria-hidden>
      {kind === 'page' && <rect x={2} y={1.5} width={16} height={13} rx={1} />}
      {kind === 'selection' && <rect x={2} y={1.5} width={16} height={13} rx={1} strokeDasharray="2.2 1.8" />}
      {kind === 'primary' ? (
        <>
          <rect x={2.5} y={2} width={6.5} height={12} rx={0.75} fill="currentColor" />
          <rect x={12} y={4.5} width={5} height={7} rx={0.75} />
        </>
      ) : (
        <>
          <rect x={5} y={4.5} width={4} height={7} rx={0.5} />
          <rect x={11.5} y={6.5} width={3.5} height={5} rx={0.5} />
        </>
      )}
    </svg>
  )
}
