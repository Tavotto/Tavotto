/**
 * 「置灰要说原因」门禁的 AST 扫描器（判据与规则见 `../disabledReasons.test.ts` 头注释）。
 * 主语：**每一个带 `disabled` / `aria-disabled` 属性、且可能为真的 JSX 元素**；问的是
 * 「它身边有没有一句会随置灰变化的原因」（title / aria-describedby / 气泡 / `disabledReason`）。
 * 单独成模块只为能不经 vitest 直接用 node 跑看清单。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'

const SRC = join(process.cwd(), 'src')
const SKIP_DIRS = new Set(['node_modules', 'playground', 'e2e', 'test'])
/** 原生里置灰不需要单独解释的标签：`<option disabled>` 是下拉里的占位项 / 不可选项，不是点了没反应的控件。 */
const SKIP_TAGS = new Set(['option', 'optgroup', 'fieldset'])
/** 忙碌类置灰：控件正在做事、自带转圈或文案变化，不属于「点了没反应」。 */
const BUSY_RE = /busy|loading|pending|saving|running|submitting|sending|working|exporting|installing|uploading|checking|connecting|waiting|inflight|syncing|generating|rendering|switching|answering|relaunching|cancell?ing|updating|refreshing|navigating|revising|stopRequested|choosing|drawing/i
/**
 * 一句话原因的载体。置灰的原生控件收不到指针事件，所以**悬停气泡（Tip / `tip` 给 IconButton）不算**：
 * 只认原生 `title`（置灰时照样会浮出）、`aria-describedby` / `aria-description`、`Button` 的 `disabledReason`，
 * 以及菜单项自己的 `reason`（第二行常驻）/ `tip`（落成原生 `title`，见 ui/Menu.tsx）。
 */
const REASON_ATTRS_ANY = new Set(['title', 'aria-describedby', 'aria-description', 'disabledReason'])
const REASON_ATTRS_MENU = new Set(['reason', 'tip'])
/** 变量 / 函数名里带这些词，多半就是在算原因。 */
const REASON_NAME_RE = /reason|why|because|unavailable|disabledTip|disabledTitle|explain|tip$/i

export interface DisabledSite {
  file: string
  /** 稳定身份：外层组件名 + 标签 + 置灰表达式（空白折叠）。不用行号。 */
  key: string
  line: number
  hasReason: boolean
  exempt: 'busy-structural' | 'busy-name' | 'form-lock' | 'busy-or-empty' | 'forwarded' | 'empty' | 'boundary' | null
}

function walk(dir: string, out: string[]): void {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) {
      if (!SKIP_DIRS.has(name)) walk(p, out)
    } else if (/\.tsx$/.test(name) && !/\.test\./.test(name)) out.push(p)
  }
}

export function parseSource(file: string, text: string): ts.SourceFile {
  return ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
}

const strLit = (n: ts.Node | undefined): boolean => !!n && (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n))

const squash = (n: ts.Node, sf: ts.SourceFile): string => n.getText(sf).replace(/\s+/g, ' ').trim()

function tagName(el: ts.JsxOpeningLikeElement): string {
  return el.tagName.getText()
}

function attrOf(el: ts.JsxOpeningLikeElement, name: string): ts.JsxAttribute | undefined {
  for (const a of el.attributes.properties) {
    if (ts.isJsxAttribute(a) && a.name.getText() === name) return a
  }
  return undefined
}

/** 属性值的表达式；`disabled`（无值）返回 true；字符串字面量返回该节点。 */
function attrExpr(a: ts.JsxAttribute): ts.Expression | true | null {
  if (!a.initializer) return true
  if (ts.isStringLiteral(a.initializer)) return a.initializer
  if (ts.isJsxExpression(a.initializer)) return a.initializer.expression ?? null
  return null
}

const isFalseLiteral = (e: ts.Expression): boolean => e.kind === ts.SyntaxKind.FalseKeyword || (ts.isStringLiteral(e) && e.text === 'false')

function identsIn(n: ts.Node, out: Set<string> = new Set()): Set<string> {
  if (ts.isIdentifier(n)) out.add(n.text)
  ts.forEachChild(n, (c) => identsIn(c, out))
  return out
}

