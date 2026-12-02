/**
 * 静态守卫：舞台的生产源码里**不许按中文界面文字找控件 / 判状态**（Codex P1：舞台跟外层同一门语言，英文界面下按中文原文
 * 找按钮会全部落空，演示悄悄停住）。找控件、判状态一律认产品组件上的 `data-*` 锚点（`anchors.ts`）或 store 状态。
 *
 * 判据的主语：`web/src/onboardingStage/` 下的生产源码（`.ts` / `.tsx`，不含测试；`stage.css` 去掉注释后整份）。
 * 用 TypeScript 语法树取字面量（注释天然不算），含中日韩字符的字面量在下面任一种情形就算「按中文匹配」：
 *   1. 正则字面量（`/…/`）——正则只用来匹配；
 *   2. 字面量看起来是 CSS 选择器（以 `[` `.` `#` 开头，或含 `[…=…]`）——中文只能是在按 aria-label / title / 文字选；
 *   3. 字面量所在的表达式（往上到所在语句为止）里有匹配语境：`querySelector*` / `closest` / `matches` / `find*` / `some` /
 *      `every` / `filter` / `includes` / `indexOf` / `test` / `exec` / `match*` / `search` / `startsWith` / `endsWith` /
 *      `replace*` / `localeCompare` 调用（以及名字以 find / match / query / search / contains 开头的自写函数）、`new RegExp` / `RegExp()`、`===` `!==` `==` `!=` 比较、`case` 分支，
 *      或它是 `text` / `label` / `match` / `pattern` / `selector` / `within` 这几个属性名的值；
 *   4. 字面量（或含它的数组）是某个变量 / `for…of` 循环变量的初值，而这个变量在本文件里出现在第 3 条的语境里。
 * 判法是保守的（宁可多报）：真有无法避免的，进下面的白名单并写明理由，白名单初始为空。
 * CSS 里任何中文都不许（舞台的 CSS 只认属性选择器，中文只可能是在按文字选或往界面里塞字）。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const HERE = dirname(fileURLToPath(import.meta.url))

/** 白名单：{ 文件（相对本目录）, 字面量原文, 理由 }。初始为空——加一条要说清为什么只能按文字认 */
const ALLOW: readonly { file: string; text: string; why: string }[] = []

const CJK = /[　-〿㐀-䶿一-鿿豈-﫿＀-￯]/

const MATCH_CALLS = new Set([
  'querySelector',
  'querySelectorAll',
  'closest',
  'matches',
  'find',
  'findIndex',
  'findLast',
  'findLastIndex',
  'some',
  'every',
  'filter',
  'includes',
  'indexOf',
  'lastIndexOf',
  'test',
  'exec',
  'match',
  'matchAll',
  'search',
  'startsWith',
  'endsWith',
  'replace',
  'replaceAll',
  'localeCompare',
  'getElementById',
  'getElementsByClassName',
  'getElementsByName',
  'RegExp',
])
/** 自己写的找控件函数（`findButton`、`matchLabel`、`queryCard`……）同样算匹配语境 */
const MATCH_CALL_PREFIX = /^(find|match|query|search|contains)/i
const MATCH_PROPS = new Set(['text', 'label', 'match', 'pattern', 'selector', 'within'])
const EQ = new Set([ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken])

