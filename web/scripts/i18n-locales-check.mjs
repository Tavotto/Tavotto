#!/usr/bin/env node
/**
 * 二档界面语言（ja-JP、ko-KR、zh-TW、es-ES、fr-FR、de-DE、pt-BR、ru-RU、it-IT）的结构检查，以 en-US 为准。
 *
 * 分档：一档 zh-CN / en-US 由 `i18n-check.mjs` 硬门禁（每条新文案两门齐全）；二档只查结构——
 * 占位符、复数形态、嵌套、多出来的 key、空值都是错误，**缺 key 只是警告**（`--allow-missing`，
 * 运行时回退 en-US），发版前由补译流程补齐（docs/i18n.md「补译流程」）。`pnpm i18n:check` 末尾调用它。
 *
 * Integrity check for the nine second-tier Tavotto locales, against en-US.
 *
 *   node scripts/i18n-locales-check.mjs <en-US dir> <locales root> [--report out.md] [--allow-missing] [--locales ja-JP,de-DE]
 *
 *   <en-US dir>     web/src/i18n/locales/en-US
 *   <locales root>  the folder that holds ja-JP/, ko-KR/, ... (each with 8 ns files)
 *
 * Errors (exit code 1):
 *   - file missing / invalid JSON / duplicate key inside one object
 *   - key set differs from en-US (after folding plural suffixes)
 *     (with --allow-missing, a key that en-US has and the locale lacks is only a warning:
 *      i18next falls back to en-US for it. A key the locale has and en-US lacks is still an error.)
 *   - plural forms are not exactly what Intl.PluralRules(locale) needs
 *   - a key is plural in one language and not in the other
 *   - empty value, or a value that is not a string
 *   - {{placeholder}} set differs from en-US
 *     (plural forms: must equal the en `_other` set or the en `_one` set, `count` may be added;
 *      for fr / ru `_one` also covers 0 or 21, so it must keep {{count}} when en `_other` has it)
 *   - <tag> / $t(...) nesting differs from en-US
 * Warnings:
 *   - different number of line breaks, lost leading / trailing space
 *     (ja / zh-TW may drop a space next to a CJK character on purpose)
 * Report:
 *   - length ratio vs en-US, outliers per locale (layout risk for de / fr / es / ru / it / pt)
 */
import fs from 'node:fs'
import path from 'node:path'

const argv = process.argv.slice(2)
const flag = (name) => {
  const i = argv.indexOf(name)
  if (i < 0) return undefined
  const v = argv[i + 1]
  argv.splice(i, 2)
  return v
}
const allowMissing = argv.includes('--allow-missing')
if (allowMissing) argv.splice(argv.indexOf('--allow-missing'), 1)
const reportPath = flag('--report')
const onlyLocales = flag('--locales')
const [enDir, root] = argv
if (!enDir || !root) {
  console.error('usage: node validate-locales.mjs <en-US dir> <locales root> [--report out.md] [--allow-missing] [--locales a,b]')
  process.exit(2)
}
const NS = ['common', 'workspace', 'project', 'inspector', 'dialogs', 'errors', 'ai', 'shortcuts']
const ALL_LOCALES = ['ja-JP', 'ko-KR', 'zh-TW', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'it-IT']
const LOCALES = onlyLocales ? onlyLocales.split(',').map((s) => s.trim()).filter(Boolean) : ALL_LOCALES
const CJK_EDGE_OK = new Set(['ja-JP', 'zh-TW'])
const MUST_KEEP_COUNT_IN_ONE = new Set(['fr-FR', 'ru-RU'])
const PL = /_(zero|one|two|few|many|other)$/

/* ---- duplicate keys: tiny JSON scanner that tracks keys per object ---- */
function duplicateKeys(text) {
  const dups = []
  const stack = [] // each: {type:'o'|'a', keys:Set, expectKey:bool}
  let i = 0
  const readString = () => {
    let s = ''
    i++ // opening quote
    while (i < text.length) {
      const c = text[i]
      if (c === '\\') { s += text.slice(i, i + 2); i += 2; continue }
      if (c === '"') { i++; return s }
      s += c; i++
    }
    return s
  }
  while (i < text.length) {
    const c = text[i]
    const top = stack[stack.length - 1]
    if (c === '{') { stack.push({ type: 'o', keys: new Set(), expectKey: true }); i++ }
    else if (c === '[') { stack.push({ type: 'a' }); i++ }
    else if (c === '}' || c === ']') { stack.pop(); i++ }
    else if (c === ',') { if (top && top.type === 'o') top.expectKey = true; i++ }
    else if (c === '"') {
      const s = readString()
      if (top && top.type === 'o' && top.expectKey) {
        if (top.keys.has(s)) dups.push(s)
        top.keys.add(s)
        top.expectKey = false
      }
    } else i++
  }
  return dups
}

