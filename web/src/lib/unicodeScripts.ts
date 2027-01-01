/**
 * 文字里直接写成字符的上下标（`x²`、`H₂O`）。上标 / 下标按钮把它们当「已经是上下标」处理；
 * 图内文字一行里出现公式段时，它们要一起改写成公式——mathtext 画不出其中多数字符。
 * 序数记号 `ª º` 是正文，不算。
 */
export type ScriptKind = 'sup' | 'sub'

const TABLE: Record<ScriptKind, [string, string]> = {
  sup: ['⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ', '0123456789+-=()ni'],
  sub: ['₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ', '0123456789+-=()aeoxhklmnpst'],
}

/** 上下标字符 → 它是哪一种、对应的普通字符；别的字符回 null。 */
export function unicodeScript(char: string): { script: ScriptKind; base: string } | null {
  for (const script of ['sup', 'sub'] as const) {
    const [marked, plain] = TABLE[script]
    const at = char ? marked.indexOf(char) : -1
    if (at >= 0) return { script, base: plain[at] }
  }
  return null
}
