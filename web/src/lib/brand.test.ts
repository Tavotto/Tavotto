/**
 * 按界面语言选官网 / 隐私说明的哪一版：只有简体中文与英文两版，简体中文去中文版，其余语言（含繁体与二档各语）去英文版。
 */
import { describe, expect, it } from 'vitest'
import { SUPPORTED_LOCALES } from '@/i18n/locale'
import { PRIVACY_DOC_URL, REPO_URL, WEBSITE_URL, premiumPageUrl, privacyDocUrl, supportPageUrl } from './brand'

describe('按界面语言的外链', () => {
  it('简体中文去中文页', () => {
    expect(privacyDocUrl('zh-CN')).toBe(`${REPO_URL}/blob/main/docs/privacy.zh-CN.md`)
    expect(supportPageUrl('zh-CN')).toBe(`${WEBSITE_URL}/zh/support/`)
    expect(premiumPageUrl('zh-CN')).toBe(`${WEBSITE_URL}/zh/premium/`)
  })

  it('其余十门语言一律英文页', () => {
    for (const l of SUPPORTED_LOCALES.filter((x) => x !== 'zh-CN')) {
      expect(privacyDocUrl(l)).toBe(PRIVACY_DOC_URL)
      expect(supportPageUrl(l)).toBe(`${WEBSITE_URL}/support/`)
      expect(premiumPageUrl(l)).toBe(`${WEBSITE_URL}/premium/`)
    }
  })
})
