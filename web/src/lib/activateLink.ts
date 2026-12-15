import { onDesktopActivate } from '@/lib/desktop'
import { useLicenseStore } from '@/store/licenseStore'
import { useUiStore } from '@/store/uiStore'

/**
 * `tavotto://activate?code=TVK-XXXX-XXXX-XXXX` 链接到达之后怎么办（ADR 0242）。
 *
 * **与 `src-tauri/src/activate_link.rs::parse_activate_url` 严格同源**（壳先校一遍，页面再校一遍，防纵深）：两侧同读
 * `tests/golden/activate_link_vectors.json`。只预填、绝不自动提交——链接是任何网页都能发出的外部输入，
 * 联网激活必须是用户看着格子里的码、自己点一下「激活」。码是凭据：不写日志、不进遥测。
 */

const SCHEME = 'tavotto'
const ACTION = 'activate'
const SHAPE = /^TVK-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}$/

/** 一条激活链接里的激活码（规整成 `TVK-XXXX-XXXX-XXXX`）；任何不合规都是 `null` */
export function parseActivateCode(input: string): string | null {
  let url: URL
  try {
    url = new URL(input.trim())
  } catch {
    return null
  }
  // 非特殊 scheme 下 WHATWG URL 把 `activate` 放进 host（opaque host，大小写原样）
  if (
    url.protocol.toLowerCase() !== `${SCHEME}:` ||
    url.hostname.toLowerCase() !== ACTION ||
    url.username !== '' ||
    url.password !== '' ||
    url.port !== '' ||
    (url.pathname !== '' && url.pathname !== '/')
  ) {
    return null
  }
  const codes = url.searchParams.getAll('code')
  if (codes.length !== 1) return null
  return canonical(codes[0])
}

/** 已经是「码」本身（不是整条链接）时的同一道形状校验：`tvk-abcd-…` → `TVK-ABCD-…`，不合形状 `null` */
export function canonical(code: string): string | null {
  const up = code.toUpperCase()
  return SHAPE.test(up) ? up : null
}

export type ActivateLinkOutcome = 'prefilled' | 'opened' | 'dropped'

/**
 * 一个经过校验的码到了：
 *   * 授权入口没开（`enabled === false`）：丢弃，Pro 页根本不存在；
 *   * 已激活 / 买断 / 过期 / 离线……（不是「没有激活」）：**不覆盖**，只把 Pro 页打开给用户看当前状态；
 *   * `none` / `revoked`：交给 `licenseStore.prefill`，打开 Pro 页，由 `LicenseRow` 把码填进格子（不提交）。
 */
export async function receiveActivateCode(raw: string): Promise<ActivateLinkOutcome> {
  const code = canonical(raw)
  if (!code) return 'dropped'
  const lic = useLicenseStore.getState()
  if (lic.status === null) await lic.load()
  const status = useLicenseStore.getState().status
  if (!status || status.enabled !== true) return 'dropped'
  useUiStore.getState().setProOpen(true)
  if (status.state !== 'none' && status.state !== 'revoked') return 'opened'
  useLicenseStore.setState({ prefill: code })
  return 'prefilled'
}

/** 浏览器 e2e 里模拟「链接到达」的接缝：`window.dispatchEvent(new CustomEvent(ACTIVATE_LINK_DOM_EVENT, { detail: { code } }))` */
export const ACTIVATE_LINK_DOM_EVENT = 'tavotto:activate-link'

/**
 * 订阅链接到达：桌面壳（`tavotto:activate-pending` 提醒 + `take_pending_activate` 取货，冷启动也在订阅时取一次）
 * 与上面那个 DOM 接缝。两路都过 `receiveActivateCode` 同一道校验。返回取消订阅。
 */
export function listenActivateLinks(): () => void {
  const onDom = (e: Event) => {
    const detail = (e as CustomEvent<{ code?: unknown }>).detail
    if (typeof detail?.code === 'string') void receiveActivateCode(detail.code)
  }
  window.addEventListener(ACTIVATE_LINK_DOM_EVENT, onDom)
  let unlisten: (() => void) | undefined
  let disposed = false
  void onDesktopActivate((code) => void receiveActivateCode(code)).then((u) => {
    if (disposed) u()
    else unlisten = u
  })
  return () => {
    disposed = true
    window.removeEventListener(ACTIVATE_LINK_DOM_EVENT, onDom)
    unlisten?.()
  }
}
