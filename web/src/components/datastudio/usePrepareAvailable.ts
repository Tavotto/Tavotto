import { useEffect } from 'react'
import { currentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore, usesKeyConnection } from '@/store/dataPrepareStore'

/** 「让 AI 整理数据」此刻可用吗：后端两道开关开着（探测）且「读懂数据」在用的是 Key / 账号登录连接。`PrepareThread` 与备选区的引导句共用这一个判据。 */
export function usePrepareAvailable(): boolean {
  const choice = useDataFigureStore((s) => s.understandingChoice)
  const probed = usePrepareStore((s) => s.probed)
  useEffect(() => {
    void usePrepareStore.getState().probe()
  }, [])
  return probed?.pj === currentProjectId() && probed.ok && usesKeyConnection(choice)
}
