/**
 * 语言标签的规范化、优先级与持久化。
 *
 * 这一层的错误全都是「用户看到的界面语言不是他要的那个」，而且不报错、
 * 不留日志——所以每一档回退都单独钉一条。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import vectors from '../../../tests/golden/ui_locale_vectors.json'
import {
  LOCALE_LABELS,
  LOCALE_LANG_ATTR,
  LOCALE_MENU_ORDER,
  LOCALE_STORAGE_KEY,
  PRIMARY_LOCALES,
  SECONDARY_LOCALES,
  SUPPORTED_LOCALES,
  isPrimaryLocale,
  normalizeLocale,
  readStoredLocale,
  writeStoredLocale,
} from './locale'

/** 换系统语言：locale.ts 每次都现读 navigator，不需要 resetModules */
const asSystem = (...tags: string[]) => {
  Object.defineProperty(navigator, 'languages', { value: tags, configurable: true })
  Object.defineProperty(navigator, 'language', { value: tags[0], configurable: true })
}

beforeEach(() => {
  localStorage.clear()
})

afterEach(() => {
  localStorage.clear()
})

describe('normalizeLocale', () => {
  it('中文的各种写法统统归到 zh-CN', () => {
    for (const tag of ['zh', 'zh-CN', 'zh-Hans', 'zh-Hans-CN', 'zh-SG', 'ZH_cn', ' zh-cn ']) {
      expect(normalizeLocale(tag)).toBe('zh-CN')
    }
  })

  it('繁体（Hant、台湾、香港、澳门）落到 zh-TW；显式写了 Hans 的仍是简体', () => {
    for (const tag of ['zh-Hant', 'zh-TW', 'zh-HK', 'zh-MO', 'zh-Hant-HK', 'zh_hant_tw']) {
      expect(normalizeLocale(tag)).toBe('zh-TW')
    }
    expect(normalizeLocale('zh-Hans-HK')).toBe('zh-CN')
    expect(normalizeLocale('zh-Hans-TW')).toBe('zh-CN')
  })

  it('二档九门：只看主子标签，地区变体落到各自那一门', () => {
    const cases: [string, string][] = [
      ['ja', 'ja-JP'],
      ['ja-JP', 'ja-JP'],
      ['ko-KR', 'ko-KR'],
      ['es-MX', 'es-ES'],
      ['es-419', 'es-ES'],
      ['fr-CA', 'fr-FR'],
      ['de-AT', 'de-DE'],
      ['pt-PT', 'pt-BR'],
      ['ru', 'ru-RU'],
      ['it-CH', 'it-IT'],
    ]
    for (const [tag, want] of cases) expect(normalizeLocale(tag), tag).toBe(want)
  })

  it('所有 en-* 归到 en-US', () => {
    for (const tag of ['en', 'en-US', 'en-GB', 'en-AU', 'EN_us']) {
      expect(normalizeLocale(tag)).toBe('en-US')
    }
  })

  it('认不出来回 null——「认不出来」和「明确选了中文」必须分得开', () => {
    for (const tag of ['nl', 'sv-SE', 'xx', '', '   ', null, undefined]) {
      expect(normalizeLocale(tag)).toBeNull()
    }
  })
})

describe('优先级：手动 > 系统 >（非中文系统）en-US > zh-CN', () => {
  /**
   * detectLocale 在模块求值时不缓存任何东西，但它读的 readStoredLocale /
   * systemLocale 都是现读，所以这里直接调即可。
   */
  const detect = async () => (await import('./locale')).detectLocale()

  it('没选过 + 系统是中文 → zh-CN', async () => {
    asSystem('zh-CN')
    expect(await detect()).toBe('zh-CN')
  })

  it('没选过 + 系统是英文 → en-US', async () => {
    asSystem('en-US')
    expect(await detect()).toBe('en-US')
  })

  it('没选过 + 系统是不支持的语言 → en-US（1.0 审计 P1-02：国际用户第一屏绝不是简体中文）', async () => {
    for (const tags of [['nl-NL'], ['sv-SE', 'pl-PL'], ['tr-TR']]) {
      asSystem(...(tags as [string, ...string[]]))
      expect(await detect()).toBe('en-US')
    }
  })

  it('没选过 + 系统是二档语言 → 就用它', async () => {
    asSystem('ja-JP', 'ko-KR')
    expect(await detect()).toBe('ja-JP')
    asSystem('pt-PT')
    expect(await detect()).toBe('pt-BR')
  })

  it('繁体中文系统 → zh-TW', async () => {
    asSystem('zh-TW')
    expect(await detect()).toBe('zh-TW')
    asSystem('zh-HK', 'en-US')
    expect(await detect()).toBe('zh-TW')
  })

  it('navigator.languages 里第一个不支持的被跳过，取第一个认得的', async () => {
    asSystem('nl-NL', 'en-GB', 'zh-CN')
    expect(await detect()).toBe('en-US')
  })

  it('手动选择压过系统语言', async () => {
    asSystem('en-US')
    writeStoredLocale('zh-CN')
    expect(await detect()).toBe('zh-CN')

    writeStoredLocale('en-US')
    asSystem('zh-CN')
    expect(await detect()).toBe('en-US')
  })
})