function flatten(obj, prefix = '', out = new Map()) {
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v, key, out)
    else out.set(key, v)
  }
  return out
}
/** Map(base -> {plural:boolean, forms: Map(form|'' -> value)}) */
function bases(flat) {
  const out = new Map()
  for (const [k, v] of flat) {
    const m = k.match(PL)
    const base = m ? k.slice(0, m.index) : k
    const b = out.get(base) ?? { plural: false, forms: new Map() }
    if (m) { b.plural = true; b.forms.set(m[1], v) } else b.forms.set('', v)
    out.set(base, b)
  }
  return out
}
const phs = (s) => new Set([...String(s).matchAll(/\{\{\s*([^}]+?)\s*\}\}/g)].map((m) => m[1].split(',')[0].trim()))
const tags = (s) => [...String(s).matchAll(/<\/?[A-Za-z][\w-]*\s*\/?>/g)].map((m) => m[0].replace(/\s/g, '')).sort().join(' ')
const nests = (s) => [...String(s).matchAll(/\$t\(([^)]*)\)/g)].map((m) => m[1]).sort().join(' ')
const setEq = (a, b) => a.size === b.size && [...a].every((x) => b.has(x))
const fmt = (s) => [...s].sort().join(',') || '∅'
const nl = (s) => (String(s).match(/\n/g) || []).length
const visLen = (s) => [...String(s).replace(/\{\{[^}]+\}\}/g, 'XXXX')].length

const en = {}
for (const ns of NS) en[ns] = bases(flatten(JSON.parse(fs.readFileSync(path.join(enDir, `${ns}.json`), 'utf8'))))

