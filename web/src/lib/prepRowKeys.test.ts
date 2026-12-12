/**
 * 素材库脚本行的那几个字走动态键 `workspace:prep.row.<key>`（PreparationCard / ScriptLibrary 用模板字符串拼），
 * `pnpm i18n:check` 静态看不见，缺键时界面直接露出字面量（`prep.row.readyProject` 就漏过一次）。
 * 主语：`prepRowKey()` 源码里**每一个**可能返回的 key 字面量（AST 取 `key:` 属性的值，含三元两支），
 * 在 zh-CN 与 en-US 的 workspace.json 里都要有对应叶子（复数键认 `_other`）。
 */
import { describe, expect, it } from 'vitest'
import ts from 'typescript'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))

function returnedKeys(): string[] {
  const file = join(HERE, 'preparationText.ts')
  const sf = ts.createSourceFile(file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true)
  let fn: ts.FunctionDeclaration | undefined
  sf.forEachChild((n) => {
    if (ts.isFunctionDeclaration(n) && n.name?.text === 'prepRowKey') fn = n
  })
  if (!fn) throw new Error('prepRowKey not found')
  const keys = new Set<string>()
  const literals = (e: ts.Expression): void => {
    if (ts.isStringLiteral(e) || ts.isNoSubstitutionTemplateLiteral(e)) keys.add(e.text)
    else if (ts.isConditionalExpression(e)) {
      literals(e.whenTrue)
      literals(e.whenFalse)
    } else if (ts.isParenthesizedExpression(e)) literals(e.expression)
    else throw new Error(`prepRowKey returns a non-literal key: ${e.getText()}`)
  }
  const visit = (n: ts.Node): void => {
    if (ts.isPropertyAssignment(n) && ts.isIdentifier(n.name) && n.name.text === 'key') literals(n.initializer)
    n.forEachChild(visit)
  }
  visit(fn)
  return [...keys].sort()
}

function rowLeaves(locale: string): Set<string> {
  const json = JSON.parse(readFileSync(join(HERE, '..', 'i18n', 'locales', locale, 'workspace.json'), 'utf8'))
  return new Set(Object.keys(json.prep.row as Record<string, string>))
}

describe('prepRowKey 返回的每个 key 都有译文', () => {
  const keys = returnedKeys()

  it('确实从源码取到了 key（取不到就是空对照）', () => {
    expect(keys).toContain('ready')
    expect(keys).toContain('readyProject')
    expect(keys.length).toBeGreaterThan(10)
  })

  for (const locale of ['zh-CN', 'en-US']) {
    it(`${locale} 的 workspace:prep.row 覆盖全部返回键`, () => {
      const leaves = rowLeaves(locale)
      const missing = keys.filter((k) => !leaves.has(k) && !leaves.has(`${k}_other`))
      expect(missing).toEqual([])
    })
  }
})
