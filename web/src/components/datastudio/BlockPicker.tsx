import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { aiDataFigureDiscard, aiDataFigurePropose, aiDataThumbnailBlob, type AiDataBlock } from '@/lib/api'
import { blockName, type TableRef } from '@/lib/dataFigure'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { currentProjectId } from '@/lib/session'
import { reserveBackendSession, useDataFigureStore } from '@/store/dataFigureStore'
import { FigureThumb } from './FigureThumb'

/**
 * 一张工作表里放着几块数据（ADR 0247 修订 2026-12-23）：每块一张卡——按规则画出的首选图、名字、行列数，点一张就读那一块、照常出备选。
 * 小图不调模型（`understand: false`），逐块取；取不到只是没有小图，照样能点。后端的候选会话只有几个名额（与留存草稿共用），
 * 所以这里同一时刻只占一个：出备选 → 把小图整张取回本地 → 放掉会话，再轮到下一块。
 */
export function BlockPicker({ sheet, blocks }: { sheet: TableRef; blocks: AiDataBlock[] }) {
  const { t } = useTranslation('ai')
  const [thumbs, setThumbs] = useState<Record<string, string>>({})
  useEffect(() => {
    const pj = currentProjectId()
    const ctl = new AbortController()
    const urls: string[] = []
    void (async () => {
      for (const b of blocks) {
        if (ctl.signal.aborted) return
        // 先腾名额：这里的临时会话，加上点了某一块之后那份正式草稿，不许把留存的草稿挤掉
        reserveBackendSession()
        let session: string | null = null
        try {
          // 不带 signal：掐掉请求拿不到会话号，后端照样建出来、没人放
          const res = await aiDataFigurePropose({ table: sheet.path, ...(sheet.sheet == null ? {} : { sheet: sheet.sheet }), region: b.region, render: 'lazy', understand: false }, pj)
          if (res.kind !== 'candidates') continue
          session = res.session
          if (ctl.signal.aborted || !res.items[0]) continue
          const blob = await aiDataThumbnailBlob(candidatesFromResponse([res.items[0]], pj)[0]!.thumb, ctl.signal)
          if (!blob || ctl.signal.aborted) continue
          const url = URL.createObjectURL(blob)
          urls.push(url)
          setThumbs((m) => ({ ...m, [b.region]: url }))
        } catch {
          // 这一块没有小图：名字与行列数还在，照样能选
        } finally {
          if (session) void aiDataFigureDiscard(session, pj).catch(() => undefined)
        }
      }
    })()
    return () => {
      ctl.abort()
      urls.forEach((u) => URL.revokeObjectURL(u))
      setThumbs({})
    }
  }, [sheet.path, sheet.sheet, blocks])
  return (
    <div data-block-picker className="flex flex-col gap-4">
      <p className="text-base text-ink">{t(sheet.sheet === null ? 'dataFigureV2.blocks.leadFile' : 'dataFigureV2.blocks.lead', { count: blocks.length })}</p>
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
            <span data-literal className="truncate px-0.5 pt-1 type-section">
              {blockName(b)}
            </span>
            <span className="truncate px-0.5 text-xs text-ink-3 tabular-nums">{t('dataFigureV2.list.fileMeta', { rows: b.rows, columns: b.width })}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