/**
 * 一个表达式「在解释这次置灰」：与置灰表达式共用变量（`title={blocked ? '…' : undefined}`），或变量 / 函数名本身在算原因
 * （`reasonFor(x)`、`disabledTip`）。纯字面量、固定键的翻译调用、只在两个名字之间切换的条件都不算——那是控件的名字，不是原因。
 */
export function carriesReason(e: ts.Expression, disabledIdents: Set<string>): boolean {
  if (strLit(e) || ts.isNumericLiteral(e)) return false
  if (e.kind === ts.SyntaxKind.TrueKeyword || e.kind === ts.SyntaxKind.FalseKeyword) return false
  for (const id of identsIn(e)) {
    if (disabledIdents.has(id) || REASON_NAME_RE.test(id)) return true
  }
  return false
}

/**
 * 结构性忙碌的「标记」：控件自己的 `loading` / `aria-busy` 属性、或子树里「`{cond && <Spinner/>}`」的条件表达式——
 * 也就是控件正用转圈 / 忙碌态画出来的那个状态。返回这些表达式的标识符集合（每个标记一组）。
 */
function busyMarkerIdents(el: ts.JsxOpeningLikeElement, container: ts.Node): Set<string>[] {
  const out: Set<string>[] = []
  for (const name of ['loading', 'aria-busy']) {
    const a = attrOf(el, name)
    const v = a && attrExpr(a)
    if (v && v !== true) out.push(identsIn(v))
  }
  const visit = (n: ts.Node): void => {
    if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && /Spinner/.test(n.right.getText())) out.push(identsIn(n.left))
    if (ts.isConditionalExpression(n) && /Spinner/.test(n.whenTrue.getText())) out.push(identsIn(n.condition))
    ts.forEachChild(n, visit)
  }
  visit(container)
  return out
}

/** 把置灰表达式按顶层 `||` 拆成操作数（括号剥掉）。 */
export function splitOr(v: ts.Expression): ts.Expression[] {
  if (ts.isParenthesizedExpression(v)) return splitOr(v.expression)
  if (ts.isBinaryExpression(v) && v.operatorToken.kind === ts.SyntaxKind.BarBarToken) return [...splitOr(v.left), ...splitOr(v.right)]
  return [v]
}

/**
 * 结构性忙碌：置灰表达式拆成 `||` 的各个条件后，**每一个**条件都得有交代——与某个忙碌标记（`loading` / Spinner 条件）共用变量，
 * 或自己就是忙碌名 / 空值 / 边界 / 转发（`disabled` 形参）这类用户当场看得见原因的形状。忙碌标记只解释与它同名的那个条件：
 * `loading={busy} disabled={busy || !ready}` 里 `!ready` 灰着时没有转圈，用户看不到原因，所以整体不放行、照常进台账判定。
 */
function isBusyStructural(el: ts.JsxOpeningLikeElement, container: ts.Node, v: ts.Expression | true): boolean {
  if (v === true) return !!attrOf(el, 'loading')
  const markers = busyMarkerIdents(el, container)
  if (markers.length === 0) return false
  return splitOr(v).every((op) => {
    const ids = identsIn(op)
    if ([...ids].some((i) => markers.some((m) => m.has(i)))) return true
    return isBusyByName(op) || isEmptyValue(op) || isBoundary(op) || isForwarded(op, el)
  })
}

/**
 * `<Tip label={…}><span tabIndex={0}><Button disabled/></span></Tip>`：Tip 与置灰控件之间**恰好隔着一层宿主元素**
 * （span / div）——这层包裹的唯一用处就是让置灰的按钮也能悬停出气泡（置灰的原生控件吞指针事件），气泡讲的就是原因。
 * 直接包在控件外的 Tip（`IconButton` 的 `tip`）说的是控件名，置灰时也浮不出来，不算。
 * 控件用 `aria-disabled`（仍收指针事件）时，直接包着的 Tip 只要 label 在解释这次置灰就算。
 */
