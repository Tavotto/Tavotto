/**
 * 语言标签的规范化与持久化。
 *
 * 界面语言分两档（docs/i18n.md「分档」）：
 *   - 一档 zh-CN / en-US：新文案必须两门齐全，`pnpm i18n:check` 硬门禁；
 *   - 二档 ja-JP / ko-KR / zh-TW / es-ES / fr-FR / de-DE / pt-BR / ru-RU / it-IT：完整翻译随版发布，
 *     新文案可以先缺，运行时回退 en-US（**不**回退简体中文）。
 * 优先级：用户手动选择 > 系统语言 >（系统语言不在这十一门里时）en-US >
 * （连系统语言都探测不到时）zh-CN。最后那档兜底几乎只在无头/测试环境出现——真实浏览器都会报
 * navigator.language。
 *
 * 「非中文系统一律回落英文」是 1.0 审计 P1-02 的硬要求：日语/法语/德语系统
 * 的用户第一屏不该是简体中文——对他们来说英文才是「离得最近的」界面；
 * 中文用户（zh-*）照旧全部归 zh-CN。
 *
 * 语言偏好存在独立的 `tavotto.locale` 里，**不进 .tavotto 文档、不进项目数据**：
 * 它是这台机器上这个人的偏好，跟着文档走会让同一份排版在别人机器上换语言。
 */
/** 一档：新增文案必须齐全，i18n:check 硬门禁 */
export const PRIMARY_LOCALES = ['zh-CN', 'en-US'] as const
/** 二档：完整翻译随版发布；新文案可以先缺，运行时回退 en-US */
export const SECONDARY_LOCALES = ['ja-JP', 'ko-KR', 'zh-TW', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'it-IT'] as const
export const SUPPORTED_LOCALES = [...PRIMARY_LOCALES, ...SECONDARY_LOCALES] as const
export type Locale = (typeof SUPPORTED_LOCALES)[number]
export type PrimaryLocale = (typeof PRIMARY_LOCALES)[number]

export function isPrimaryLocale(l: Locale): l is PrimaryLocale {
  return (PRIMARY_LOCALES as readonly string[]).includes(l)
}

export const DEFAULT_LOCALE: PrimaryLocale = 'zh-CN'

/** 独立于文档与项目数据的偏好键 */
export const LOCALE_STORAGE_KEY = 'tavotto.locale'

/**
 * BCP-47 标签 → 支持的语言。
 *
 * 按主子标签归档，认不出来回 null，由调用方决定退到哪儿——
 * 「认不出来」和「明确选了中文」是两件事，混在一起就没法表达「跟随系统」。
 *
 * 取舍：
 *   - 中文：显式 Hant 文字，或台湾 / 香港 / 澳门地区 → zh-TW（香港、澳门用词是台湾习惯，
 *     但字形是繁体，比简体近）；显式 Hans（含 zh-Hans-HK）与其余 zh-* → zh-CN。
 *   - 拉丁美洲西班牙语（es-MX、es-419……）→ es-ES：译文用 usted，没有西班牙独有的口语词。
 *   - 葡萄牙（pt-PT）→ pt-BR：同理。
 *   - 其余语言（荷兰语、瑞典语……）回 null，由 `systemLocale` 落到 en-US（审计 P1-02）。
 *
 * **严格同源**：桌面壳 `src-tauri/src/i18n.rs` 的 `normalize`、`src-tauri/shell/{splash,error}.html`
 * 的 `pick()`、后端 `engine/locales.py` 的 `normalize_ui_locale` 逐分支一致（`tests/test_desktop_i18n.py` 看护）。
 */
export function normalizeLocale(tag: string | null | undefined): Locale | null {
  if (!tag) return null
  const lower = String(tag).trim().toLowerCase().replace(/_/g, '-')
  if (!lower) return null
  const parts = lower.split('-')
  switch (parts[0]) {
    case 'zh':
      if (parts.includes('hans')) return 'zh-CN'
      if (parts.includes('hant') || parts.some((p) => p === 'tw' || p === 'hk' || p === 'mo')) return 'zh-TW'
      return 'zh-CN'
    case 'en':
      return 'en-US'
    case 'ja':
      return 'ja-JP'
    case 'ko':
      return 'ko-KR'
    case 'es':
      return 'es-ES'
    case 'fr':
      return 'fr-FR'
    case 'de':
      return 'de-DE'
    case 'pt':
      return 'pt-BR'
    case 'ru':
      return 'ru-RU'
    case 'it':
      return 'it-IT'
    default:
      return null
  }
}

