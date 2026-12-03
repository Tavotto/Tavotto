/**
 * 开发预览：新手引导（故事线，ADR 0229）单独挂起来，给评审与截图对照用。**只在 `vite` 开发服务器上可达**
 * （`/story-preview.html`）：生产构建的入口只有 `index.html`，这个页面与本模块都不进产物（构建后的产物检查与
 * `storyUnreachable.test.ts` 看护）。预览只是把组件挂上，不改任何应用状态：「完成 / 离开 / 回到原项目」只记在页面标题上。
 *
 * 查询参数：
 *   `theme=light|dark`；`returnTo=<项目名>` 模拟老用户（收尾主按钮回原项目）；
 *   `ai=none|connected`：把本页读到的能力表改成「一个 AI 都没连」/「已连上一个 Key 连接」（不传 = 后端原样）；
 *   `dataFigure=0|1`：本页读到的「从数据到图」开关（不传 = 后端原样）；
 *   `pro=0|1`：本页读到的许可状态是否「入口可见」（不传 = 后端原样）；
 *   `locale=en-US|zh-CN`：本页的界面语言（不写偏好）；
 *   `fit=<n>`：把助手站左栏钉在 `LEFT_FITS` 的第 n 档（不实测）。布局检查脚本另用 `window.__storyPinFit(n | null)` 在同一页里
 *   临时钉一档，独立核对「再高一档确实放不下」。
 * 这三项只改**本页**读到的响应（包一层 `fetch`），不碰后端、不改任何设置与连接；舞台 iframe 是另一扇窗，不受影响。
 */
import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { StoryOnboarding } from '@/components/onboarding/story/StoryOnboarding'
import { IconProvider } from '@/components/ui/Icon'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { currentLocale, initI18n } from '@/i18n'
import { applyTheme, isThemePref } from '@/lib/theme'
import '@/index.css'

if (!import.meta.env.DEV) throw new Error('story preview is dev-only')

const q = new URLSearchParams(window.location.search)
// `locale=en-US|zh-CN`：只给这一页定界面语言（不写偏好）；不传 = 产品自己的判定
const locale = q.get('locale')
initI18n(locale === 'en-US' || locale === 'zh-CN' ? locale : undefined)
document.documentElement.lang = currentLocale()
const theme = q.get('theme')
applyTheme(isThemePref(theme) ? theme : 'system')
const returnName = q.get('returnTo')

const aiMode = q.get('ai')
const dataFigure = q.get('dataFigure')
const pro = q.get('pro')
if (aiMode || dataFigure || pro) {
  const realFetch = window.fetch.bind(window)
  const pathOf = (input: RequestInfo | URL) => new URL(input instanceof Request ? input.url : String(input), location.href).pathname
  window.fetch = async (input, init) => {
    const path = pathOf(input)
    if (path === '/api/ai/capabilities' && (aiMode || dataFigure)) {
      const res = await realFetch(input, init)
      const caps = (await res.json()) as Record<string, unknown>
      if (aiMode === 'none') caps.connections = []
      if (aiMode === 'connected')
        caps.connections = [
          { id: 'preview-deepseek', vendor: 'deepseek', label: 'DeepSeek', logo: 'deepseek', state: 'ready', models: ['deepseek-chat'], default_model: 'deepseek-chat', route: 'builtin' },
        ]
      if (dataFigure) caps.data_figure_enabled = dataFigure === '1'
      return new Response(JSON.stringify(caps), { status: res.status, headers: { 'content-type': 'application/json' } })
    }
    if (path === '/api/license/status' && pro) {
      const status =
        pro === '1'
          ? { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }
          : { enabled: false }
      return new Response(JSON.stringify(status), { headers: { 'content-type': 'application/json' } })
    }
    return realFetch(input, init)
  }
}
const note = (what: string) => {
  document.title = `story preview · ${what}`
}

declare global {
  interface Window {
    __storyPinFit?: (level: number | null) => void
  }
}
const fitParam = q.get('fit')
/** 助手站气泡墙：wall=flat（平面墙）| tilt（透视斜面墙，缺省） */
const wallParam = q.get('wall') === 'flat' ? 'flat' : 'tilt'
function Preview() {
  const [pin, setPin] = useState<number | null>(fitParam != null && /^\d+$/.test(fitParam) ? Number(fitParam) : null)
  useEffect(() => {
    window.__storyPinFit = setPin
    return () => {
      delete window.__storyPinFit
    }
  }, [])
  return (
    <StoryOnboarding
      onFinish={(intent) => note(`finish:${intent}`)}
      onLeave={() => note('leave')}
      returnTo={returnName ? { name: returnName } : null}
      onReturn={() => note('return')}
      pinFit={pin}
      wall={wallParam}
    />
  )
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <IconProvider>
      <TooltipProvider>
        {/* 应用里引导层铺满整个窗口（第 5 层接入口时同样是一层全窗的覆盖） */}
        <div className="fixed inset-0 flex flex-col">
          <Preview />
        </div>
      </TooltipProvider>
    </IconProvider>
  </StrictMode>,
)