function tipAncestorCarries(el: ts.JsxOpeningLikeElement, attrName: string, disabledIdents: Set<string>): boolean {
  const self = ts.isJsxOpeningElement(el) ? el.parent : el
  const parentEl = (n: ts.Node): ts.JsxElement | null => {
    for (let p: ts.Node | undefined = n.parent; p; p = p.parent) {
      if (ts.isJsxElement(p)) return p
      if (ts.isJsxFragment(p)) return null
    }
    return null
  }
  const first = parentEl(self)
  if (!first) return false
  const isTip = (e: ts.JsxElement) => /^(Tip|Tooltip\w*)$/.test(tagName(e.openingElement))
  if (isTip(first)) {
    if (attrName !== 'aria-disabled') return false
    return tipLabelCarries(first.openingElement, disabledIdents)
  }
  const host = tagName(first.openingElement)
  if (!/^(span|div)$/.test(host)) return false
  const second = parentEl(first)
  return !!second && isTip(second)
}

function tipLabelCarries(open: ts.JsxOpeningElement, disabledIdents: Set<string>): boolean {
  for (const name of ['label', 'content', 'title']) {
    const a = attrOf(open, name)
    const v = a && attrExpr(a)
    if (v && v !== true && carriesReason(v, disabledIdents)) return true
  }
  return false
}

/**
 * 转发：`disabled={disabled}`，且 `disabled` 是外层组件自己的形参——这一格只是把父级的决定接下去，
 * 原因归给传这个 prop 的那个调用点（它本身会被扫到）。
 */
function isForwarded(v: ts.Expression, el: ts.Node): boolean {
  if (!(ts.isIdentifier(v) && v.text === 'disabled') && !(ts.isPropertyAccessExpression(v) && v.name.text === 'disabled' && ts.isIdentifier(v.expression) && v.expression.text === 'props')) return false
  for (let p: ts.Node | undefined = el.parent; p; p = p.parent) {
    if (ts.isFunctionDeclaration(p) || ts.isArrowFunction(p) || ts.isFunctionExpression(p)) {
      return p.parameters.some((q) => ts.isObjectBindingPattern(q.name) ? q.name.elements.some((e) => e.name.getText() === 'disabled') : ts.isIdentifier(q.name) && q.name.text === 'props')
    }
  }
  return false
}

/**
 * 空值型：置灰只因为「用户自己的那一格还没填 / 那份清单还是空的」——`!x.trim()`、`x.trim() === ''`、`!x.length`、
 * `x.length === 0`、`x.size === 0`。缺的东西就在同一行 / 同一张表单里，用户看得见。
 * `count < 2`、`!ready`、`done === 0`、`i === 0` 这类「别处的状态」不算。
 */
export function isEmptyValue(v: ts.Expression): boolean {
  if (ts.isParenthesizedExpression(v)) return isEmptyValue(v.expression)
  const lenOf = (n: ts.Expression) => ts.isPropertyAccessExpression(n) && (n.name.text === 'length' || n.name.text === 'size')
  const trimCall = (n: ts.Expression) => ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && n.expression.name.text === 'trim'
  if (ts.isPrefixUnaryExpression(v) && v.operator === ts.SyntaxKind.ExclamationToken) return trimCall(v.operand) || lenOf(v.operand)
  if (ts.isBinaryExpression(v) && v.operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken) {
    const r = v.right
    if (lenOf(v.left) && ts.isNumericLiteral(r) && r.text === '0') return true
    if (trimCall(v.left) && strLit(r) && (r as ts.StringLiteral).text === '') return true
  }
  return false
}

/**
 * 边界型：序号 / 偏移到了头或尾（`i === 0`、`i === xs.length - 1`、`offset + PAGE >= total`）。「上移」「上一页」
 * 在第一项、第一页时点不动，位置本身就是原因。只认纯比较：左右两边的变量都是序号 / 偏移 / 计数一类的名字，
 * 带 `||` / `&&` 的混合条件不算。
 */
