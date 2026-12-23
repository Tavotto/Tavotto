import { useEffect } from 'react'
import { msg } from '@/i18n'
import { useChartGalleryStore } from '@/store/chartGalleryStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'

/** 图库里点过「使用我的数据」：备选出来后选中那种画法；这张表画不了就用状态胶囊说一句。只用一次，换项目作废 */
export function useWantedChart() {
  const wanted = useChartGalleryStore((s) => s.wanted)
  const phase = useDataFigureStore((s) => s.phase)
  const candidates = useDataFigureStore((s) => s.candidates)
  const thumbs = useDataFigureStore((s) => s.thumbs)
  const group = useDataFigureStore((s) => s.group)
  const session = useDataFigureStore((s) => s.session)
  useEffect(() => {
    if (!wanted) return
    const { clearWanted } = useChartGalleryStore.getState()
    if (!wanted.guard.still()) return clearWanted()
    if (phase !== 'ready' || group || candidates.length === 0) return
    const hit = candidates.find((c) => wanted.codes.includes(c.title_code) && thumbs[c.id] !== 'failed')
    if (!hit) {
      if (session === wanted.before) return
      clearWanted()
      useUiStore.getState().setStatus(msg('ai:dataFigureV2.gallery.notFit', { name: wanted.title }))
      return
    }
    if (thumbs[hit.id] !== 'ready') return
    useDataFigureStore.getState().selectPreview(hit.id)
    clearWanted()
  }, [wanted, phase, candidates, thumbs, group, session])
}
