/**
 * 展示用的 traceback：去掉所有属于 Tavotto 自己（`tavotto/engine/`）的帧，只留用户脚本 / 第三方库的帧与异常行
 * （QA 1207 P1-4：开头是 worker.py 的帧；12-21：中间、末尾的内部帧同样不露出内部源码路径）。
 *
 * **只用于展示。** 后端分类（缺依赖 / TeX）、诊断包与「复制」用的永远是完整原文；这里不改任何数据。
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
    // Tavotto 自己的帧（任何位置）一律不给用户看：路径是产品内部实现，与用户的脚本无关；完整原文仍在「复制」与诊断包里
    for (const f of frames) if (!ENGINE_FILE.test(f[0])) out.push(...f)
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

/**
 * 用户脚本里最内层的那一帧（给一行位置用）。「是不是用户的帧」按路径判：文件就是这份脚本，或与这份脚本在同一目录下
 * （脚本自己 import 的项目内模块）；脚本路径对不上（traceback 里一帧也没有它）就是 null——不按字符串猜、不拿内部帧冒充。
 */
export function userScriptFrame(traceback: string, script: string): { file: string; line: number } | null {
  const want = script.replace(/\\/g, '/')
  const frames: { file: string; line: number }[] = []
  for (const l of (traceback ?? '').split('\n')) {
    const m = /^\s+File "([^"]+)", line (\d+)/.exec(l)
    if (m) frames.push({ file: m[1].replace(/\\/g, '/'), line: Number(m[2]) })
  }
  const own = frames.find((f) => f.file === want || f.file.endsWith(`/${want}`))
  if (!own) return null
  const dir = own.file.slice(0, own.file.lastIndexOf('/') + 1)
  for (let i = frames.length - 1; i >= 0; i--) {
    const f = frames[i]
    if (ENGINE_FILE.test(`  File "${f.file}"`)) continue
    if (dir && f.file.startsWith(dir)) return f
  }
  return null
}