describe('持久化', () => {
  it('偏好存在独立的 tavotto.locale 里，不碰文档/项目数据', () => {
    writeStoredLocale('en-US')
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('en-US')
    expect(LOCALE_STORAGE_KEY).toBe('tavotto.locale')
    // 只多这一个键，别的什么都没写
    expect(Object.keys(localStorage)).toEqual([LOCALE_STORAGE_KEY])
  })

  it('手动选择后「刷新」仍保持：新一轮读取拿到的还是它', async () => {
    asSystem('zh-CN') // 系统是中文，故意与选择相反
    writeStoredLocale('en-US')

    // 刷新 = 整个模块图重新求值
    vi.resetModules()
    const fresh = await import('./locale')
    expect(fresh.readStoredLocale()).toBe('en-US')
    expect(fresh.detectLocale()).toBe('en-US')
  })

  it('存进去的脏值按规范化读出来，读不懂就当没选过', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-Hans')
    expect(readStoredLocale()).toBe('zh-CN')

    localStorage.setItem(LOCALE_STORAGE_KEY, 'klingon')
    expect(readStoredLocale()).toBeNull()
  })

  it('传 null 是「清掉手动选择」，回到跟随系统', async () => {
    writeStoredLocale('en-US')
    writeStoredLocale(null)
    expect(readStoredLocale()).toBeNull()
    asSystem('zh-CN')
    expect((await import('./locale')).detectLocale()).toBe('zh-CN')
  })

  it('存储不可用（隐私模式）时不抛，只是记不住', () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    expect(() => writeStoredLocale('en-US')).not.toThrow()
    spy.mockRestore()

    const get = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(readStoredLocale()).toBeNull()
    get.mockRestore()
  })
})

describe('语言清单', () => {
  it('一档两门、二档九门，合起来十一门且不重复', () => {
    expect(PRIMARY_LOCALES).toEqual(['zh-CN', 'en-US'])
    expect(SECONDARY_LOCALES).toHaveLength(9)
    expect(SUPPORTED_LOCALES).toEqual([...PRIMARY_LOCALES, ...SECONDARY_LOCALES])
    expect(new Set(SUPPORTED_LOCALES).size).toBe(11)
    for (const l of PRIMARY_LOCALES) expect(isPrimaryLocale(l)).toBe(true)
    for (const l of SECONDARY_LOCALES) expect(isPrimaryLocale(l)).toBe(false)
  })

  it('每门都有自称，且用目标语言自己写（切换菜单里不翻译）', () => {
    expect(LOCALE_LABELS).toEqual({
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
    })
  })

  it('选单顺序：简体、繁体、English 在前，其余按自称排；十一门一个不少', () => {
    expect(LOCALE_MENU_ORDER.slice(0, 3)).toEqual(['zh-CN', 'zh-TW', 'en-US'])
    expect([...LOCALE_MENU_ORDER].sort()).toEqual([...SUPPORTED_LOCALES].sort())
  })

  it('每门都有 <html lang> 写法，且 normalizeLocale 读回来是它自己', () => {
    for (const l of SUPPORTED_LOCALES) expect(normalizeLocale(LOCALE_LANG_ATTR[l]), l).toBe(l)
  })
})

/**
 * 严格同源：`tests/golden/ui_locale_vectors.json` 是这条规则的唯一向量表，壳（Rust、启动页 pick()）与
 * 后端 `engine/locales.py` 读同一份（`tests/test_desktop_i18n.py`）。这里让前端也逐条对一遍。
 */
describe('与 tests/golden/ui_locale_vectors.json 逐条一致', () => {
  it('语言清单同一份', () => {
    expect(vectors.locales).toEqual([...SUPPORTED_LOCALES])
  })
  it.each(vectors.vectors as [string, string | null][])('%s → %s', (tag, want) => {
    expect(normalizeLocale(tag)).toBe(want)
  })
})


/**
 * 桌面壳带过来的语言（落地 URL 的 `?lang=`）。
 *
 * 这条盯的是一个只在真桌面版上才发作的坏法：sidecar 的端口一变（ADR 0108 之前
 * 每次启动都变，之后只在记住的端口被占时变），而端口是 Web Storage origin 的
 * 一部分——localStorage 的语言偏好就读不到。于是 `detectLocale()` 退回系统语言，`main.tsx` 又
 * 把这个退回值报给壳，把用户真正选过的那门语言连同原生菜单一起覆盖掉：
 * 选了跟系统不同语言的用户，每次重启都被打回去。
 */
describe('桌面壳经 ?lang= 带过来的选择', () => {
  const detect = async () => (await import('./locale')).detectLocale()
  const setSearch = (search: string) => {
    Object.defineProperty(window, 'location', {
      value: { ...window.location, search },
      writable: true,
      configurable: true,
    })
  }

  afterEach(() => setSearch(''))

  it('没有手动选择时用壳带来的那门语言，而不是系统语言', async () => {
    setSearch('?lang=en-US')
    asSystem('zh-CN')
    expect(await detect()).toBe('en-US')
  })

  it('本次会话里刚做的选择优先于壳带来的那份', async () => {
    setSearch('?lang=en-US')
    writeStoredLocale('zh-CN')
    expect(await detect()).toBe('zh-CN')
  })

  it('壳没带（浏览器模式）时行为一个字节不变', async () => {
    setSearch('?open=Fig1')
    asSystem('en-GB')
    expect(await detect()).toBe('en-US')
  })

  it('壳带来的二档语言（选过日语、端口又变了）照样认得', async () => {
    setSearch('?lang=ja-JP')
    asSystem('zh-CN')
    expect(await detect()).toBe('ja-JP')
  })

  it('认不出来的 lang 直接忽略，不当成一次选择', async () => {
    setSearch('?lang=nl-NL')
    asSystem('zh-CN')
    expect(await detect()).toBe('zh-CN')
  })
})
