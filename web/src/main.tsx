/**
 * 主入口只做分流（ADR 0229 §2）：
 * - `/?stage=1`：新手引导右侧的舞台（同源 iframe）。`onboardingStage/entry` 先同步装隔离层、再动态加载舞台；
 * - 其余：应用本身（`appMain.tsx`）。
 * 两边都是动态加载：正常打开应用时，舞台的代码与夹具一个字节都不下载；舞台里也不会先求值应用入口的副作用
 * （会话交换、遥测、桌面菜单……）。
 */
// 全局样式随入口本身链接在 index.html 上（应用与舞台都用它，首帧之前就位；只是 CSS，不求值任何应用模块）
import './index.css'
import { bootUiScale } from './lib/uiScale'

// Vite 把入口 CSS 独立挂在 head 上。它加载失败时 JS 模块仍会成功，appMain 会撤销
// 看门狗并消耗一次性登录凭证，留下无样式、点不到的界面。在解析后的入口处先检查
// 同包的阻塞样式表，和 JS 分块共用一次重载预算。舞台不参与外层窗口的恢复。
function missingEntryStyle() {
  const links = document.head.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"][href^="/assets/"]')
  return Array.from(links).some((link) => {
    if (link.disabled || link.media) return false
    // 同源请求失败时 Chromium 和 WebKit 仍可留下空表，甚至在读取规则时抛 SecurityError。
    try {
      return !link.sheet?.cssRules.length
    } catch {
      return true
    }
  })
}

if (new URLSearchParams(window.location.search).get('stage') === '1') void import('./onboardingStage/entry')
else if (window.__tavottoBoot && missingEntryStyle()) window.__tavottoBoot.fail()
// 界面大小先落好再加载应用：开机读偏好要按缩放后的窗口宽度决定侧栏开合（有上限，绝不卡住启动）
else bootUiScale().then(() => import('./appMain')).catch(() => window.__tavottoBoot?.fail())
