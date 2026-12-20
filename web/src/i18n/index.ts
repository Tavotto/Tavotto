/**
 * i18n 单一实例。
 *
 * 两条纪律：
 *   ① **翻译资源全部随包发布**，不走 http-backend、不连 CDN——
 *      桌面版离线可用是硬要求，动态拉取会让第一屏在断网时是空白 key。
 *      一档（zh-CN / en-US）静态 import 进主 bundle；二档九门由 `import.meta.glob`
 *      拆成**随包的本地分块**，选中时才求值（`ensureLocaleLoaded`）——仍是包里的文件，
 *      不是网络请求，只是不让约 6 MB 的 JSON 进每个入口的首屏。
 *   ② **在挂载 React 之前初始化**（appMain.tsx）：桌面会话建立失败那种
 *      「还没进 React 就要说话」的页面也得有翻译。二档语言在分块到位之前、
 *      或分块加载失败时，走回退链显示 en-US，不留空白 key。
 *
 * 非 React 模块（store / lib / 工具函数）直接 `import { t } from '@/i18n'`；
 * React 组件用 `useTranslation()`，这样切换语言时组件会自然重渲染。
 */
import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

import {
  DEFAULT_LOCALE,
  detectLocale,
  isPrimaryLocale,
  normalizeLocale,
  SECONDARY_LOCALES,
  writeStoredLocale,
  type Locale,
} from './locale'
import { isUiMessage, type UiMessage } from './message'

import zhCommon from './locales/zh-CN/common.json'
import zhWorkspace from './locales/zh-CN/workspace.json'
import zhProject from './locales/zh-CN/project.json'
import zhInspector from './locales/zh-CN/inspector.json'
import zhDialogs from './locales/zh-CN/dialogs.json'
import zhErrors from './locales/zh-CN/errors.json'
import zhAi from './locales/zh-CN/ai.json'
import zhShortcuts from './locales/zh-CN/shortcuts.json'

import enCommon from './locales/en-US/common.json'
import enWorkspace from './locales/en-US/workspace.json'
import enProject from './locales/en-US/project.json'
import enInspector from './locales/en-US/inspector.json'
import enDialogs from './locales/en-US/dialogs.json'
import enErrors from './locales/en-US/errors.json'
import enAi from './locales/en-US/ai.json'
import enShortcuts from './locales/en-US/shortcuts.json'
import { PRO_NAME, PRODUCT_NAME } from '@/lib/brand'

export const NAMESPACES = [
  'common',
  'workspace',
  'project',
  'inspector',
  'dialogs',
  'errors',
  'ai',
  'shortcuts',
] as const
export type Namespace = (typeof NAMESPACES)[number]

export const DEFAULT_NS: Namespace = 'common'

/** 只放一档：二档不进主 bundle，见 `ensureLocaleLoaded`。测试要二档时自己读盘或调 `ensureLocaleLoaded`。 */
export const resources = {
  'zh-CN': {
    common: zhCommon,
    workspace: zhWorkspace,
    project: zhProject,
    inspector: zhInspector,
    dialogs: zhDialogs,
    errors: zhErrors,
    ai: zhAi,
    shortcuts: zhShortcuts,
  },
  'en-US': {
    common: enCommon,
    workspace: enWorkspace,
    project: enProject,
    inspector: enInspector,
    dialogs: enDialogs,
    errors: enErrors,
    ai: enAi,
    shortcuts: enShortcuts,
  },
} as const

/**
 * 二档九门的翻译分块（每门 8 个命名空间各一个 JSON）。负向模式把一档排除在外：
 * 一档已静态 import，再被 glob 一次只会多出两份重复分块。
 */
const SECONDARY_BUNDLES = import.meta.glob<{ default: Record<string, unknown> }>([
  './locales/*/*.json',
  '!./locales/zh-CN/*.json',
  '!./locales/en-US/*.json',
])

const loading = new Map<Locale, Promise<void>>()

