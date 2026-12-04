/**
 * 故事线引导挂在应用入口上、且只在那里（ADR 0229 第 5 层入口切换；第 4 层时这条看护的是「入口切换前不可达」）。
 *
 * 判据的主语：各入口的**传递导入闭包**（静态与动态 import 都算，写法同 `embeddedNoTutorial.test.ts`）——
 *   * 应用入口 `appMain.tsx` 与主入口 `main.tsx`：闭包里有入口层 `StoryHost` 与引导本身；
 *   * 试用页（Pyodide playground）与 Codex 画布（MCP）：闭包里一个 `components/onboarding/story/` 的文件都没有。
 */
import { existsSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '../../..')

const IMPORT_RE = /(?:import|export)\s+(?:[^'"()]*?\s+from\s+)?['"]([^'"]+)['"]|import\(\s*['"]([^'"]+)['"]\s*\)/g

function resolveSpec(from: string, spec: string): string | null {
  let base: string
  if (spec.startsWith('@/')) base = resolve(SRC, spec.slice(2))
  else if (spec.startsWith('.')) base = resolve(dirname(from), spec)
  else return null
  for (const cand of [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`]) {
    if (/\.(ts|tsx)$/.test(cand) && existsSync(cand)) return cand
  }
  return null
}

function closure(entry: string): string[] {
  const seen = new Set<string>()
  const stack = [resolve(SRC, entry)]
  while (stack.length > 0) {
    const file = stack.pop()!
    if (seen.has(file)) continue
    seen.add(file)
    for (const m of readFileSync(file, 'utf8').matchAll(IMPORT_RE)) {
      const next = resolveSpec(file, m[1] ?? m[2])
      if (next) stack.push(next)
    }
  }
  // Windows 的 resolve() 产出反斜杠，统一成 POSIX 形状再比
  return [...seen].map((f) => f.slice(SRC.length + 1).split('\\').join('/'))
}

const STORY = 'components/onboarding/story/'

describe('故事线引导只挂在应用入口上', () => {
  it('探针自检：引导自己的闭包里确实有画框与舞台协议（扫描没瞎）', () => {
    const files = closure('components/onboarding/story/StoryOnboarding.tsx')
    expect(files).toContain('components/onboarding/story/StageFrame.tsx')
    expect(files).toContain('onboardingStage/protocol.ts')
  })

  it.each([['appMain.tsx'], ['main.tsx']])('%s 的导入闭包里有入口层 StoryHost 与引导本身', (entry) => {
    const files = closure(entry)
    // 主入口经动态 import 走到应用本身：闭包要足够大，说明真的扫进了应用
    expect(files.length).toBeGreaterThan(200)
    expect(files).toContain('App.tsx')
    expect(files).toContain('components/onboarding/StoryHost.tsx')
    expect(files).toContain(`${STORY}StoryOnboarding.tsx`)
  })

  // 引导只属于桌面版 / 浏览器里的完整应用：试用页（Pyodide playground）与 Codex 画布（MCP）的入口永远带不上它
  it.each([['playground/main.tsx'], ['mcp/main.tsx']])('内嵌宿主 %s 的导入闭包里没有 components/onboarding/story/', (entry) => {
    const files = closure(entry)
    expect(files.length).toBeGreaterThan(200)
    expect(files.filter((f) => f.startsWith(STORY))).toEqual([])
  })
})
