/**
 * 两句隐私说明各有两个放置方案，给维护者在真页面上挑：
 *  - `line`：常显的一行小字；
 *  - `entry`：收在一个「发给 AI 什么」的小入口里，点开才见（默认，更省地方）。
 * 选哪个：地址里带 `?privacy=line` / `?privacy=entry`，或 `localStorage['tavotto.demo.privacy']`。
 * **只是评审用的开关：维护者拍板后删掉这个文件，留下选中的那一个写法**（不是长期的用户设置）。
 */
export type PrivacyStyle = 'line' | 'entry'

export function privacyStyle(): PrivacyStyle {
  try {
    const q = new URLSearchParams(window.location.search).get('privacy')
    if (q === 'line' || q === 'entry') return q
    const v = window.localStorage.getItem('tavotto.demo.privacy')
    if (v === 'line' || v === 'entry') return v
  } catch {
    // 取不到就用默认
  }
  return 'entry'
}
