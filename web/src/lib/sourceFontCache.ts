/**
 * 原图字体在**本机**的状态与预览字体（ADR 0164）。
 *
 * - 状态：问本机服务 `/api/source-fonts/status`（判据与导出是同一个函数），按身份缓存；同一拍要的合成一次请求。
 * - 字节：状态为 `ok` 才向本机服务取（`/api/source-fonts/<sha256>/<face>`，**只来自本机、不走网络**），
 *   用 `FontFace` API 注册成一个由身份派生的 CSS 族名（`cssFamilyOf`）。取不到 / 浏览器拒收 → 状态保持 `ok`
 *   但没有预览字体，画面按 `fontFamily` 的批准族显示（导出不受影响，导出读的是本机文件）。
 * - 没有本机服务（浏览器 playground / 旧后端：404 或网络错误）→ `unsupported`，不重试轰炸。
 *
 * 图表预览点名的 matplotlib 自带字体也在这里登记（`registerFigureFonts`，浏览器按需取）。
 *
 * 加载字体字节的代码**只许在本文件**（`tests/test_font_provenance.py::test_font_bytes_are_loaded_only_from_the_local_source_font_endpoint`）。
 */
import { useSyncExternalStore } from 'react'
import { fetchSourceFontBytes, fetchSourceFontStatus } from './api'
import { cssFamilyOf, faceKey, type SourceFontState } from './sourceFont'
import type { SourceFace, SourceFont } from '@/types/document'

/**
 * matplotlib 自带字体：`[文件名, CSS 族名, 字重, 斜体]`。文件名与后端 `FIGURE_FONT_FILES` 同一份。
 */
export const FIGURE_FONTS: readonly (readonly [string, string, '400' | '700', boolean])[] = [
  ['DejaVuSans', 'DejaVu Sans', '400', false],
  ['DejaVuSans-Bold', 'DejaVu Sans', '700', false],
  ['DejaVuSans-Oblique', 'DejaVu Sans', '400', true],
  ['DejaVuSans-BoldOblique', 'DejaVu Sans', '700', true],
  ['DejaVuSansDisplay', 'DejaVu Sans Display', '400', false],
  ['DejaVuSansMono', 'DejaVu Sans Mono', '400', false],
  ['DejaVuSansMono-Bold', 'DejaVu Sans Mono', '700', false],
  ['DejaVuSansMono-Oblique', 'DejaVu Sans Mono', '400', true],
  ['DejaVuSansMono-BoldOblique', 'DejaVu Sans Mono', '700', true],
  ['DejaVuSerif', 'DejaVu Serif', '400', false],
  ['DejaVuSerif-Bold', 'DejaVu Serif', '700', false],
  ['DejaVuSerif-Italic', 'DejaVu Serif', '400', true],
  ['DejaVuSerif-BoldItalic', 'DejaVu Serif', '700', true],
  ['DejaVuSerifDisplay', 'DejaVu Serif Display', '400', false],
  ['STIXGeneral', 'STIXGeneral', '400', false],
  ['STIXGeneralBol', 'STIXGeneral', '700', false],
  ['STIXGeneralItalic', 'STIXGeneral', '400', true],
  ['STIXGeneralBolIta', 'STIXGeneral', '700', true],
  ['STIXNonUni', 'STIXNonUnicode', '400', false],
  ['STIXNonUniBol', 'STIXNonUnicode', '700', false],
  ['STIXNonUniIta', 'STIXNonUnicode', '400', true],
  ['STIXNonUniBolIta', 'STIXNonUnicode', '700', true],
  ['STIXSizOneSymReg', 'STIXSizeOneSym', '400', false],
  ['STIXSizOneSymBol', 'STIXSizeOneSym', '700', false],
  ['STIXSizTwoSymReg', 'STIXSizeTwoSym', '400', false],
  ['STIXSizTwoSymBol', 'STIXSizeTwoSym', '700', false],
  ['STIXSizThreeSymReg', 'STIXSizeThreeSym', '400', false],
  ['STIXSizThreeSymBol', 'STIXSizeThreeSym', '700', false],
  ['STIXSizFourSymReg', 'STIXSizeFourSym', '400', false],
  ['STIXSizFourSymBol', 'STIXSizeFourSym', '700', false],
  ['STIXSizFiveSymReg', 'STIXSizeFiveSym', '400', false],
  ['cmb10', 'cmb10', '400', false],
  ['cmex10', 'cmex10', '400', false],
  ['cmmi10', 'cmmi10', '400', false],
  ['cmr10', 'cmr10', '400', false],
  ['cmss10', 'cmss10', '400', false],
  ['cmsy10', 'cmsy10', '400', false],
  ['cmti10', 'cmti10', '400', false],
  ['cmtt10', 'cmtt10', '400', false],
]

