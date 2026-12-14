/**
 * 助手输入框里的「@ 数据文件」与「这句话要不要走从数据出图」（ADR 0236 第 3b 期，入口并进输入框）。纯函数，不碰 store。
 *
 * - `@` 只在行首或空白之后才算提及的开头（`a@b.com` 不算）；提及到下一个空白为止。
 * - 判据只认**项目里真有的数据文件**：`@路径` 或正文里出现带扩展名的文件名 / 路径（按词边界，大小写不敏感）。
 *   不认去掉扩展名的名字：图的脚本常与数据同名（`growth.py` ↔ `growth.csv`），「把 growth 的线加粗」不能被拉去出新图。
 */

/** 光标所在的提及：`@` 的位置与它后面已经打的字；光标不在提及里 = null */
export function mentionAt(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret)
  const m = /(^|\s)@(\S*)$/.exec(before)
  if (!m) return null
  return { start: caret - m[2]!.length - 1, query: m[2]! }
}

/** 用选中的文件替换正在打的提及；之后补一个空格，光标落在空格后 */
export function insertMention(text: string, start: number, caret: number, path: string): { text: string; caret: number } {
  const tail = text.slice(caret).replace(/^\S*/, '')
  const head = `${text.slice(0, start)}@${path}`
  const sep = tail.startsWith(' ') ? '' : ' '
  return { text: head + sep + tail, caret: head.length + 1 }
}

/** 按已打的字筛文件：路径里包含（不分大小写），文件名开头的排前面；至多 `limit` 个 */
export function matchFiles(paths: readonly string[], query: string, limit = 8): string[] {
  const q = query.toLowerCase()
  const base = (p: string) => p.slice(p.lastIndexOf('/') + 1).toLowerCase()
  return paths
    .filter((p) => p.toLowerCase().includes(q))
    .sort((a, b) => Number(!base(a).startsWith(q)) - Number(!base(b).startsWith(q)) || a.localeCompare(b))
    .slice(0, limit)
}

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/**
 * 这句话点到了哪些项目里的数据文件，每个记「是不是用 `@` 点的」（`@路径` / `@文件名`；同一个文件既 `@` 了又写了，算 `@`）。
 * 用 `@` 是用户明确要从数据出图；只写出文件名的，在选着图时说不清（「改成读 b.csv」是改图），交给模型判（`engine/ai_data_route.py`）。
 */
export function namedDataFiles(text: string, paths: readonly string[]): { path: string; at: boolean }[] {
  const out: { path: string; at: boolean }[] = []
  for (const p of paths) {
    const name = p.slice(p.lastIndexOf('/') + 1)
    let hit: boolean | null = null
    for (const needle of new Set([p, name])) {
      if (!needle) continue
      // 词边界：前后不是字母、数字、下划线、点、斜杠、连字符（中文与标点都算边界）
      const re = new RegExp(`(^|[^\\w./-])(@?)${escape(needle)}(?![\\w/-]|\\.\\w)`, 'gi')
      for (const m of text.matchAll(re)) hit = hit || m[2] === '@'
    }
    if (hit !== null) out.push({ path: p, at: hit })
  }
  return out
}

/** 这句话有没有点名项目里的数据文件（`@路径`、路径、或带扩展名的文件名） */
export function mentionsDataFile(text: string, paths: readonly string[]): boolean {
  return namedDataFiles(text, paths).length > 0
}

/**
 * 拖进输入框的文件认成项目里的哪些数据文件：同名（不分大小写）且字节数相同。
 * 浏览器给的 `File` 没有路径，所以「是不是项目里那一份」只能这样认；清单本身是后端按内容认出来的数据文件，不按后缀。
 */
export function matchDroppedFiles<T extends { name: string; size: number }>(
  files: readonly T[],
  entries: readonly { path: string; size: number }[],
): { matched: string[]; unmatched: T[] } {
  const matched: string[] = []
  const unmatched: T[] = []
  for (const f of files) {
    const name = f.name.toLowerCase()
    const hits = entries.filter((e) => e.size === f.size && e.path.slice(e.path.lastIndexOf('/') + 1).toLowerCase() === name)
    if (hits.length === 0) unmatched.push(f)
    for (const h of hits) if (!matched.includes(h.path)) matched.push(h.path)
  }
  return { matched, unmatched }
}

/** 把一批 `@路径` 接在输入框文字后面（已经 `@` 过的不重复）；前面有字时空一格 */
export function appendMentions(text: string, paths: readonly string[]): string {
  const have = new Set(Array.from(text.matchAll(/(?:^|\s)@(\S+)/g), (m) => m[1]!))
  const add = paths.filter((p) => !have.has(p))
  if (add.length === 0) return text
  const head = text.length === 0 || /\s$/.test(text) ? text : `${text} `
  return `${head}${add.map((p) => `@${p}`).join(' ')} `
}