/** 已保存的手动选择；没选过（或存储不可用）回 null。 */
export function readStoredLocale(): Locale | null {
  try {
    return normalizeLocale(window.localStorage.getItem(LOCALE_STORAGE_KEY))
  } catch {
    return null // 隐私模式：本次会话仍能切，只是记不住
  }
}

export function writeStoredLocale(locale: Locale | null): void {
  try {
    if (locale) window.localStorage.setItem(LOCALE_STORAGE_KEY, locale)
    else window.localStorage.removeItem(LOCALE_STORAGE_KEY)
  } catch {
    /* 存不下不影响本次会话 */
  }
}

/**
 * 桌面壳带过来的语言（落地 URL 的 `?lang=`）。
 *
 * 桌面模式下 sidecar 优先绑上次记住的端口（ADR 0108），但**端口被占时本次仍会换一个**，
 * 而端口是 Web Storage origin 的一部分——那一次存进 `localStorage` 的偏好读不到
 * （ADR 0108 之前每次启动都是这样）。于是 `detectLocale()` 退回系统语言，`main.tsx` 再把这个退回值报给
 * 壳，把用户真正选过的那门语言连同原生菜单一起**覆盖掉**：选了跟系统不同
 * 语言的桌面用户，每次重启都被打回去。
 *
 * 不随 origin 走的存储在壳那边（应用配置目录里的 `menu-locale`），所以由它在
 * 落地 URL 上把**用户亲手选过**的那门语言带过来。壳不带这个参数就说明用户
 * 从没选过，照旧走系统语言。浏览器模式下永远没有它，行为一个字节不变。
 */
export function urlLocale(): Locale | null {
  if (typeof window === 'undefined') return null
  try {
    return normalizeLocale(new URLSearchParams(window.location.search).get('lang'))
  } catch {
    return null
  }
}

/**
 * 系统语言（浏览器/桌面壳都走 navigator）。
 *
 * 系统语言**存在但十一门都对不上**（nl/sv/…）时返回 en-US：那是一个真实的
 * 「用户不是中文使用者」信号，回 null 会让 detectLocale 落到 zh-CN 兜底，
 * 国际用户第一屏直接是简体中文（1.0 审计 P1-02）。只有连 navigator 都
 * 没有（无头/测试环境）才返回 null。
 */
export function systemLocale(): Locale | null {
  if (typeof navigator === 'undefined') return null
  const tags = (navigator.languages?.length ? navigator.languages : [navigator.language])
    .filter(Boolean)
  for (const tag of tags) {
    const hit = normalizeLocale(tag)
    if (hit) return hit
  }
  return tags.length ? 'en-US' : null
}

/**
 * 用户手动选择 > 系统语言 >（非中文系统）en-US > zh-CN。
 *
 * 「手动选择」有两个来源：本 origin 的 localStorage（浏览器模式、以及桌面
 * 本次会话内），和桌面壳经 `?lang=` 带过来的那份（跨重启唯一活得下来的，
 * 见 `urlLocale`）。localStorage 在前：它是本次会话里刚发生的选择。
 */
export function detectLocale(): Locale {
  return readStoredLocale() ?? urlLocale() ?? systemLocale() ?? DEFAULT_LOCALE
}

/** 语言自己的名字（切换菜单里永远用目标语言自称，不翻译）。 */
export const LOCALE_LABELS: Record<Locale, string> = {
  'zh-CN': '简体中文',
  'zh-TW': '繁體中文',
  'en-US': 'English',
  'ja-JP': '日本語',
  'ko-KR': '한국어',
  'de-DE': 'Deutsch',
  'es-ES': 'Español',
  'fr-FR': 'Français',
  'it-IT': 'Italiano',
  'pt-BR': 'Português (Brasil)',
  'ru-RU': 'Русский',
}

/**
 * 语言菜单的顺序：简体、繁体、英文，其余按自称字母序。不依赖 `SUPPORTED_LOCALES` 的顺序
 *（那是分档顺序）。
 */
export const LOCALE_MENU_ORDER: readonly Locale[] = [
  'zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'de-DE', 'es-ES', 'fr-FR', 'it-IT', 'pt-BR', 'ru-RU',
]

/** 选项上的 `lang` 属性：读屏按对应语言发音，CJK 选项用对的字形。 */
export const LOCALE_LANG_ATTR: Record<Locale, string> = {
  'zh-CN': 'zh-Hans',
  'zh-TW': 'zh-Hant',
  'en-US': 'en',
  'ja-JP': 'ja',
  'ko-KR': 'ko',
  'de-DE': 'de',
  'es-ES': 'es',
  'fr-FR': 'fr',
  'it-IT': 'it',
  'pt-BR': 'pt-BR',
  'ru-RU': 'ru',
}
