import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { installConsoleCapture } from './diagnostics/detail'
import { installUnexpectedErrorCapture } from './lib/unexpectedErrors'
import { ErrorBoundary } from './components/ErrorBoundary'
import { WindowControls } from './components/WindowControls'
import { IconProvider } from './components/ui/Icon'
import { installIconMotion } from './components/ui/iconMotion'
import {
  bootFailureView,
  bootstrapDesktopSession,
  restoreUnspentCredential,
  dragRegionProps,
  hasDesktopShell,
  setDesktopMenuLocale,
  windowChrome,
} from './lib/desktop'
import { waitForStartupExtras } from './lib/startupProbe'
import { currentLocale, ensureLocaleLoaded, i18n, initI18n, t } from './i18n'
import { installInputModality } from './lib/inputModality'
import { registerChartFallbackFonts } from './lib/chartFallbackFonts'
import { registerFigureFonts } from './lib/sourceFontCache'
import { applyTheme } from './lib/theme'
import { useUiStore } from './store/uiStore'
import './index.css'

// i18n 必须在挂载 React **之前**就位：下面那个「桌面会话建立失败」的页面
// 根本走不到 React，它也得有翻译。
// 「发送问题反馈」的 console 环（ADR 0118 修订）：越早装越好，启动期的报错也要进环。只写内存。
installConsoleCapture()
// 意外错误卡的来源（订阅上面那一份 window 监听 + 引擎 500 出口）；卡片只在「发送问题反馈」开着时才会出现
installUnexpectedErrorCapture()
// 图标微动效（ADR 0156）：点按钮 / 指针进按钮时播按钮里那枚图标的动作，委托在 document 上只装一次
installIconMotion()
initI18n()
document.documentElement.lang = currentLocale()

// 外观（设置 › 通用 › 外观）：首帧之前的那一次落点在 index.html <head> 的同步脚本里（这个模块是延迟执行的，
// 跑到这里时浏览器可能已经画过一帧）；这里是对账——以 uiStore 读出的偏好为准再落一次。
// 下面那个不经 React 的「会话建立失败」页也读同一套 CSS 变量（宪法第二十八节）
applyTheme(useUiStore.getState().theme)
// 输入方式：指针操作之后程序化挪焦点不画键盘焦点环（`lib/inputModality`、index.css）
installInputModality()
// 图表预览里点名的自带字体（只登记地址，用到才取）
registerFigureFonts()

// 原生菜单的文案在壳里另有一份（Rust 在 webview 起来之前就要建菜单）。
// 这条通知**放在这儿而不是放进 `@/i18n`**：i18n 模块被 store / lib / 单测到处
// import，让它反过来依赖 `lib/desktop` 会绕成环。浏览器模式下这两句都是 no-op。
// 头一次是**汇报**当前生效的语言（可能只是跟随系统），后面每一次
// languageChanged 都来自用户在设置里换语言（`setLocale` 是唯一入口）——
// 只有后者算「亲手选的」，壳据此决定要不要把它记成跨重启的偏好。
void setDesktopMenuLocale(currentLocale())
i18n.on('languageChanged', (lng) => void setDesktopMenuLocale(lng, true))

const rootEl = document.getElementById('root')!

// Windows 无框窗口（窗框 menu-button）右上角的窗口按钮：单独一个根——会话失败页 / 崩溃页取代
// #root 里的整棵树时，最小化 / 关闭也得还在
if (windowChrome() === 'menu-button') {
  const controlsEl = document.createElement('div')
  document.body.append(controlsEl)
  createRoot(controlsEl).render(
    <StrictMode>
      <IconProvider>
        <WindowControls />
      </IconProvider>
    </StrictMode>,
  )
}

// 走到这里 = 应用的整个模块图都已加载：撤销 index.html 的开机看门狗计时（之后的会话交换有自己的请求时限）
window.__tavottoBoot?.done()

// 桌面模式先换会话（fragment nonce → HttpOnly cookie）再挂载：store 一挂载就会
// 发 API，会话没建立时全是 401。浏览器模式下 bootstrap 立即返回 skipped。
// 二档翻译与会话交换并行。分块如果一直没有回音，先用已经随包加载的回退文案，
// 到达后 bindI18nStore: 'added' 会刷新界面。只限制翻译的等待，不提前结束会话交换。
void Promise.all([
  bootstrapDesktopSession(),
  waitForStartupExtras(ensureLocaleLoaded(currentLocale()), 1_000),
]).then(([r]) => {
  if (r === 'failed' || r === 'unauthenticated') {
    // 极少数情况（nonce 被吃掉/重复使用，或没有会话的手敲地址）：
    // 给出可操作的提示而不是白屏 + 一串 401
    // 不经 React（会话都没有，React 树里的 store 一挂上就是一串 401），但外观照样走 token：
    // 与崩溃页同一副——panel 圆角、对话框投影、17 / 600 标题、13 正文、一颗主按钮「重新加载」
    const div = document.createElement('div')
    div.setAttribute('data-boot-failure', '')
    // 桌面主窗口没有可拖的系统标题栏（窗框 overlay / menu-button）：这一页取代了整棵树，空白处得是拖动区，否则窗口拖不动（Codex #994）
    for (const [k, v] of Object.entries(dragRegionProps('self'))) div.setAttribute(k, v)
    div.setAttribute(
      'style',
      'display:flex;height:100%;align-items:center;justify-content:center;padding:16px;' +
        'background:var(--color-bg);font-family:var(--font-sans)',
    )
    const card = document.createElement('div')
    card.setAttribute('role', 'alert')
    card.setAttribute(
      'style',
      'display:flex;flex-direction:column;gap:16px;width:420px;max-width:100%;padding:20px;' +
        'border-radius:var(--radius-panel);background:var(--color-surface);box-shadow:var(--shadow-dialog)',
    )
    const body = document.createElement('p')
    body.setAttribute('style', 'margin:0;font-size:13px;line-height:1.6;color:var(--color-ink-2)')
    const view = bootFailureView(r, hasDesktopShell())
    body.textContent = t(view.key, { ns: 'workspace' })
    const reload = document.createElement('button')
    reload.type = 'button'
    reload.setAttribute('data-boot-reload', '')
    reload.textContent = t('actions.reload')
    reload.setAttribute(
      'style',
      'align-self:flex-end;height:32px;padding:0 14px;border:0;border-radius:9999px;' +
        'font:13px var(--font-sans);background:var(--color-ink);color:var(--color-surface)',
    )
    reload.addEventListener('click', () => {
      restoreUnspentCredential()
      location.reload()
    })
    if (view.reload) card.append(body, reload)
    else card.append(body)
    div.append(card)
    rootEl.replaceChildren(div)
    return
  }
  registerChartFallbackFonts()
  createRoot(rootEl).render(
    <StrictMode>
      <ErrorBoundary diagnostics>
        {/* 图标默认档在根上给（Icon.tsx）：不写 size 的图标拿到 14px / 1.75 描边 */}
        <IconProvider>
          <App />
        </IconProvider>
      </ErrorBoundary>
    </StrictMode>,
  )
})
