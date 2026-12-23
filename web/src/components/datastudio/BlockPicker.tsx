import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { aiDataFigureDiscard, aiDataFigurePropose, type AiDataBlock } from '@/lib/api'
import { blockName, type TableRef } from '@/lib/dataFigure'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { currentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { FigureThumb } from './FigureThumb'

/**
 * 一张工作表里放着几块数据（ADR 0247 修订 2026-12-23）：每块一张卡——按规则画出的首选图、名字、行列数，点一张就读那一块、照常出备选。
 * 小图不调模型（`understand: false`），逐块取；取不到只是没有小图，照样能点。离开时放掉这些临时会话。
 */
export function BlockPicker({ sheet, blocks }: { sheet: TableRef; blocks: AiDataBlock[] }) {
  const { t } = useTranslation('ai')
  const [thumbs, setThumbs] = useState<Record<string, string | null>>({})
  useEffect(() => {
    const pj = currentProjectId()
    const ctl = new AbortController()
    const sessions: string[] = []
    const discard = (s: string) => void aiDataFigureDiscard(s, pj).catch(() => undefined)
    void (async () => {
      for (const b of blocks) {
        if (ctl.signal.aborted) return
        try {
          const res = await aiDataFigurePropose({ table: sheet.path, ...(sheet.sheet == null ? {} : { sheet: sheet.sheet }), region: b.region, render: 'lazy', understand: false }, pj, ctl.signal)
          if (res.kind !== 'candidates' || !res.items[0]) continue
          if (ctl.signal.aborted) return discard(res.session)
          sessions.push(res.session)
          const src = candidatesFromResponse([res.items[0]], pj)[0]!.thumb
          setThumbs((m) => ({ ...m, [b.region]: src }))
        } catch {
          // 这一块没有小图：名字与行列数还在，照样能选
        }
      }
    })()
    return () => {
      ctl.abort()
      sessions.forEach(discard)
    }
  }, [sheet.path, sheet.sheet, blocks])
  return (
    <div data-block-picker className="flex flex-col gap-4">
      <p className="text-base text-ink">{t('dataFigureV2.blocks.lead', { count: blocks.length })}</p>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-3">
        {blocks.map((b) => (
          <button
            key={b.region}
            type="button"
            data-block={b.region}
            title={b.columns.join('、')}
            onClick={() => useDataFigureStore.getState().select({ path: sheet.path, sheet: sheet.sheet, region: b.region })}
            className="flex min-w-0 flex-col gap-1 rounded-lg bg-surface-hover p-2 text-left outline-none transition-colors duration-fast hover:bg-surface-active focus-visible:focus-ring"
          >
            <FigureThumb src={thumbs[b.region] ?? null} alt="" className="aspect-16/10" />
            <span data-literal className="truncate px-0.5 pt-1 text-sm font-semibold text-ink">
              {blockName(b)}
            </span>
            <span className="truncate px-0.5 text-xs text-ink-3 tabular-nums">{t('dataFigureV2.list.fileMeta', { rows: b.rows, columns: b.width })}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