const looksLikeSelector = (s: string) => /^\s*[[.#]/.test(s) || /\[[^\]]*=[^\]]*\]/.test(s)

function calleeName(e: ts.Expression): string | null {
  if (ts.isIdentifier(e)) return e.text
  if (ts.isPropertyAccessExpression(e)) return e.name.text
  return null
}

/** 节点往上（到所在语句为止）有没有匹配语境 */
function inMatchContext(node: ts.Node): string | null {
  let n: ts.Node = node
  while (n.parent && !ts.isSourceFile(n.parent)) {
    const p: ts.Node = n.parent
    if ((ts.isCallExpression(p) || ts.isNewExpression(p)) && p.expression !== n) {
      const name = calleeName(p.expression)
      if (name && (MATCH_CALLS.has(name) || MATCH_CALL_PREFIX.test(name))) return `${name}(…)`
    }
    if (ts.isBinaryExpression(p) && EQ.has(p.operatorToken.kind)) return p.operatorToken.getText()
    if (ts.isCaseClause(p)) return 'case'
    if (ts.isPropertyAssignment(p) && p.initializer === n && (ts.isIdentifier(p.name) || ts.isStringLiteral(p.name)) && MATCH_PROPS.has(p.name.text)) return `${p.name.text}:`
    // 到了语句（或函数体 / 箭头函数体）就停：再往上的匹配与这个字面量无关
    if (ts.isStatement(p) || ts.isBlock(p) || ts.isArrowFunction(p) || ts.isFunctionLike(p)) return null
    n = p
  }
  return null
}

interface Hit {
  file: string
  line: number
  text: string
  why: string
}

function scanSource(file: string, src: string): Hit[] {
  const sf = ts.createSourceFile(file, src, ts.ScriptTarget.Latest, true, file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const hits: Hit[] = []
  const lineOf = (n: ts.Node) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1
  // 含中文字面量的变量（第 4 条）：名字 → 那个字面量
  const tainted = new Map<string, ts.Node[]>()
  const taint = (name: string, lit: ts.Node) => tainted.set(name, [...(tainted.get(name) ?? []), lit])
  const literals: ts.Node[] = []
  const visit = (n: ts.Node) => {
    if (ts.isRegularExpressionLiteral(n) || ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n) || ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) {
      if (CJK.test(n.getText(sf))) literals.push(n)
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  for (const lit of literals) {
    const text = lit.getText(sf)
    let why: string | null = null
    if (ts.isRegularExpressionLiteral(lit)) why = '正则字面量'
    else if (looksLikeSelector(text.slice(1, -1))) why = '选择器里写中文'
    else why = inMatchContext(lit)
    if (why) {
      hits.push({ file, line: lineOf(lit), text, why })
      continue
    }
    // 第 4 条：字面量（可能在数组里）是变量 / for…of 循环变量的初值
    let n: ts.Node = lit
    while (n.parent && (ts.isArrayLiteralExpression(n.parent) || ts.isAsExpression(n.parent) || ts.isParenthesizedExpression(n.parent))) n = n.parent
    const p = n.parent
    if (p && ts.isVariableDeclaration(p) && p.initializer === n && ts.isIdentifier(p.name)) taint(p.name.text, lit)
    if (p && ts.isForOfStatement(p) && p.expression === n && ts.isVariableDeclarationList(p.initializer)) {
      for (const d of p.initializer.declarations) if (ts.isIdentifier(d.name)) taint(d.name.text, lit)
    }
  }
  if (tainted.size) {
    const visitUse = (n: ts.Node) => {
      if (ts.isIdentifier(n) && tainted.has(n.text) && !(ts.isVariableDeclaration(n.parent) && n.parent.name === n)) {
        const why = inMatchContext(n)
        if (why) {
          for (const lit of tainted.get(n.text)!) hits.push({ file, line: lineOf(lit), text: lit.getText(sf), why: `经变量 ${n.text} 用在 ${why}（第 ${lineOf(n)} 行）` })
        }
      }
      ts.forEachChild(n, visitUse)
    }
    visitUse(sf)
  }
  return hits
}

function scanCss(file: string, src: string): Hit[] {
  const code = src.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '))
  return code
    .split('\n')
    .map((l, i) => ({ l, i }))
    .filter(({ l }) => CJK.test(l))
    .map(({ l, i }) => ({ file, line: i + 1, text: l.trim(), why: 'CSS 里写中文' }))
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, out)
    else if (/\.(ts|tsx|css)$/.test(name) && !/\.test\.(ts|tsx)$/.test(name) && !name.endsWith('.d.ts')) out.push(p)
  }
  return out
}

describe('舞台生产源码里没有按中文界面文字找控件 / 判状态', () => {
  const files = walk(HERE)

  it('扫描没瞎：认出了舞台的几个生产文件', () => {
    const names = files.map((f) => relative(HERE, f))
    for (const f of ['StageApp.tsx', 'anchors.ts', 'example.ts', 'protocol.ts', 'stage.css']) expect(names).toContain(f)
  })

  it('没有命中（白名单之外）', () => {
    const hits = files.flatMap((f) => {
      const src = readFileSync(f, 'utf8')
      const rel = relative(HERE, f)
      return (f.endsWith('.css') ? scanCss(rel, src) : scanSource(rel, src)).filter((h) => !ALLOW.some((a) => a.file === h.file && h.text.includes(a.text)))
    })
    expect(hits.map((h) => `${h.file}:${h.line} ${h.text}（${h.why}）`), '按中文文字找控件 / 判状态：改认 data-* 锚点（见 anchors.ts）或 store 状态').toEqual([])
  })

  it('白名单每一条都还用得着、都有理由', () => {
    for (const a of ALLOW) {
      expect(a.why.trim().length, `${a.file}「${a.text}」没写理由`).toBeGreaterThan(0)
      const src = readFileSync(join(HERE, a.file), 'utf8')
      expect(src.includes(a.text), `${a.file} 里已没有「${a.text}」，从白名单删掉`).toBe(true)
    }
  })
})

describe('判法本身（以前舞台里那几种写法都要报，注释与非匹配的中文不报）', () => {
  it.each([
    ['正则', `const ok = /^改这/.test(t)`],
    ['正则对象', `const ok = new RegExp('改这').test(t)`],
    ['选择器', `const S = { a: '[data-x] button[aria-label="右下"]' }`],
    ['属性名 text', `const T = { 'prep-run': { within: '[data-prep-card]', text: '打开并运行' } }`],
    ['全等比较', `const b = list.find((x) => x.textContent?.trim() === '版面预览')`],
    ['自己写的查找函数', `const undo = findButton('[data-card]', '撤销')`],
    ['includes', `const ok = s.includes('已导出')`],
    ['for…of 循环变量', `for (const label of ['收起', '先不改']) { btns.find((b) => b.textContent === label) }`],
    ['常量再比较', `const L = '撤销'\nfunction f(t: string) { return t === L }`],
    ['switch 分支', `switch (t) { case '撤销': break }`],
  ])('%s：报', (_name, src) => {
    expect(scanSource('x.ts', src).length).toBeGreaterThan(0)
  })

  it.each([
    ['注释', `// 点「改这 1 项」\n/* 撤销 */ const a = 1`],
    ['打进输入框的内容', `const DEMO = '把坐标轴标题改为常规字重'\ntypeInto(DEMO)`],
    ['英文比较', `const ok = t === 'manuscript'`],
  ])('%s：不报', (_name, src) => {
    expect(scanSource('x.ts', src)).toEqual([])
  })

  it('CSS：注释里的中文不报，代码里的报', () => {
    expect(scanCss('a.css', '/* 压淡 */\n[data-x] { opacity: 0.5 }')).toEqual([])
    expect(scanCss('a.css', '[aria-label="右下"] { outline: 0 }').length).toBe(1)
  })
})
