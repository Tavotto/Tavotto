/**
 * 开发预览：新手引导（故事线，ADR 0229）单独挂起来，给评审与截图对照用。**只在 `vite` 开发服务器上可达**
 * （`/story-preview.html`）：生产构建的入口只有 `index.html`，这个页面与本模块都不进产物（构建后的产物检查与
 * `storyUnreachable.test.ts` 看护）。预览只是把组件挂上，不改任何应用状态：「完成 / 离开 / 回到原项目」只记在页面标题上。
 *
 * 查询参数：`theme=light|dark`；`returnTo=<项目名>` 模拟老用户（收尾主按钮回原项目）。
 */
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { StoryOnboarding } from '@/components/onboarding/story/StoryOnboarding'
import { IconProvider } from '@/components/ui/Icon'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { currentLocale, initI18n } from '@/i18n'
import { applyTheme, isThemePref } from '@/lib/theme'
import '@/index.css'

if (!import.meta.env.DEV) throw new Error('story preview is dev-only')

const q = new URLSearchParams(window.location.search)
initI18n()
document.documentElement.lang = currentLocale()
const theme = q.get('theme')
applyTheme(isThemePref(theme) ? theme : 'system')
const returnName = q.get('returnTo')
const note = (what: string) => {
  document.title = `story preview · ${what}`
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <IconProvider>
      <TooltipProvider>
        {/* 应用里引导层铺满整个窗口（第 5 层接入口时同样是一层全窗的覆盖） */}
        <div className="fixed inset-0 flex flex-col">
          <StoryOnboarding
            onFinish={(intent) => note(`finish:${intent}`)}
            onLeave={() => note('leave')}
            returnTo={returnName ? { name: returnName } : null}
            onReturn={() => note('return')}
          />
        </div>
      </TooltipProvider>
    </IconProvider>
  </StrictMode>,
)
