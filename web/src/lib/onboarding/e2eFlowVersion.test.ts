import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { CURRENT } from '@/lib/featureAnnouncement'
import { ONBOARDING_FLOW_VERSION } from '@/store/onboardingStore'
import { CARD_HINTS } from './hints'

/**
 * e2e 预置的 onboarding 状态必须跟着当前教程纪元走：低于它的 blob 会被迁回新手态，
 * 教程层挡住「老手版主页」类用例（#1269 CI 大面积红）。e2e 的 Node 侧不引应用源码，
 * 所以 fixtures 里抄了一份常量——这里看护两者相等，并禁止别处再手写字面版本号。
 */
const E2E_DIR = path.resolve(__dirname, '../../../e2e')

describe('e2e 的 onboarding flowVersion', () => {
  it('fixtures.ts 的常量等于应用源头的 ONBOARDING_FLOW_VERSION', () => {
    const src = readFileSync(path.join(E2E_DIR, 'fixtures.ts'), 'utf-8')
    const m = /export const ONBOARDING_FLOW_VERSION = (\d+)/.exec(src)
    expect(m, 'fixtures.ts 缺 ONBOARDING_FLOW_VERSION').not.toBeNull()
    expect(Number(m![1])).toBe(ONBOARDING_FLOW_VERSION)
  })

  it('除 story-onboarding.spec.ts（有意测旧版迁移）外，e2e 不手写 flowVersion 数字字面量', () => {
    const offenders: string[] = []
    for (const f of readdirSync(E2E_DIR)) {
      if (!/\.ts$/.test(f) || f === 'story-onboarding.spec.ts') continue
      const lines = readFileSync(path.join(E2E_DIR, f), 'utf-8').split('\n')
      lines.forEach((l, i) => {
        if (/flowVersion:\s*\d+/.test(l)) offenders.push(`${f}:${i + 1}`)
      })
    }
    expect(offenders).toEqual([])
  })

  // #2564：两条转换用例自己写了一格没有 schemaVersion / flowVersion 的 onboarding 状态——上面那条只认「写了数字字面量」，
  // 没写版本号的那格照样漏过去；读回来是新手态，首启的引导盖住页面，用例只能靠点掉欢迎页往下走，换成新引导后整条超时
  it('自己写 tavotto.onboarding 的 e2e 文件：要么用 fixtures 的 COMPLETED_ONBOARDING，要么那格带 schemaVersion 与 ONBOARDING_FLOW_VERSION', () => {
    const offenders: string[] = []
    for (const f of readdirSync(E2E_DIR)) {
      if (!/\.ts$/.test(f) || f === 'fixtures.ts') continue
      const src = readFileSync(path.join(E2E_DIR, f), 'utf-8')
      if (!/setItem\(\s*['"]tavotto\.onboarding['"]/.test(src)) continue
      const viaConstant = src.includes('COMPLETED_ONBOARDING')
      const ownBlob = src.includes('schemaVersion') && src.includes('ONBOARDING_FLOW_VERSION')
      if (!viaConstant && !ownBlob) offenders.push(f)
    }
    expect(offenders).toEqual([])
  })
})

describe('e2e 默认把动画卡提示记成学会了（ADR 0177）', () => {
  it('fixtures.ts 的 CARD_HINTS 等于应用源头的那一份——新增一张卡要同步，否则它会在别的用例里冒出来', () => {
    const src = readFileSync(path.join(E2E_DIR, 'fixtures.ts'), 'utf-8')
    const m = /export const CARD_HINTS = \[([^\]]*)\] as const/.exec(src)
    expect(m, 'fixtures.ts 缺 CARD_HINTS').not.toBeNull()
    const listed = [...m![1].matchAll(/'([a-z_]+)'/g)].map((x) => x[1])
    expect(listed.sort()).toEqual([...CARD_HINTS].sort())
  })
})

describe('e2e 默认把「新功能」卡记成看过（ADR 0254）', () => {
  it('fixtures.ts 的 CURRENT_ANNOUNCEMENTS 等于这一版介绍的那几项——换介绍要同步，否则它会盖住老用户用例的画布', () => {
    const src = readFileSync(path.join(E2E_DIR, 'fixtures.ts'), 'utf-8')
    const m = /export const CURRENT_ANNOUNCEMENTS = \[([^\]]*)\] as const/.exec(src)
    expect(m, 'fixtures.ts 缺 CURRENT_ANNOUNCEMENTS').not.toBeNull()
    expect([...m![1].matchAll(/'([^']+)'/g)].map((x) => x[1])).toEqual(CURRENT.map((a) => a.id))
  })
})
