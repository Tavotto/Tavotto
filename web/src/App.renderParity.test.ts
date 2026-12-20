/**
 * App 级测试与生产同一棵外壳（来信 TVM-3W7D 的复盘）：主页那一支缺 `TooltipProvider`，生产里一点设置就崩，
 * 而测试在 `<App />` 外面多套了一层 `TooltipProvider`，把缺口盖住了。
 *
 * 规则：渲染 `<App />` 的测试文件里，出现的 `<XxxProvider>` 只能是 `appMain.tsx` 在 App 外面真正套着的那几种。
 * 要多一层 Provider，先加进 appMain，再来测试里套。
 */
import { readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname)
const providersIn = (text: string) => new Set([...text.matchAll(/<([A-Z]\w*Provider)\b/g)].map((m) => m[1]))

describe('App 级测试不许多套生产没有的 Provider', () => {
  it('渲染 <App /> 的测试文件只套 appMain.tsx 里真有的 Provider', () => {
    const production = providersIn(readFileSync(join(SRC, 'appMain.tsx'), 'utf8'))
    expect(production.size, 'appMain.tsx 里一个 Provider 都没读出来：正则该跟着写法更新').toBeGreaterThan(0)
    const files = import.meta.glob('./**/*.test.tsx', { query: '?raw', import: 'default', eager: true }) as Record<
      string,
      string
    >
    const offenders: string[] = []
    let appTests = 0
    for (const [path, text] of Object.entries(files)) {
      if (!/<App\s*\/>/.test(text)) continue
      appTests++
      for (const p of providersIn(text)) {
        if (!production.has(p)) offenders.push(`${relative('.', path)}: <${p}>`)
      }
    }
    expect(appTests, '一个渲染 <App /> 的测试都没找到：glob 或正则失效了').toBeGreaterThan(0)
    expect(offenders).toEqual([])
  })
})
