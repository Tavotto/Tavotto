/**
 * 展示用的 traceback：去掉每段开头属于 Tavotto 自己（`tavotto/engine/`）的帧，让用户先看到自己脚本出错的那一行
 * （QA 1207 P1-4：开头是 worker.py 的帧，真正的出错位置在最底下）。
 *
 * **只用于展示。** 后端分类（缺依赖 / TeX）、诊断包与「复制」用的永远是完整原文；这里不改任何数据。
 * 一段里没有任何用户帧（Tavotto 自己出的错）时原样保留，不把唯一的线索删光。
 */
const ENGINE_FILE = /^\s+File "[^"]*[\\/]tavotto[\\/]engine[\\/][^"]*"/
const FRAME_START = /^\s+File "/
const HEADER = /^Traceback \(most recent call last\):\s*$/

export function displayTraceback(text: string): string {
  if (!text || !text.includes('Traceback (most recent call last):')) return text
  const lines = text.split('\n')
  const out: string[] = []
  let i = 0
  while (i < lines.length) {
    out.push(lines[i])
    if (!HEADER.test(lines[i])) {
      i++
      continue
    }
    i++
    // 收这一段的帧（`File` 行 + 紧跟的缩进行），直到第一条不缩进的行（异常本身）
    const frames: string[][] = []
    while (i < lines.length && (lines[i] === '' ? false : /^\s/.test(lines[i]))) {
      if (FRAME_START.test(lines[i]) || frames.length === 0) frames.push([])
      frames[frames.length - 1].push(lines[i])
      i++
    }
    let lead = 0
    while (lead < frames.length && ENGINE_FILE.test(frames[lead][0])) lead++
    const keep = lead < frames.length ? frames.slice(lead) : frames
    for (const f of keep) out.push(...f)
  }
  return out.join('\n')
}

/**
 * 一行状态用的摘要：traceback 最后一行（异常类型 + 文字，与界面语言无关）和**用户脚本文件**里最内层那一帧的行号。
 * 行号找不到（异常出在别的文件里 / 脚本路径对不上）是 null——不拿库里的行号冒充脚本的行。没有 traceback（敏感运行 / 老后端）是 null。
 */
export function scriptErrorSummary(traceback: string, script: string): { error: string; line: number | null } | null {
  const lines = (traceback ?? '').split('\n').filter((l) => l.trim())
  if (lines.length === 0) return null
  const error = lines[lines.length - 1].trim()
  const want = script.replace(/\\/g, '/')
  let line: number | null = null
  for (const l of lines) {
    const m = /^\s+File "([^"]+)", line (\d+)/.exec(l)
    if (!m) continue
    const file = m[1].replace(/\\/g, '/')
    if (file === want || file.endsWith(`/${want}`)) line = Number(m[2])
  }
  return { error, line }
}
