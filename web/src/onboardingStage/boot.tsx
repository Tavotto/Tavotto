/**
 * 舞台的应用部分（由 `entry.ts` 在隔离层装好之后动态加载）：语言、外观、引擎出口，然后挂上 `StageApp`。
 *
 * 引擎出口默认不出门：画布上的图是快照里那一刻引擎真画出来的 SVG，没有可寻址的图片地址（`panelSrc` 回 null，画布照它的约定
 * 退回 SVG 显示），要重画 / 要位图一律不给。接示例副本那几站由 `StageApp` 临时换回真出口（只对副本放行，见 `isolation.ts`）。
 */
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { IconProvider } from '@/components/ui/Icon'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ensureLocaleLoaded, initI18n } from '@/i18n'
import { EngineError } from '@/lib/api'
import { setEngineTransport } from '@/lib/engineTransport'
import { applyTheme, isThemePref } from '@/lib/theme'
import { IDLE_COMMAND, initialLocaleOf } from './protocol'
import { StageApp } from './StageApp'
import { applyMoment } from './seed'
import '@/index.css'
import './stage.css'

const q = new URLSearchParams(window.location.search)
// 语言不按存储里的偏好探测（隔离层下读到的是内存副本）：先按占位命令的语言起，外层的命令带着它此刻的界面语言来，`StageApp` 随即切过去
// 语言在挂任何界面之前按地址定下（外层放在 iframe 地址里），首条命令到达前不会先画一帧别的语言
const initial = { ...IDLE_COMMAND, locale: initialLocaleOf(window.location.search) }
initI18n(initial.locale)
document.documentElement.lang = initial.locale
const theme = q.get('theme')
applyTheme(isThemePref(theme) ? theme : 'system')

setEngineTransport({
  render: (id) => {
    window.__stageBlocked?.push({ kind: 'fetch', url: `engine:render ${id}`, verdict: 'blocked' })
    return new Promise(() => {})
  },
  previewPngUrl: (id) => {
    window.__stageBlocked?.push({ kind: 'fetch', url: `engine:png ${id}`, verdict: 'blocked' })
    return Promise.reject(new EngineError('stage has no engine'))
  },
  panelSrc: () => null,
})

applyMoment(IDLE_COMMAND.moment)

// 二档语言的翻译分块到位再挂：舞台首帧就是外层的语言，不先闪一帧英文（失败也照常挂，回退 en-US）
void ensureLocaleLoaded(initial.locale).then(() =>
  createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <TooltipProvider>
      <IconProvider>
        <StageApp initial={initial} />
      </IconProvider>
    </TooltipProvider>
  </StrictMode>,
  ),
)