/** 用户自己装的同名 DejaVu：本机服务取不到时还退得回它（等于不登记时的样子） */
function localName(file: string, family: string): string {
  const [, suffix = ''] = file.split('-')
  return `${family}${suffix.replace(/[A-Z]/g, ' $&')}`
}

/**
 * 图表点名的中文回退字体（`model.fallback_fontfamilies`）：随包批准脸，sha256 与
 * `rendercore/fonts_allowlist.json` 同源（看护 `tests/test_chart_fallback_fonts.py`）。
 * 只接中日韩字（另加正比号），取不到时退回本机同名字体。
 */
export const CHART_FALLBACK_FACES: readonly (readonly [string, '400' | '700', string])[] = [
  ['Noto Sans SC', '400', 'faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9'],
  ['Noto Sans SC', '700', 'c6cb5a93abaa9edc8ee7463b7ebb7f42d618d40e6ed2f7a5371c97b0b64767c0'],
  ['Noto Serif SC', '400', 'c9f8dd8c035e22ea31607e5efbb2dabdf94836a92f5868267dd2b1a85eb0cd3b'],
  ['Noto Serif SC', '700', 'c44a5be9342f435b01ac7c20e8b144692334a3454be49d8fb3d26a641f9908ee'],
]
// 另接正比号 U+221D：正文字体里没有，导出借这几张脸画，预览须是同一张
const CJK_RANGE = 'U+221D, U+2E80-9FFF, U+F900-FAFF, U+FE30-FE4F, U+FF00-FFEF, U+20000-2FFFF'

let figureFontsRegistered = false

/**
 * 图表文档的预览 SVG 保留 `<text>`，字体链里点名的 DejaVu / STIX / cm 是 matplotlib 自带的，多数电脑没装：
 * 浏览器会落到后面的中文字体，下标、希腊字母的字宽与画布、导出（按自带字体出轮廓）对不上。
 * 这里只按地址登记，不取字节：浏览器真要用某张脸画字时才向本机服务要。`swap` = 取到之前先用后备字体，文字不隐藏。
 */
export function registerFigureFonts(): void {
  if (figureFontsRegistered || typeof FontFace === 'undefined' || typeof document === 'undefined' || !document.fonts) return
  figureFontsRegistered = true
  for (const [file, family, weight, italic] of FIGURE_FONTS) {
    const local = family.startsWith('DejaVu') ? `, local("${localName(file, family)}")` : ''
    const source = `url("/api/source-fonts/matplotlib/${file}.ttf") format("truetype")${local}`
    document.fonts.add(new FontFace(family, source, { weight, style: italic ? 'italic' : 'normal', display: 'swap' }))
  }
  for (const [family, weight, sha256] of CHART_FALLBACK_FACES) {
    const source = `url("/api/source-fonts/${sha256}/0"), local("${family}")`
    document.fonts.add(new FontFace(family, source, { weight, display: 'swap', unicodeRange: CJK_RANGE }))
  }
}

/** 一次最多问几张（与后端 `SOURCE_FONTS_MAX_ITEMS` 同值） */
export const SOURCE_FONTS_MAX_ITEMS = 64

