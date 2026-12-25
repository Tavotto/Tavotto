/** 工作表里框选的一块：行 = 工作表行号（1 起），列 = 0 起的下标，两端都含 */
export interface SheetBox {
  r0: number
  c0: number
  r1: number
  c1: number
}

/** 0 起的列下标 → Excel 列号（0 → A、27 → AB） */
export function columnLetter(j: number): string {
  let out = ''
  for (let n = j + 1; n > 0; n = Math.floor((n - 1) / 26)) out = String.fromCharCode(65 + ((n - 1) % 26)) + out
  return out
}

export const regionOf = (b: SheetBox): string => `${columnLetter(b.c0)}${b.r0}:${columnLetter(b.c1)}${b.r1}`

export function boxOfRegion(region: string | null | undefined): SheetBox | null {
  const m = /^([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)$/.exec(region ?? '')
  if (!m) return null
  const col = (s: string) => [...s].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0) - 1
  return { r0: Number(m[2]), c0: col(m[1]!), r1: Number(m[4]), c1: col(m[3]!) }
}

/** 按住的那一格与此刻的那一格 → 左上到右下 */
export const boxBetween = (a: { r: number; c: number }, b: { r: number; c: number }): SheetBox => ({
  r0: Math.min(a.r, b.r),
  c0: Math.min(a.c, b.c),
  r1: Math.max(a.r, b.r),
  c1: Math.max(a.c, b.c),
})