/** 只取 glob 自己列出的键：locale 来自本机存储 / 地址栏，规范化之后也只按自有键查；查不到 = 这门没有这个命名空间，走回退链 */
function bundleLoader(locale: Locale, ns: Namespace) {
  const key = `./locales/${locale}/${ns}.json`
  return Object.hasOwn(SECONDARY_BUNDLES, key) ? SECONDARY_BUNDLES[key] : undefined
}

/** 还没装进实例的命名空间。逐个判：只看 `common` 的话，别的分块加载失败也会被当成装完了，再也不重试 */
function missingNamespaces(locale: Locale): Namespace[] {
  if (isPrimaryLocale(locale) || !(SECONDARY_LOCALES as readonly string[]).includes(locale)) return []
  return NAMESPACES.filter((ns) => bundleLoader(locale, ns) && !i18n.hasResourceBundle(locale, ns))
}

/**
 * 把一门二档语言的 8 个命名空间装进实例（一档已在 resources 里，直接返回）。
 *
 * 幂等、并发安全（同一门只加载一次）；**加载失败不抛**——界面走回退链显示 en-US，
 * 下次切换只补没装上的那几块。装进之后 react-i18next 经 `bindI18nStore: 'added'` 自动重渲染，
 * 所以先挂载、后到位的入口（MCP 画布、playground）也会换成正确的语言。
 */
export function ensureLocaleLoaded(locale: Locale): Promise<void> {
  const missing = missingNamespaces(locale)
  if (missing.length === 0) return Promise.resolve()
  const pending = loading.get(locale)
  if (pending) return pending
  const job = Promise.allSettled(
    missing.map(async (ns) => {
      const mod = await bundleLoader(locale, ns)!()
      i18n.addResourceBundle(locale, ns, mod.default, true, true)
    }),
  ).then(() => {
    loading.delete(locale)
  })
  loading.set(locale, job)
  return job
}

/**
 * 回退链：zh-CN 与 en-US 的现有行为不变（en-US 缺 key 回 zh-CN——一档门禁保证不会发生）；
 * 二档缺 key（新文案还没补译）先回 en-US，再回 zh-CN。
 */
function fallbackChain(code: string): string[] {
  const loc = normalizeLocale(code)
  if (loc === 'zh-CN' || loc === 'en-US') return ['zh-CN']
  return ['en-US', 'zh-CN']
}

/** `<html lang>`：BCP 47 标签照写（`ja-JP`），CSS 的 `:lang(ja)` 按前缀匹配，字体栈由 index.css 按它切换 */
function applyDocumentLang(locale: Locale): void {
  if (typeof document !== 'undefined') document.documentElement.lang = locale
}

let started = false

/**
 * 幂等初始化。测试里可以反复调用（每个 test 文件都会 import 到某个用 t() 的模块）。
 */
export function initI18n(locale?: Locale): typeof i18n {
  if (started) {
    if (locale && i18n.language !== locale) void i18n.changeLanguage(locale)
    return i18n
  }
  started = true
  const lng = locale ?? detectLocale()
  void i18n.use(initReactI18next).init({
    resources,
    lng,
    fallbackLng: fallbackChain,
    // 二档资源晚于首次渲染到位时（addResourceBundle）也让 useTranslation 的组件重渲染
    react: { bindI18nStore: 'added' },
    ns: NAMESPACES as unknown as string[],
    defaultNS: DEFAULT_NS,
    // 中文没有 XSS 意义上的转义需求，且 React 本身已经转义；开着只会把
    // 用户的文件名里的引号显示成 &#39;
    // `{{product}}` 在每一条渲染路径上都有值（错误码文案经 backendErrorText / engineErrorMsg / toast 等许多路径渲染，
    // 逐处传参漏一处就是界面上一个原样的 {{product}}）；调用处显式传 `product` 仍然优先。品牌唯一出处 lib/brand.ts
    interpolation: { escapeValue: false, defaultVariables: { product: PRODUCT_NAME, pro: PRO_NAME } },
    returnNull: false,
    // 缺 key 时回退到 key 本身而不是空串：漏翻至少还看得见是哪一条。
    //
    // **调用方给了 defaultValue 就必须让它赢**（i18next 把它作为第二个参数
    // 传进来）。无脑 `(key) => key` 会把 defaultValue 整个吃掉，而这一层的
    // 回退恰恰全是「查不到就原样显示」的开放集合：matplotlib 的属性名、
    // 色图名 viridis、刻度格式串 %.1f……用户看到的会是 `enum.cmap.viridis`。
    parseMissingKeyHandler: (key, fallback) => fallback ?? key,
  })
  // 二档：先用回退链（en-US）说话，分块到位后自动换上。需要「到位再挂载」的入口另行 await。
  void ensureLocaleLoaded(lng)
  return i18n
}

