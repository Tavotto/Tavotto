/** 「先停在数据页签」只认点得开的数据：清单里全是读不了的（`requirements.txt`、不成表的 `.txt`）不算。 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'
import { useHasOpenableData } from '@/components/datastudio/useHasDataFiles'
import type { AiDataFileEntry } from '@/lib/api'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useTafFlagStore } from '@/store/tafFlagStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const table = (path: string, status: 'ok' | 'unsure' | 'unreadable'): AiDataFileEntry => ({ path, size: 1, table: { status } as never })
const book = (status: 'ok' | 'unreadable' | null): AiDataFileEntry => ({
  path: 'b.xlsx',
  size: 1,
  sheets: [{ name: 's', hidden: false, rows: null, columns: null, status, code: null }],
})

async function openable(entries: AiDataFileEntry[], loading = false): Promise<boolean> {
  useTafFlagStore.setState({ enabled: true, refresh: vi.fn(async () => {}) })
  useDataFigureStore.setState({ files: loading ? { status: 'loading', entries } : { status: 'ready', entries, truncated: false } })
  let got = false
  const Probe = () => {
    got = useHasOpenableData()
    return null
  }
  const root = createRoot(document.createElement('div'))
  await act(async () => root.render(<Probe />))
  await act(async () => root.unmount())
  return got
}

describe('useHasOpenableData', () => {
  it('全是读不了的文本 / 工作簿、或清单为空：不算', async () => {
    expect(await openable([])).toBe(false)
    expect(await openable([table('requirements.txt', 'unreadable'), book('unreadable')])).toBe(false)
  })

  it('有一份可能点开的就算：认得准、没认准、没读到结论', async () => {
    const bad = table('requirements.txt', 'unreadable')
    for (const e of [table('a.csv', 'ok'), table('a.csv', 'unsure'), book('ok'), book(null), { path: 'big.csv', size: 1, table: null }, { path: 'b.xlsx', size: 1, sheets: null }]) {
      expect(await openable([bad, e])).toBe(true)
    }
  })

  it('重新扫描期间沿用上一份清单：画布不闪回去', async () => {
    expect(await openable([table('a.csv', 'ok')], true)).toBe(true)
  })
})
