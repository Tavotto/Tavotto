/**
 * 舞台入口（`/?stage=1`，由主入口 `main.tsx` 分流过来，ADR 0229 §2）：先同步装隔离层，再动态加载舞台本身。
 *
 * 顺序是契约：隔离层必须在任何 store 模块求值之前就位，所以这里只静态依赖隔离层、夹具里的 GET 回放表与协议常量
 * （都不 import 应用模块），舞台的应用部分一律 `import()`。
 *
 * 不是被引导那一扇画框嵌着打开的（有人在地址栏直接打开 `/?stage=1`、或被别的源嵌入）：不装、不渲染任何东西，
 * 换回应用本身——舞台只给外层引导用，不许露出一个能操作的工作台。
 */
import responses from './fixtures/responses.json'
import { installStageIsolation, type StageResponses } from './isolation'

function embeddedBySameOrigin(): boolean {
  if (window.parent === window) return false
  try {
    // 跨源的上级读不到 location，会抛
    return window.parent.location.origin === window.location.origin
  } catch {
    return false
  }
}

if (embeddedBySameOrigin()) {
  installStageIsolation(responses as unknown as StageResponses)
  void import('./boot')
} else {
  const u = new URL(window.location.href)
  u.searchParams.delete('stage')
  window.location.replace(u.pathname + (u.search === '?' ? '' : u.search) + u.hash)
}
