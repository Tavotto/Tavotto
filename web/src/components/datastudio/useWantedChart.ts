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
    const matches = candidates.filter((c) => wanted.codes.includes(c.title_code) && thumbs[c.id] !== 'failed')
    const hit = matches.find((c) => !c.reading)
    if (hit) {
      if (thumbs[hit.id] !== 'ready') return
      useDataFigureStore.getState().selectPreview(hit.id)
      return clearWanted()
    }
    // 只有另一种理解里有：和切换排点它一样走 `takeReading` 重新出图（只换预览的话右栏列角色与依据对不上），出来后再选中
    const other = wanted.switched ? undefined : matches.find((c) => c.reading)
    if (other) {
      if (thumbs[other.id] !== 'ready' || useDataFigureStore.getState().drawingId) return
      useChartGalleryStore.setState({ wanted: { ...wanted, switched: true } })
      useDataFigureStore.getState().takeReading(other.reading!)
      return
    }
    if (session === wanted.before && !wanted.switched) return
    clearWanted()
    useUiStore.getState().setStatus(msg('ai:dataFigureV2.gallery.notFit', { name: wanted.title }), 'info')
  }, [wanted, phase, candidates, thumbs, group, session])
}
