import { create } from 'zustand'
import { fetchPanelFontFacts, type PanelFontFacts } from '@/lib/api'
import { engineTransport } from '@/lib/engineTransport'
import { currentProjectId } from '@/lib/session'
import { useAssetStore } from '@/store/assetStore'

/**
 * PDF 原件的字体事实，会话内记忆（T-005 补充，ADR 0139 修订 2026-11-24）。
 *
 * 画布在用户**单选**一张有脚本、没动过的 PDF 原件时才问一次（`request`），据此决定给不给「用脚本重画」角标。
 * 打开项目 / 扫描时不问：要把每份 PDF 的内容流走一遍，图多时白白拖慢打开；也不在这里跑任何脚本。
 *
 * 纪律：
 * - **瞬态**：只在内存，切项目（`clear()`）清空；不写进文档。
 * - 身份 = fileId + 素材清单里的 mtime：文件被脚本重写后 mtime 变，自然重新问。
 * - 读不出（请求失败 / `readable: false`）不说有问题，也不重试到烦人：同一身份只问一次。
 */
type Entry = PanelFontFacts | 'pending' | 'failed'

interface PdfFontFactsStore {
  epoch: number
  byKey: Record<string, Entry>
  /**
   * 试画时引擎环境缺这张图要的字（manifest 的 `glyphs_missing` 非空）、因此保留了原件的 PDF（同一个身份键）：
   * 画布角标据此改说「保留原件」的原因，而不再给「用脚本重画」（重画只会换成带方框的图）。文件一变身份键就变。
   */
  held: Record<string, true>
  hold: (fileId: string) => void
  /**
   * 用户动作触发的静默重画（`autoRedrawPdfOriginals`）已经有定论、不再试的 PDF（同一个身份键）：试画抛了错、引擎环境缺字。
   * 同一份文件在同一个项目代际里不重复跑那段必败的脚本；文件一变（mtime）身份键就变，自然重新有机会。
   * 因文档在等待期间变了而作废的**不**记在这里（那是瞬时的，下一次用户动作再试）。
   */
  settled: Record<string, true>
  settle: (fileId: string) => void
  request: (fileId: string) => void
  /**
   * 同 `request`，但返回的 Promise 在这份事实落地（或失败）后兑现——导出前默认重画要等它，
   * 不能让「重不重画」取决于点导出的快慢。最多等 `ENSURE_TIMEOUT_MS`，超时按「读不出」处理（不重画）。
   */
  ensure: (fileId: string) => Promise<void>
  clear: () => void
}

/** 导出前等字体事实的上限：读文件很快，等不到就当读不出，不卡住导出 */
export const ENSURE_TIMEOUT_MS = 8000

const inflight = new Map<string, Promise<void>>()

/** 这份 PDF 此刻的身份键（清单里没有它时为 null：不问） */
export function pdfFactsKey(fileId: string): string | null {
  const mtime = useAssetStore.getState().byId[fileId]?.mtime
  return mtime === undefined ? null : `${fileId}\0${mtime}`
}

export const usePdfFontFacts = create<PdfFontFactsStore>((set, get) => ({
  epoch: 0,
  byKey: {},
  held: {},
  settled: {},
  settle: (fileId) => {
    const key = pdfFactsKey(fileId)
    if (key !== null) set((s) => ({ settled: { ...s.settled, [key]: true } }))
  },
  hold: (fileId) => {
    const key = pdfFactsKey(fileId)
    if (key !== null) set((s) => ({ held: { ...s.held, [key]: true } }))
  },
  request: (fileId) => {
    void get().ensure(fileId)
  },
  ensure: (fileId) => {
    const key = pdfFactsKey(fileId)
    // MCP App 画布没有 HTTP 服务可问（`engineTransport`）：不给角标，照旧显示原件
    if (key === null || engineTransport()) return Promise.resolve()
    const known = inflight.get(key)
    if (known) return known
    if (Object.hasOwn(get().byKey, key)) return Promise.resolve()
    const born = get().epoch
    const pj = currentProjectId()
    const land = (entry: Entry) => {
      if (get().epoch !== born || pj !== currentProjectId()) return
      set((s) => ({ byKey: { ...s.byKey, [key]: entry } }))
    }
    const settled = fetchPanelFontFacts(fileId, pj).then(
      (facts) => land(facts.id === fileId ? facts : 'failed'),
      () => land('failed'),
    ).finally(() => {
      // 换项目后同名、同 mtime 可以再次占用这个键。旧请求只能释放自己。
      if (inflight.get(key) === settled) inflight.delete(key)
    })
    inflight.set(key, settled)
    set((s) => ({ byKey: { ...s.byKey, [key]: 'pending' } }))
    return settled
  },
  clear: () => {
    inflight.clear()
    set((s) => ({ epoch: s.epoch + 1, byKey: {}, held: {}, settled: {} }))
  },
}))

/** 这份 PDF 已知的字体事实；还没问 / 在问 / 读不出时为 undefined */
export function pdfFontFactsOf(fileId: string, byKey = usePdfFontFacts.getState().byKey): PanelFontFacts | undefined {
  const key = pdfFactsKey(fileId)
  const e = key === null ? undefined : byKey[key]
  return typeof e === 'object' && e.readable ? e : undefined
}

/** 这份 PDF 试画时因引擎环境缺字而保留了原件（见 `held`） */
export function pdfRedrawHeld(fileId: string, held = usePdfFontFacts.getState().held): boolean {
  const key = pdfFactsKey(fileId)
  return key !== null && held[key] === true
}

/** 这份 PDF 的静默重画已有定论（失败 / 缺字），不再自动试（见 `settled`） */
export function pdfRedrawSettled(fileId: string, settled = usePdfFontFacts.getState().settled): boolean {
  const key = pdfFactsKey(fileId)
  return key !== null && settled[key] === true
}