const report = []
const byLocale = new Map()
let totalErrors = 0
const summary = []
for (const loc of LOCALES) {
  const errors = []
  const warns = []
  const ratios = []
  let strings = 0
  const need = new Set(new Intl.PluralRules(loc).resolvedOptions().pluralCategories)
  for (const ns of NS) {
    const file = path.join(root, loc, `${ns}.json`)
    if (!fs.existsSync(file)) { errors.push(`${ns}: file missing`); continue }
    const text = fs.readFileSync(file, 'utf8')
    let obj
    try { obj = JSON.parse(text) } catch (e) { errors.push(`${ns}: invalid JSON (${e.message})`); continue }
    for (const d of duplicateKeys(text)) errors.push(`${ns}: duplicate key "${d}"`)
    const flat = flatten(obj)
    strings += flat.size
    const tb = bases(flat)
    const eb = en[ns]
    for (const k of eb.keys()) if (!tb.has(k)) (allowMissing ? warns : errors).push(`${ns}:${k} missing (falls back to en-US)`)
    for (const k of tb.keys()) if (!eb.has(k)) errors.push(`${ns}:${k} not in en-US`)
    for (const [k, t] of tb) {
      const e = eb.get(k)
      if (!e) continue
      const id = `${ns}:${k}`
      if (e.plural !== t.plural) { errors.push(`${id}: plural in one language only`); continue }
      for (const [f, v] of t.forms) {
        if (typeof v !== 'string') errors.push(`${id}${f && '_' + f}: not a string`)
        else if (!v.trim()) errors.push(`${id}${f && '_' + f}: empty`)
      }
      if (t.plural) {
        const have = new Set(t.forms.keys())
        if (!setEq(have, need)) errors.push(`${id}: plural forms ${fmt(have)}, ${loc} needs ${fmt(need)}`)
      }
      const enOther = e.plural ? e.forms.get('other') ?? [...e.forms.values()].at(-1) : e.forms.get('')
      const enOne = e.plural ? e.forms.get('one') : undefined
      for (const [f, v] of t.forms) {
        if (typeof v !== 'string') continue
        const kid = `${id}${f && '_' + f}`
        const got = phs(v)
        if (!e.plural) {
          if (!setEq(got, phs(enOther))) errors.push(`${kid}: placeholders {${fmt(got)}} vs en {${fmt(phs(enOther))}}`)
        } else {
          const okSets = [phs(enOther)]
          const strictOne = MUST_KEEP_COUNT_IN_ONE.has(loc)
          if (enOne !== undefined) {
            const one = phs(enOne)
            if (!strictOne || f !== 'one') okSets.push(one)
            const withCount = new Set([...one, 'count'])
            okSets.push(withCount)
          }
          if (!okSets.some((s) => setEq(got, s)))
            errors.push(`${kid}: placeholders {${fmt(got)}} vs en {${okSets.map(fmt).join(' | ')}}`)
        }
        const ref = f === 'one' && enOne !== undefined ? enOne : enOther
        if (tags(v) !== tags(ref)) errors.push(`${kid}: tags [${tags(v)}] vs en [${tags(ref)}]`)
        if (nests(v) !== nests(ref)) errors.push(`${kid}: $t() nesting differs from en`)
        if (nl(v) !== nl(ref)) warns.push(`${kid}: ${nl(v)} line breaks vs en ${nl(ref)}`)
        for (const [edge, re] of [['leading', /^\s/], ['trailing', /\s$/]]) {
          if (re.test(ref) && !re.test(v)) {
            const ch = edge === 'leading' ? v[0] : v.at(-1)
            if (CJK_EDGE_OK.has(loc) && ch && ch.codePointAt(0) > 0x2000) continue
            warns.push(`${kid}: lost ${edge} space`)
          }
        }
        const el = visLen(ref)
        if (el >= 12) ratios.push({ kid, r: visLen(v) / el, en: ref, v })
      }
    }
  }
  ratios.sort((a, b) => b.r - a.r)
  const med = ratios.length ? ratios[Math.floor(ratios.length / 2)].r : 0
  const cjk = ['ja-JP', 'ko-KR', 'zh-TW'].includes(loc)
  const limit = cjk ? 1.2 : 2.0
  const outliers = ratios.filter((x) => x.r > limit)
  totalErrors += errors.length
  byLocale.set(loc, { errors, warns })
  summary.push({ loc, strings, errors: errors.length, warns: warns.length, med, over15: ratios.filter((x) => x.r > 1.5).length, outliers: outliers.length })
  report.push(`## ${loc}`, '', `${strings} strings, ${errors.length} errors, ${warns.length} warnings. Median length vs en-US: ${med.toFixed(2)}×. Strings over ${limit}× en: ${outliers.length}.`, '')
  if (errors.length) report.push('### Errors', '', ...errors.map((e) => `- ${e}`), '')
  if (warns.length) report.push('### Warnings', '', ...warns.map((e) => `- ${e}`), '')
  if (outliers.length) {
    report.push(`### Longest relative to en-US (top ${Math.min(15, outliers.length)})`, '', '| key | × en | en | translation |', '|---|---|---|---|')
    for (const o of outliers.slice(0, 15)) {
      const cell = (s) => String(s).replace(/\\/g, '\\\\').replace(/\|/g, '\\|').replace(/\n/g, '⏎').slice(0, 90)
      report.push(`| ${o.kid} | ${o.r.toFixed(2)} | ${cell(o.en)} | ${cell(o.v)} |`)
    }
    report.push('')
  }
}
const head = [
  '# Tavotto new-locale validation report',
  '',
  `Generated ${new Date().toISOString()} by validate-locales.mjs (Node ${process.version}, Intl plural rules from this runtime).`,
  '',
  '| locale | strings | errors | warnings | median length × en | > 1.5× en | outliers |',
  '|---|---|---|---|---|---|---|',
  ...summary.map((s) => `| ${s.loc} | ${s.strings} | ${s.errors} | ${s.warns} | ${s.med.toFixed(2)} | ${s.over15} | ${s.outliers} |`),
  '',
  'Outliers: > 2.0× en for Latin and Cyrillic scripts, > 1.2× en for ja / ko / zh-TW. Only strings whose en text is at least 12 characters are counted; each placeholder counts as 4 characters.',
  '',
]
const out = [...head, ...report].join('\n') + '\n'
if (reportPath) fs.writeFileSync(reportPath, out)
else {
  // 门禁模式（i18n:check 里那一步）：每门一行；错误全列，警告只列前 10 条（全文用 --report 生成）
  for (const s of summary) {
    console.log(`${s.loc}: ${s.strings} 条，${s.errors} 错误，${s.warns} 警告`)
    const own = byLocale.get(s.loc)
    for (const e of own.errors) console.log(`  ✗ ${e}`)
    for (const w of own.warns.slice(0, 10)) console.log(`  ! ${w}`)
    if (own.warns.length > 10) console.log(`  ……另有 ${own.warns.length - 10} 条警告（--report out.md 看全文）`)
  }
}
console.error(totalErrors ? `✘ 二档语言检查：${totalErrors} 处错误` : '✔ 二档语言结构检查通过')
process.exit(totalErrors ? 1 : 0)