export function isBoundary(v: ts.Expression): boolean {
  if (ts.isParenthesizedExpression(v)) return isBoundary(v.expression)
  if (!ts.isBinaryExpression(v)) return false
  const cmp = [ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.LessThanEqualsToken, ts.SyntaxKind.GreaterThanEqualsToken, ts.SyntaxKind.LessThanToken, ts.SyntaxKind.GreaterThanToken]
  if (!cmp.includes(v.operatorToken.kind)) return false
  const nullish = (n: ts.Expression) => n.kind === ts.SyntaxKind.NullKeyword || (ts.isIdentifier(n) && n.text === 'undefined')
  if (nullish(v.left) || nullish(v.right)) return false
  return [...identsIn(v.left), ...identsIn(v.right)].some((x) => /^(i|idx|index|offset|page)$/.test(x))
}

/**
 * 表单锁定：`disabled={!editable}`，且同文件里 `const editable = …` 的初始化表达式本身就是忙碌词（`!busy && phase !== 'done'`）——
 * 整张表单在「正在发送 / 已发送」时一起变灰，刚点过发送的用户知道为什么。`editable` 另有含义的文件不套这条。
 */
export function isFormLock(v: ts.Expression, sf: ts.SourceFile): boolean {
  if (!(ts.isPrefixUnaryExpression(v) && v.operator === ts.SyntaxKind.ExclamationToken && ts.isIdentifier(v.operand) && v.operand.text === 'editable')) return false
  let ok = false
  const visit = (n: ts.Node): void => {
    if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name) && n.name.text === 'editable' && n.initializer) {
      const leaves = [...identsIn(n.initializer)].filter((x) => x !== 'editable')
      if (leaves.some((x) => BUSY_RE.test(x))) ok = true
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return ok
}

/**
 * 忙碌或空值：`a || b || …` 里每一个操作数单独看，都是忙碌名（`busy`、`switching`）或空值型（`!x.trim()`、`x.length === 0`）。
 * 忙碌时控件自己在转圈 / 换文案，空值时缺的那一格就在旁边；两者拼在一起仍然都是「用户看得见的原因」。
 */
export function isBusyOrEmpty(v: ts.Expression): boolean {
  if (ts.isParenthesizedExpression(v)) return isBusyOrEmpty(v.expression)
  if (ts.isBinaryExpression(v) && v.operatorToken.kind === ts.SyntaxKind.BarBarToken) return isBusyOrEmpty(v.left) && isBusyOrEmpty(v.right)
  return isBusyByName(v) || isEmptyValue(v)
}

/** 忙碌类的名字：取表达式里每个「叶子」（属性访问取最右名、调用取函数名、与字面量比较取字面量），全是忙碌词才算。 */
export function isBusyByName(v: ts.Expression): boolean {
  const leaves: string[] = []
  const walkE = (n: ts.Node): void => {
    if (ts.isPropertyAccessExpression(n)) { leaves.push(n.name.text); return }
    if (ts.isIdentifier(n)) { if (n.text !== 'undefined') leaves.push(n.text); return }
    if (ts.isCallExpression(n)) { const c = n.expression; leaves.push(ts.isPropertyAccessExpression(c) ? c.name.text : ts.isIdentifier(c) ? c.text : '?'); return }
    if (ts.isBinaryExpression(n) && [ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken].includes(n.operatorToken.kind) && strLit(n.right)) {
      leaves.push((n.right as ts.StringLiteral).text)
      return
    }
    if (strLit(n) || ts.isNumericLiteral(n)) return
    ts.forEachChild(n, walkE)
  }
  walkE(v)
  return leaves.length > 0 && leaves.every((x) => BUSY_RE.test(x))
}

function enclosingName(n: ts.Node): string {
  for (let p = n.parent; p; p = p.parent) {
    if (ts.isFunctionDeclaration(p) && p.name) return p.name.text
    if ((ts.isArrowFunction(p) || ts.isFunctionExpression(p)) && ts.isVariableDeclaration(p.parent) && ts.isIdentifier(p.parent.name)) return p.parent.name.text
  }
  return '<module>'
}