/**
 * 切换界面语言。写偏好 + 换实例语言，**不碰任何文档或项目数据**。
 * react-i18next 订阅了 languageChanged，界面/toast/tooltip 立即跟着变，
 * 不需要刷新页面。
 */
export function setLocale(next: Locale): Promise<void> {
  writeStoredLocale(next)
  return switchTo(next)
}

/**
 * 切语言但**不写偏好**：给宿主驱动的场景用（MCP 画布跟随 Codex host 的
 * locale，issue #30）。那不是用户在 Tavotto 里做的选择，落到 iframe 的
 * localStorage 里只会在宿主换语言后顶住不放。
 */
export function applyLocale(next: Locale): Promise<void> {
  return switchTo(next)
}

let switchSeq = 0

/**
 * 切到 next。资源已在内存里（一档、或二档已装过）就**同步**换——调用方
 * 紧接着 `t()` 拿到的就是新语言，与改造前一致；二档首次切过去才等加载完。
 * 等的这段时间里又切了别的语言：只认最后一次，先前那次装完也不再换（资源留着，下次直接用）。
 */
function switchTo(next: Locale): Promise<void> {
  const seq = ++switchSeq
  const commit = () => {
    applyDocumentLang(next)
    return i18n.changeLanguage(next).then(() => undefined)
  }
  if (missingNamespaces(next).length === 0) return commit()
  return ensureLocaleLoaded(next).then(() => (seq === switchSeq ? commit() : undefined))
}

/** 当前语言（永远是受支持的十一门之一）。 */
export function currentLocale(): Locale {
  return normalizeLocale(i18n.language) ?? DEFAULT_LOCALE
}

/**
 * 非 React 代码的翻译入口。
 *
 * 直接把 i18next 实例的 t 转出去——它是**动态绑定**的，切换语言后同一个
 * 引用返回的就是新语言，所以 store / lib 里在调用点取值即可。
 */
export const t = i18n.t.bind(i18n)

/**
 * 描述符 → 当前语言的文本。撤销栈、toast、确认框都在**显示那一刻**才调它。
 *
 * 收 null/undefined 回空串：状态提示、撤销栈栈顶这些位置本来就有「现在没有」
 * 这个合法取值，调用点各自补一次三目只会到处漏。
 */
export function formatMessage(m: UiMessage | null | undefined): string {
  if (!m) return ''
  // 插值里可以再放描述符（`hist('alignWithRef', { mode: msg(...) })`）：
  // **它们同样要等到显示那一刻才翻**。存成翻好的字符串的话，中文界面下做的
  // 一次对齐，切到英文后历史面板会显示成「英文模板 + 中文参数」——外层
  // 重翻了、参数没有，而且再也换不回来。
  const values = m.values
    ? Object.fromEntries(
        Object.entries(m.values).map(([k, v]) => [k, isUiMessage(v) ? formatMessage(v) : v]),
      )
    : {}
  return i18n.t(m.key, { ns: m.ns ?? DEFAULT_NS, ...values })
}

export { i18n }
export * from './locale'
export * from './message'
export type { UiMessage } from './message'

// 模块被 import 到就把实例拉起来。main.tsx 里那次显式调用仍然保留（顺序在那儿
// 说话更清楚），这里是**兜底**：store / lib / 单测都可能先于 main.tsx 求值，
// 没有实例时 t() 会原样吐出 key，界面上就是一串 `project.actions.create`。
initI18n()

