import { describe, expect, it } from 'vitest'
import { formatMessage } from '@/i18n'
import { backendCodeMsg, originRefusalHint } from './api'

const words = (reasons?: string[]) =>
  formatMessage(backendCodeMsg('origin_import_unsupported', { detail: 'English detail', reasons }, 'fallback'))

describe('Origin import refusal', () => {
  it('names every setting that reopens once reset', () => {
    expect(words(['origin_heatmap_transparency', 'origin_key_frame'])).toBe(
      '这份 Origin 工程暂时无法打开。在 Origin 中将热图的透明度、图例的边框恢复为默认后，可再次尝试。',
    )
  })

  it('says how to open a histogram with automatic bins', () => {
    expect(words(['origin_automatic_bins'])).toBe(
      '直方图使用了自动分箱，暂时无法打开。在 Origin 中指定箱宽并保存后，可再次尝试。',
    )
    expect(formatMessage(originRefusalHint({ reasons: ['origin_automatic_bins'] }))).toBe(words(['origin_automatic_bins']))
  })

  it.each([[undefined], [['origin_matrix_settings']], [['origin_automatic_bins', 'origin_key_frame']], [['origin_key_frame', 'origin_key_layout']]])(
    'keeps the general sentence for %j',
    (reasons) => {
      expect(words(reasons)).toBe('这份 Origin 工程中有暂不支持的设置，未能打开。原文件没有改动。')
    },
  )
})
