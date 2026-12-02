import { create } from 'zustand'
import { fetchAiCapabilities } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'

/**
 * 「从数据到图」开关 `ai.data_figure.enabled`（能力接口的 `data_figure_enabled`）在首页的读法（本机级，不属于项目：不随换项目清）。
 * 字段缺失（老后端）一律当关；旧表单的 `taf_enabled` 不在这里读。
 *
 * 后端只有 `GET /api/ai/capabilities` 带这个开关，而它第一次调用要探测本机的编码助手、可能很慢。
 * 所以首页**不等它**：先按本机记的「上次读到的」画（读写都不假设存储可用），再在后台问一次，回来不一样才换版。
 * 本机还没有记录时（新装、或刚从上一版升级上来）按**产品缺省**画：1.0 起缺省为开，所以绝大多数人首次启动一次都不换版。
 * 缓存键 `tavotto.data-figure-enabled`：1.0 之前的键 `tavotto.taf-enabled` 不再读——
 * 那里的 '0' 多半是上一版「缺省关」顺手记下的，不代表用户关过它；读它会让所有老用户升级后的首次启动先按关画、再换版。
 * 浏览器试用版（playground）与 Codex 内嵌画布没有首页，但画布 / 属性页共用的组件（`useHasDataFiles`、`ErrorKindRow`）会读本 store，
 * 而它们没有后端、没有能力接口：入口文件在挂载之前调 `pinTafFlagOff()` 把它钉成「关、已定」，缺省的「开」只属于有后端的主界面
 * （`tafFlagStore.initial.test.ts` 看护两个入口都调了它）。
 * 只有「显式关了它」的人，在刚改完设置后的那一次启动会换一次版（那次缓存还是旧值）；之后都是对的。
 * 读不到（网络、老后端）一律当没变，不报错、不重试。
 */
const CACHE_KEY = 'tavotto.data-figure-enabled'
/** 产品缺省（与后端 `ai_data_gate.default()` 同源：1.0 起为开） */
const PRODUCT_DEFAULT = true

function readCache(): boolean {
  try {
    const v = window.localStorage.getItem(CACHE_KEY)
    if (v === '1') return true
    if (v === '0') return false
  } catch {
    /* 存储不可用：按缺省 */
  }
  return PRODUCT_DEFAULT
}

function writeCache(on: boolean): void {
  try {
    window.localStorage.setItem(CACHE_KEY, on ? '1' : '0')
  } catch {
    /* 存不下不影响这次 */
  }
}

interface TafFlagStore {
  enabled: boolean
  /** 已经向后端问过一次（成功过） */
  settled: boolean
  refresh: () => Promise<void>
}

let inflight: Promise<void> | null = null

/** 没有后端的构建（浏览器试用版、Codex 内嵌画布）：在挂载之前调一次，开关恒为关，不请求、不写缓存 */
export function pinTafFlagOff(): void {
  useTafFlagStore.setState({ enabled: false, settled: true })
}

export const useTafFlagStore = create<TafFlagStore>((set, get) => ({
  enabled: readCache(),
  settled: false,
  refresh: () => {
    if (get().settled) return Promise.resolve()
    // 助手面板那边已经探测过就直接用它的结果，不再多问一次
    const known = useAiStore.getState().caps
    if (known) {
      const on = known.data_figure_enabled === true
      writeCache(on)
      set({ enabled: on, settled: true })
      return Promise.resolve()
    }
    if (inflight) return inflight
    inflight = fetchAiCapabilities(false)
      .then((caps) => {
        const on = caps?.data_figure_enabled === true
        writeCache(on)
        set({ enabled: on, settled: true })
      })
      .catch(() => {
        /* 读不到当没变 */
      })
      .finally(() => {
        inflight = null
      })
    return inflight
  },
}))
