/** prepView 能给出的每一个句子键，经 `prepSentenceMessage` 显示出来都是一句话，不露出翻译键。 */
import { describe, expect, it } from 'vitest'
import source from './preparationText.ts?raw'
import zh from '@/i18n/locales/zh-CN/workspace.json'
import { formatMessage, i18n } from '@/i18n'
import { prepSentenceMessage, type PrepView } from '@/lib/preparationText'

const lineKeys = [...new Set(Object.keys(zh.prep.line).map((k) => k.replace(/_(zero|one|two|few|many|other)$/, '')))]
/** 不在 `prep.line.*` 里的三种：句子存在 errors.json 里（两种）与位图提示卡（一种） */
const ELSEWHERE = ['errorText', 'tex', 'noFigureRaster']

/** 源码里写明的句子键：`view(状态, 键, …)` 的第二个实参与 `sentence: { key: … }` 里的字面量 */
const written = [
  ...source.matchAll(/\bview\((?:'\w+'|[^,()']+\?[^,]+),\s*([^,{]+),/g),
  ...source.matchAll(/sentence: \{ key: ([^,}]+)/g),
].flatMap((m) => [...m[1].matchAll(/(?<![=!]==? )'([a-zA-Z]+)'/g)].map((q) => q[1]))

const view = (key: string, over: Record<string, unknown> = {}): PrepView =>
  ({
    state: key === 'noFigureRaster' ? 'no_figure_raster' : 'failed',
    sentence: { key, values: { script: 'a.py', count: 2, name: 'fig', names: 'numpy', textKey: 'backend.image_format_mismatch', code: 'tex_failed', error: 'x', ...over } },
  }) as unknown as PrepView

const shown = (v: PrepView) => formatMessage(prepSentenceMessage(v, null))
const RAW_KEY = /\b(prep|line|rasterHint|folder|backend|engine)\.\w/

describe('prepSentenceMessage', () => {
  it('源码里写的句子键都在遍历清单里', () => {
    expect(written.length).toBeGreaterThan(60)
    expect(written.filter((k) => !lineKeys.includes(k) && !ELSEWHERE.includes(k))).toEqual([])
  })

  it.each(['zh-CN', 'en-US'])('每个句子键都显示成话（%s）', async (lng) => {
    const before = i18n.language
    await i18n.changeLanguage(lng)
    try {
      for (const key of [...lineKeys, ...ELSEWHERE]) {
        const text = shown(view(key))
        expect(text, key).not.toBe('')
        expect(text, key).not.toBe(key)
        expect(text, key).not.toMatch(RAW_KEY)
      }
      for (const textKey of ['backend.image_format_mismatch_file', 'backend.output_folder_read_only', 'backend.script_exited', 'backend.import_folder_unreadable', 'backend.module_blocked_by_os_policy', 'engine.dependencyBlocked_dependency_conflict']) {
        expect(shown(view('errorText', { textKey })), textKey).not.toMatch(RAW_KEY)
      }
      for (const code of ['tex_failed', 'tex_compile_failed']) expect(shown(view('tex', { code })), code).not.toMatch(RAW_KEY)
      const protectedLine = shown(view('copyProtected', { folderKind: 'desktop' }))
      expect(protectedLine).toContain(i18n.t('prep.folder.desktop', { ns: 'workspace' }))
    } finally {
      await i18n.changeLanguage(before)
    }
  })
})
