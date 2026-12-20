// 开机看门狗的文案（index.html 里那段内联脚本用）。
//
// 看门狗要在**任何外部模块都没加载成功**时也能说话（Windows 上某个 JS 分块被网络层拒掉、整窗白屏的那种），
// 所以它的文案不能等 i18n 模块：构建时由这个插件从 locale JSON 里取出那两句，原样嵌进 index.html。
// 文案的唯一出处仍是 `src/i18n/locales/<locale>/workspace.json` 的 `boot.loadFailed` 与
// `common.json` 的 `actions.reload`——这里只是搬运，不另写一份。
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// vite 加载配置时 import.meta.url 是 file: 地址；vitest（jsdom）把它改写成站点内路径，那时 cwd 就是 web/
const WEB_DIR = import.meta.url.startsWith('file:')
  ? path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
  : process.cwd()

export const BOOT_COPY_PLACEHOLDER = '/*__TAVOTTO_BOOT_COPY__*/ null'
// 十一门界面语言都带上（每门两句，体积可以忽略）：看门狗出场时应用还没起来，说用户自己的语言最要紧
export const BOOT_LOCALES = ['zh-CN', 'en-US', 'ja-JP', 'ko-KR', 'zh-TW', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'it-IT']

function readLocale(locale, ns) {
  return JSON.parse(readFileSync(path.join(WEB_DIR, 'src', 'i18n', 'locales', locale, `${ns}.json`), 'utf8'))
}

/** `{ 'zh-CN': { text, reload }, 'en-US': { … } }` */
export function bootCopy() {
  const out = {}
  for (const locale of BOOT_LOCALES) {
    const text = readLocale(locale, 'workspace').boot?.loadFailed
    const reload = readLocale(locale, 'common').actions?.reload
    if (typeof text !== 'string' || !text || typeof reload !== 'string' || !reload) {
      throw new Error(`boot-copy: ${locale} 缺 workspace.boot.loadFailed 或 common.actions.reload`)
    }
    out[locale] = { text, reload }
  }
  return out
}

/** 嵌进 <script> 的 JSON：`<` 转义，文案里怎么写都关不掉这段脚本 */
export function bootCopyLiteral() {
  return JSON.stringify(bootCopy()).replace(/</g, '\\u003c')
}

export function injectBootCopy(html) {
  const n = html.split(BOOT_COPY_PLACEHOLDER).length - 1
  if (n !== 1) throw new Error(`boot-copy: index.html 里应有且只有一处 ${BOOT_COPY_PLACEHOLDER}，实际 ${n}`)
  return html.replace(BOOT_COPY_PLACEHOLDER, bootCopyLiteral())
}

export function bootCopyPlugin() {
  return {
    name: 'tavotto-boot-copy',
    transformIndexHtml: {
      order: 'pre',
      handler(html, ctx) {
        // 只有应用入口 index.html 带看门狗；其他页面（mcp.html 等）不经过这里
        if (ctx?.filename && !/[\\/]index\.html$/.test(ctx.filename)) return html
        return injectBootCopy(html)
      },
    },
  }
}
