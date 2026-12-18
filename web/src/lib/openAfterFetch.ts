import { hasDesktopShell } from './desktop'

/**
 * 「点一下 → 等服务端给地址 → 新标签打开」。必须在点击的同步段里调用：浏览器只在点击后短时间内
 * 允许开新标签，等回包再 `window.open` 会被静默拦掉。所以浏览器里先占住一个空白标签，拿到地址再
 * 导航，失败就关掉。桌面壳没有弹窗拦截，且只放行外链（空白页会被拒），仍在拿到地址后直接打开。
 */
export async function openAfterFetch(getUrl: () => Promise<string>): Promise<void> {
  const tab = hasDesktopShell() ? null : window.open('', '_blank')
  if (tab) tab.opener = null
  try {
    const url = await getUrl()
    if (tab && !tab.closed) tab.location.replace(url)
    else window.open(url, '_blank', 'noopener,noreferrer')
  } catch (e) {
    tab?.close()
    throw e
  }
}