export function scanSource(file: string, text: string): DisabledSite[] {
  const sf = parseSource(file, text)
  const out: DisabledSite[] = []
  const visit = (n: ts.Node): void => {
    if (ts.isJsxOpeningElement(n) || ts.isJsxSelfClosingElement(n)) check(n)
    ts.forEachChild(n, visit)
  }
  const check = (el: ts.JsxOpeningElement | ts.JsxSelfClosingElement): void => {
    const tag = tagName(el)
    if (SKIP_TAGS.has(tag)) return
    for (const attrName of ['disabled', 'aria-disabled']) {
      const a = attrOf(el, attrName)
      if (!a) continue
      const v = attrExpr(a)
      if (v === null || (v !== true && isFalseLiteral(v))) continue
      // `disabled={undefined}` / `disabled={!!x && …}`：undefined 字面量等同没写
      if (v !== true && ts.isIdentifier(v) && v.text === 'undefined') continue
      // `aria-disabled` 挂在 span / div / label 这类不可点的说明元素上（既没 onClick 也没 role）：它不是控件，没有「点了没反应」
      if (attrName === 'aria-disabled' && /^(span|div|label|li|p)$/.test(tag) && !attrOf(el, 'onClick') && !attrOf(el, 'role')) continue
      const exprText = v === true ? 'true' : squash(v, sf)
      const dIdents = v === true ? new Set<string>() : identsIn(v)
      const container = ts.isJsxOpeningElement(el) ? el.parent : el
      let exempt: DisabledSite['exempt'] = null
      if (isBusyStructural(el, container, v)) exempt = 'busy-structural'
      else if (v !== true && isBusyByName(v)) exempt = 'busy-name'
      else if (v !== true && isFormLock(v, sf)) exempt = 'form-lock'
      else if (v !== true && isForwarded(v, el)) exempt = 'forwarded'
      else if (v !== true && isEmptyValue(v)) exempt = 'empty'
      else if (v !== true && isBusyOrEmpty(v)) exempt = 'busy-or-empty'
      else if (v !== true && isBoundary(v)) exempt = 'boundary'
      let hasReason = false
      const attrsOk = /^Menu/.test(tag) ? new Set([...REASON_ATTRS_ANY, ...REASON_ATTRS_MENU]) : REASON_ATTRS_ANY
      for (const x of el.attributes.properties) {
        if (!ts.isJsxAttribute(x) || !attrsOk.has(x.name.getText())) continue
        const ev = attrExpr(x)
        if (ev && ev !== true && carriesReason(ev, dIdents)) hasReason = true
      }
      if (!hasReason && tipAncestorCarries(el, attrName, dIdents)) hasReason = true
      const { line } = sf.getLineAndCharacterOfPosition(el.getStart(sf))
      out.push({ file, key: `${enclosingName(el)} :: <${tag} ${attrName}={${exprText}}>`, line: line + 1, hasReason, exempt })
    }
  }
  visit(sf)
  return out
}

export function scan(): DisabledSite[] {
  const files: string[] = []
  walk(SRC, files)
  const out: DisabledSite[] = []
  for (const f of files.sort()) out.push(...scanSource(relative(SRC, f).split('\\').join('/'), readFileSync(f, 'utf8')))
  return out
}

if (process.argv[1] && /disabledReasonScan\.ts$/.test(process.argv[1])) {
  const all = scan()
  const bad = all.filter((s) => !s.hasReason && !s.exempt)
  const by: Record<string, number> = {}
  for (const x of all) if (x.exempt) by[x.exempt] = (by[x.exempt] ?? 0) + 1
  console.log(JSON.stringify({ total: all.length, exempt: by, withReason: all.filter((s) => s.hasReason).length, bad: bad.length }))
  const kind = process.argv.find((a) => a.startsWith('--kind='))?.slice(7)
  if (kind) { for (const x of all.filter((s) => s.exempt === kind || (kind === 'reason' && s.hasReason))) console.log(`${x.file}:${x.line}  ${x.key}`); process.exit(0) }
  for (const s of bad) console.log(`${s.file}:${s.line}  ${s.key}`)
}
if (process.argv[1] && /disabledReasonScan\.ts$/.test(process.argv[1]) && process.argv.includes('--json')) {
  console.log(JSON.stringify(scan().filter((s) => !s.hasReason && !s.exempt)))
}
