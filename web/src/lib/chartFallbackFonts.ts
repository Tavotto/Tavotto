import { apiUrl } from './session'

/**
 * 图表点名的中文回退字体（`model.fallback_fontfamilies`）：预览 SVG 按这两个族名点字，浏览器没装时
 * 向本机服务要随包批准脸，预览与画布、导出同一张脸。用到中文才下载；取不到时退回本机同名字体。
 * sha256 与 `rendercore/fonts_allowlist.json` 同源（看护 `tests/test_chart_fallback_fonts.py`）。
 */
export const CHART_FALLBACK_FACES: readonly (readonly [string, '400' | '700', string])[] = [
  ['Noto Sans SC', '400', 'faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9'],
  ['Noto Sans SC', '700', 'c6cb5a93abaa9edc8ee7463b7ebb7f42d618d40e6ed2f7a5371c97b0b64767c0'],
  ['Noto Serif SC', '400', 'c9f8dd8c035e22ea31607e5efbb2dabdf94836a92f5868267dd2b1a85eb0cd3b'],
  ['Noto Serif SC', '700', 'c44a5be9342f435b01ac7c20e8b144692334a3454be49d8fb3d26a641f9908ee'],
]

export function registerChartFallbackFonts(): void {
  if (typeof FontFace === 'undefined' || !document.fonts) return
  for (const [family, weight, sha256] of CHART_FALLBACK_FACES) {
    document.fonts.add(
      new FontFace(family, `url("${apiUrl(`/api/source-fonts/${sha256}/0`)}")`, {
        weight,
        display: 'swap',
        unicodeRange: 'U+2E80-9FFF, U+F900-FAFF, U+FE30-FE4F, U+FF00-FFEF, U+20000-2FFFF',
      }),
    )
  }
}