const states = new Map<string, SourceFontState>()
/** 已经向浏览器注册成功的预览族名 */
const loaded = new Set<string>()
const loading = new Set<string>()
const asked = new Set<string>()
/**
 * 这张脸自己的粗斜：注册 FontFace 时按它声明，浏览器就不会在它上面再合成一次粗体 / 斜体。
 * `unicodeRange` 限定这张脸只画哪些字（批准的中文粗体不许接管英文）。
 */
const styles = new Map<string, { bold: boolean; italic: boolean; unicodeRange?: string }>()
let queued: SourceFace[] = []
let scheduled = false
let version = 0
const listeners = new Set<() => void>()

function notify() {
  version++
  for (const l of listeners) l()
}

async function loadPreview(f: SourceFace) {
  const key = faceKey(f)
  if (loaded.has(key) || loading.has(key)) return
  loading.add(key)
  try {
    if (typeof FontFace === 'undefined' || typeof document === 'undefined' || !document.fonts) return
    const buf = await fetchSourceFontBytes(f.sha256, f.face)
    const st = styles.get(key)
    const face = new FontFace(cssFamilyOf(f), buf, {
      weight: st?.bold ? '700' : '400',
      style: st?.italic ? 'italic' : 'normal',
      ...(st?.unicodeRange ? { unicodeRange: st.unicodeRange } : {}),
    })
    await face.load()
    document.fonts.add(face)
    loaded.add(key)
  } catch {
    /* 预览取不到不是错误：画面退回批准族，导出照常用本机文件 */
  } finally {
    loading.delete(key)
    notify()
  }
}

async function flush() {
  scheduled = false
  const batch = queued
  queued = []
  for (let i = 0; i < batch.length; i += SOURCE_FONTS_MAX_ITEMS) {
    const chunk = batch.slice(i, i + SOURCE_FONTS_MAX_ITEMS)
    try {
      const got = (await fetchSourceFontStatus(chunk.map((f) => ({ sha256: f.sha256, face: f.face }))))
        ?.results
      if (!Array.isArray(got)) throw new Error('shape')
      for (const r of got) {
        const key = faceKey(r)
        const state = r.state as SourceFontState
        states.set(key, state)
        if (state === 'ok') {
          const f = chunk.find((c) => faceKey(c) === key)
          if (f) void loadPreview(f)
        }
      }
    } catch {
      // 没有这组端点（playground / 旧后端）或后端暂时问不到：记 unsupported，界面按「退到批准族」显示
      for (const f of chunk) states.set(faceKey(f), 'unsupported')
    }
    notify()
  }
}

/** 取一张脸的本机状态；还没问过就排进下一次请求，先回 `unknown`。 */
export function sourceFontState(
  f: SourceFace,
  style?: Pick<SourceFont, 'bold' | 'italic'> & { unicodeRange?: string },
): SourceFontState {
  const key = faceKey(f)
  const hit = states.get(key)
  if (hit) return hit
  if (!asked.has(key)) {
    asked.add(key)
    if (style) {
      styles.set(key, {
        bold: style.bold === true,
        italic: style.italic === true,
        ...(style.unicodeRange ? { unicodeRange: style.unicodeRange } : {}),
      })
    }
    queued.push(f)
    if (!scheduled) {
      scheduled = true
      queueMicrotask(() => void flush())
    }
  }
  return 'unknown'
}

/** 这张脸的预览 CSS 族名；没有加载成功就 undefined（画面用批准族）。 */
export const previewFamilyOf = (f: SourceFace): string | undefined =>
  loaded.has(faceKey(f)) ? cssFamilyOf(f) : undefined

export function subscribeSourceFonts(l: () => void): () => void {
  listeners.add(l)
  return () => listeners.delete(l)
}

/** React：状态 / 预览字体到达时重渲染。 */
export function useSourceFonts(): number {
  return useSyncExternalStore(subscribeSourceFonts, () => version)
}

/** 测试用：清空缓存。 */
export function resetSourceFontCache(): void {
  states.clear()
  loaded.clear()
  loading.clear()
  asked.clear()
  styles.clear()
  queued = []
  scheduled = false
  version++
}
