/**
 * 数据页「反馈绘图问题」把「项目 + 这张表」交给发送窗口（ADR 0231 二期）。
 * 判据的主语：点击那一刻 `diagSendStore.dataContext` 里是什么——必须与 `dataFigureStore.proposeInner` 发 `propose` 的那组参数同形（引擎凭它查来源登记）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAiCapabilities } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useAiStore } from '@/store/aiStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { dataContextOf } from '@/lib/dataFeedbackContext'
import { DataFeedbackLink } from './DataFeedbackLink'
import { resetDataFeedbackProbe } from './useDataFeedbackAvailable'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchAiCapabilities: vi.fn(),
}))

let root: Root
let host: HTMLDivElement
const ref = (path: string, sheet: string | null = null) => ({ path, sheet }) as never

beforeEach(() => {
  resetDataFeedbackProbe()
  useAiStore.setState({ caps: { data_feedback_available: true } as never })
  useDiagSendStore.setState({ capability: { enabled: true } as never, open: false, dataContext: null })
  useDataFigureStore.setState({ selected: null, group: null, prepared: null } as never)
  setCurrentProjectId('PJ-1')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setCurrentProjectId(null)
  vi.mocked(fetchAiCapabilities).mockReset()
})

const clickLink = async () => {
  await act(async () => root.render(<DataFeedbackLink />))
  await act(async () => {})
  const links = document.querySelectorAll<HTMLButtonElement>('[data-studio-feedback]')
  expect(links.length).toBe(1)
  await act(async () => links[0].click())
}

describe('dataContextOf：与 propose 请求同形', () => {
  it('单份：table + sheet（没有工作表就不带 sheet）', () => {
    useDataFigureStore.setState({ selected: ref('data/a.csv') } as never)
    expect(dataContextOf()).toEqual({ table: 'data/a.csv' })
    useDataFigureStore.setState({ selected: ref('data/b.xlsx', 'S1') } as never)
    expect(dataContextOf()).toEqual({ table: 'data/b.xlsx', sheet: 'S1' })
  })
  it('合画：只给 tables（各份路径与工作表），不再给 table', () => {
    useDataFigureStore.setState({ selected: ref('a.csv'), group: [ref('a.csv'), ref('b.xlsx', 'S2')] } as never)
    expect(dataContextOf()).toEqual({ tables: [{ path: 'a.csv' }, { path: 'b.xlsx', sheet: 'S2' }] })
  })
  it('读整理好的表：只给 prepared；合画时不带 prepared（与 propose 一致）', () => {
    useDataFigureStore.setState({ selected: ref('a.csv'), prepared: 'sid-1' } as never)
    expect(dataContextOf()).toEqual({ prepared: 'sid-1' })
    useDataFigureStore.setState({ group: [ref('a.csv'), ref('b.csv')] } as never)
    expect(dataContextOf()).toEqual({ tables: [{ path: 'a.csv' }, { path: 'b.csv' }] })
  })
  it('没有选中的表：null', () => {
    expect(dataContextOf()).toBeNull()
  })
})

describe('点击入口', () => {
  it('带着点击那一刻的项目与这张表打开窗口', async () => {
    useDataFigureStore.setState({ selected: ref('data/a.csv') } as never)
    await clickLink()
    const s = useDiagSendStore.getState()
    expect(s.open).toBe(true)
    expect(s.dataContext).toEqual({ pj: 'PJ-1', ctx: { table: 'data/a.csv' } })
  })
  it('没有选中的表：照旧只打开窗口，不带上下文（两个附件不出现）', async () => {
    await clickLink()
    expect(useDiagSendStore.getState().open).toBe(true)
    expect(useDiagSendStore.getState().dataContext).toBeNull()
  })
})
