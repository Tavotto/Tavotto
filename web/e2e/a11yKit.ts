/**
 * 无障碍门禁的共用判据（从 a11y.spec.ts 原样挪出：Playwright 不允许一个 spec 导入另一个 spec，
 * 第二份 spec——a11y-1-0-surfaces.spec.ts——要用同一套 axe + incomplete 交代 + 自算对比度）。
 */
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect } from '@playwright/test'
import { tabKey } from './keyboardNavigation'
import { lowContrastNodes } from './contrast'
import { resolveScanned, type ScannedNode } from './scannedNodes'

/**
 * **axe 的 `incomplete` 不是「通过」，是「axe 查不了」**（issue #130）。
 *
 * 只断言 `results.violations` 的门禁把两件事混成了一件：「查过了，没问题」和
 * 「根本没查」。实证：我们「整行可点」的写法（`absolute inset-0` 的按钮盖在行
 * 内容上）让 axe 算不出背景色，于是 color-contrast 整片进 `incomplete`；把
 * `--color-warn` 改成明显不达标的 `#e8c98f`，只看 violations 的检查照样绿。
 *
 * 所以每条用例都要把 `incomplete` 交代清楚。两条纪律：
 *
 * 1. **豁免绑在场景上，不是绑在规则 id 上。** 一张全局表会让「项目选择器上冒出
 *    aria-hidden-focus」也被静默接受，理由却写着「由导出对话框那条用例的 focus
 *    trap 覆盖」——那是在更粗的粒度上重造同一个失灵。
 * 2. **每条豁免都得把 axe 没做完的那件事自己做一遍**，并逐节点核对。只写一句
 *    「由别处覆盖」而不验，等于换个地方写「查不了 = 通过」。
 *
 * （两条都是 Codex 在 PR #167 上指出的，成立。）
 */
export interface IncompleteAllowance {
  rule: string
  /** axe 查不了，但这件事由谁覆盖 */
  why: string
  /** 逐节点核对：拿到 axe 报的节点（选择器 + 扫描那一刻的 html 片段），自己去页面里把那件事查一遍 */
  verify: (page: Page, nodes: ScannedNode[]) => Promise<void>
}

/**
 * 模态对话框打开时，Radix 把背景整片标成 `aria-hidden` 并插入焦点哨兵；axe 判不出
 * 「它同时也进不去焦点」，于是整片进 incomplete。
 *
 * 核对的是**语义**而不是选择器长相：每个节点要么是 Radix 的焦点哨兵，要么处在
 * 一棵 `aria-hidden` 的子树里，且都在对话框**之外**。而「焦点确实困在对话框里」
 * 由同一条用例紧接着那圈 Tab 断言覆盖。
 */
export const dialogBackgroundIsInert: IncompleteAllowance = {
  rule: 'aria-hidden-focus',
  why: '对话框背景整片 aria-hidden；焦点进不去这一点由同一条用例的 focus trap 断言覆盖',
  verify: async (page, nodes) => {
    const bad: string[] = []
    for (const f of await resolveScanned(page, nodes)) {
      if (f.found === 'unparseable') bad.push(`${f.target}（选择器解析不了）`)
      // gone / other：扫描之后已经消失（或这个字符串现在指着别人）——不构成放行理由，也不构成失败
      if (f.found !== 'same') continue
      if (f.inDialog || (!f.guard && !f.hidden)) {
        bad.push(`${f.target}（guard=${f.guard} hidden=${f.hidden} inDialog=${f.inDialog}）`)
      }
    }
    expect(
      bad,
      'aria-hidden-focus 的 incomplete 里混进了不属于「对话框背景已 inert」这一类的节点',
    ).toEqual([])
  },
}

/**
 * 被覆盖层遮住的文字，axe 算不出背景色 → 整片进 incomplete。
 *
 * 这**正是自算对比度那条判据存在的理由**：它不依赖 axe 能不能算出背景色，扫的是
 * 整个 root，且把 CSS `opacity` 计入有效 alpha。所以这里核对的是「axe 报的每一个
 * 节点，我们自己那把尺子确实量得到」——量不到的要红，不能靠规则 id 一刀放行。
 */
export const contrastCoveredByOurOwnRuler: IncompleteAllowance = {
  rule: 'color-contrast',
  why: '覆盖层下 axe 算不出背景色；由本文件的自算对比度判据逐节点覆盖',
  verify: async (page, nodes) => {
    const unreachable: string[] = []
    for (const f of await resolveScanned(page, nodes)) {
      if (f.found === 'unparseable') unreachable.push(`${f.target}（选择器解析不了）`)
      if (f.found !== 'same') continue
      // 自算判据只看「自己直接持有文字」的元素；禁用态按 WCAG 1.4.3 本就不在
      // 范围内。两者都不是就说明它落在我们的尺子之外，这条豁免对它不成立。
      if (!f.direct && !f.disabled) unreachable.push(`${f.target}（没有直接文字，自算判据扫不到它）`)
    }
    expect(
      unreachable,
      'color-contrast 的 incomplete 里有自算判据也覆盖不到的节点——不能按规则 id 放行',
    ).toEqual([])
  },
}

/**
 * 键帽按钮（`.btn-primary` / `.btn-key` / `.btn-danger-key`）的底上叠着一层渐变光泽，axe 对
 * `background-image` 判不出背景色 → color-contrast 进 incomplete。自算判据只叠 `background-color`，
 * 也看不见渐变，所以这里自己做：节点必须落在键帽里，文字色对「键底色 + 渐变的每个色标」逐一算够 4.5:1。
 */
export const contrastOverKeyGradient: IncompleteAllowance = {
  rule: 'color-contrast',
  why: '键帽的渐变光泽让 axe 算不出背景色；这里逐节点把每个色标叠到键底色上自己算对比度',
  verify: async (page, nodes) => {
    const found = await resolveScanned(page, nodes)
    const unparseable = found.filter((f) => f.found === 'unparseable').map((f) => `${f.target}（选择器解析不了）`)
    const bad = await page.evaluate((targets) => {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 1
      const ctx = canvas.getContext('2d', { willReadFrequently: true })!
      // 依次叠上各层颜色后读像素；浏览器解不出的颜色返回 null（`fillStyle` 认不出时静默不改值）
      const paint = (layers: string[]): number[] | null => {
        ctx.clearRect(0, 0, 1, 1)
        for (const color of layers) {
          ctx.fillStyle = '#010203'
          ctx.fillStyle = color
          if (ctx.fillStyle === '#010203') return null
          ctx.fillRect(0, 0, 1, 1)
        }
        return [...ctx.getImageData(0, 0, 1, 1).data]
      }
      const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
      const lum = (c: number[]) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])
      return targets.flatMap((target) => {
        const el = document.querySelector(target)
        const key = el?.closest('.btn-primary, .btn-key, .btn-danger-key')
        if (!el || !key) return [`${target}（不在键帽按钮里）`]
        const { backgroundColor, backgroundImage } = getComputedStyle(key)
        const base = paint([backgroundColor])
        if (!base || base[3] < 255) return [`${target}（键底色不是不透明的：${backgroundColor}）`]
        const stops = backgroundImage.match(/(?:rgba?|color|oklab|oklch)\([^()]*\)/g)
        if (!stops) return [`${target}（键上没有可读的渐变色标：${backgroundImage}）`]
        const color = getComputedStyle(el).color
        return stops.flatMap((stop) => {
          const bg = paint([backgroundColor, stop])
          const fg = paint([backgroundColor, stop, color])
          if (!bg || !fg) return [`${target}（颜色解析不了：${stop} / ${color}）`]
          const [hi, lo] = [lum(fg), lum(bg)].sort((a, b) => b - a)
          const ratio = (hi + 0.05) / (lo + 0.05)
          return ratio < 4.5 ? [`${target} 在色标 ${stop} 上只有 ${ratio.toFixed(2)}:1`] : []
        })
      })
    }, found.filter((f) => f.found === 'same').map((f) => f.target))
    expect([...unparseable, ...bad], '键帽渐变上的 color-contrast 没过自算核对').toEqual([])
  },
}

/**
 * axe 判不了标题层级时（跨 landmark、`role="heading"` 的自定义标题）也会进
 * incomplete。同样不按 id 放行：这里**自己把那件事查一遍**——文档顺序上标题层级
 * 不许一次跳超过一级（`h2` 之后直接 `h4` 是屏幕阅读器用户真会迷路的那种）。
 */
export const headingOrderCheckedByOurselves: IncompleteAllowance = {
  rule: 'heading-order',
  why: 'axe 判不了跨 landmark 的标题顺序；这里自己按文档顺序核对不跳级',
  verify: async (page) => {
    const jumps = await page.evaluate(() => {
      const levelOf = (h: Element): number =>
        Number(h.getAttribute('aria-level') ?? h.tagName.slice(1))
      const heads = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6,[role="heading"]')]
        .filter((h) => (h as HTMLElement).getClientRects().length > 0)
      const out: string[] = []
      let prev = 0
      for (const h of heads) {
        const lvl = levelOf(h)
        if (prev && lvl > prev + 1) {
          out.push(`${(h.textContent ?? '').trim().slice(0, 16)}：h${prev} → h${lvl}`)
        }
        prev = lvl
      }
      return out
    })
    expect(jumps, '标题层级跳级了（axe 判不了这一条，所以这里自己查）').toEqual([])
  },
}

export interface AxeReport {
  violations: unknown[]
  incomplete: { id: string; impact: string | null | undefined; nodes: ScannedNode[] }[]
}

/**
 * 等到界面真的静止再量：文档里不剩任何**会结束**的动画 / 过渡（无限循环的转圈不算，
 * 它不改颜色的稳态）。只关 reduced-motion 不够——它只缩短**之后**才起的过渡，
 * 切主题 / 开对话框时已经在跑的颜色过渡（duration-fast）照走原来的时长；慢 runner
 * （Windows WebKit）上 axe 就量到「一半浅色前景、一半深色底」的插值色
 * （例：#1b1b18 压在 #161615 上，对比度 1.04）。
 * 循环到两轮之间没有新的动画冒出来才算静止（一批结束可能触发下一批）。
 */
export async function waitForStillUi(page: Page): Promise<void> {
  await page.evaluate(async () => {
    const finite = (a: Animation) => {
      const end = a.effect?.getComputedTiming().endTime
      return typeof end === 'number' && Number.isFinite(end)
    }
    for (let round = 0; round < 20; round++) {
      const running = document.getAnimations().filter((a) => a.playState !== 'finished' && finite(a))
      if (!running.length) {
        // 再让两帧：刚好在这一帧起的过渡要等样式重算后才进 getAnimations
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
        if (!document.getAnimations().some((a) => a.playState !== 'finished' && finite(a))) return
        continue
      }
      await Promise.all(running.map((a) => a.finished.catch(() => undefined)))
    }
    throw new Error('界面 20 轮之后仍有未结束的动画 / 过渡')
  })
}

/** 扫描一次，拿回 critical/serious 违规与**全部** incomplete（含每个节点的 target）。
 *  扫描前把动效关掉：对话框/抽屉的进出场动画进行到一半时，axe 对
 *  颜色对比的取样会撞上过渡态，产出不可复现的假阳性；应用本来就支持
 *  prefers-reduced-motion，这也是它的一次真实行使。已经在跑的过渡不受它影响，
 *  所以还要 `waitForStillUi` 等它们走完。 */
export async function axeReport(page: Page, { include, exclude }: { include?: string; exclude?: string } = {}): Promise<AxeReport> {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await waitForStillUi(page)
  let builder = new AxeBuilder({ page })
  if (include) builder = builder.include(include)
  if (exclude) builder = builder.exclude(exclude)
  const results = await builder.analyze()
  return {
    violations: results.violations
      .filter((v) => v.impact === 'critical' || v.impact === 'serious')
      .map((v) => ({
        id: v.id,
        impact: v.impact,
        nodes: v.nodes.slice(0, 5).map((n) => ({
          target: n.target.join(' '),
          why: n.failureSummary?.split('\n').slice(0, 3).join(' '),
        })),
      })),
    incomplete: results.incomplete.map((v) => ({
      id: v.id,
      impact: v.impact,
      // html 是 axe 扫描那一刻的 outerHTML 片段：verify 用它核对节点身份（resolveScanned）
      nodes: v.nodes.map((n) => ({ target: n.target.join(' '), html: n.html ?? '' })),
    })),
  }
}

/**
 * 一处界面的完整可访问性判据：
 *   ① axe 没有 critical/serious **违规**；
 *   ② axe 说「查不了」的，**这个场景**必须逐条声明去处，且每条都把那件事自己
 *      查一遍、逐节点核对；
 *   ③ **自算对比度**没有不达标的文字——不依赖 axe 能不能算出背景色，并且把 CSS
 *      `opacity` 计入有效 alpha（禁用态按 WCAG 1.4.3 排除）。
 *
 * `allow` 默认是空的：一处界面**本来就该**没有「查不了」。要放行就得写清楚并验。
 */
export async function expectAccessible(
  page: Page,
  {
    allow = [] as IncompleteAllowance[],
    root = 'body',
    include,
    exclude,
    decorative,
  }: { allow?: IncompleteAllowance[]; root?: string; include?: string; exclude?: string; decorative?: string } = {},
) {
  const report = await axeReport(page, { include, exclude })
  expect(report.violations).toEqual([])

  const byRule = new Map(allow.map((a) => [a.rule, a]))
  const unexplained = report.incomplete
    .filter((v) => !byRule.has(v.id))
    .map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length }))
  expect(
    unexplained,
    '这个场景冒出了没有交代的「axe 查不了」——先定性它由谁覆盖，再在该用例上声明并验',
  ).toEqual([])

  for (const v of report.incomplete) {
    await byRule.get(v.id)!.verify(page, v.nodes)
  }
  // 刻意不断言「声明了就必须出现」：同一处界面的 incomplete 会随抽屉开合、卡片
  // 数量、浏览器而变（实测工作台在 chromium 上有 color-contrast、chromium-en 上
  // 没有）。每条豁免都带着真核对，用不上并不构成放行。

  expect(
    await lowContrastNodes(page, root, { skip: decorative }),
    '自算 WCAG 对比度不达标（axe 可能因为覆盖层根本没测到这些节点）',
  ).toEqual([])
}


/**
 * 键盘可达：从 `root` 紧前面按 Tab 走进 `root`，再连按 Tab，直到焦点走出 `root` 或走满 `limit` 次；
 * 每个落脚点都必须是真看得见的（有尺寸、没被 display/visibility 藏起来），且至少有 `min` 个。
 * 「焦点环」这一层的像素判据另有全局样式门禁，这里只守「Tab 真能走进这块界面、且不落在看不见的东西上」。
 */
export async function expectKeyboardReach(page: Page, root: string, { min = 1, limit = 40 } = {}): Promise<number> {
  const describe = (sel: string) =>
    page.evaluate((root) => {
      const host = document.querySelector<HTMLElement>(root)
      const el = document.activeElement as HTMLElement | null
      if (!host || !el || el === document.body || !host.contains(el)) return null
      const r = el.getBoundingClientRect()
      const cs = getComputedStyle(el)
      const visible = r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'
      return `${visible ? 'ok' : 'HIDDEN'} ${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}${el.getAttribute('aria-label') ? `[${el.getAttribute('aria-label')}]` : ''}`
    }, sel)
  // 从区域**外面**按 Tab 走进去（Codex #2817）：在区域前面临时放一个可聚焦的哨兵，聚焦它再按 Tab。
  // 直接 focus() 区域里的第一个按钮证明不了键盘走得进——`tabindex="-1"` 的按钮照样 focus 得上，
  // 而 Tab 会整块跳过。哨兵放在区域在 Tab 顺序里的紧前面（DOM 上的前一个兄弟位置），用完即删。
  const placed = await page.evaluate((root) => {
    const host = document.querySelector<HTMLElement>(root)
    if (!host?.parentElement) return 'none' as const
    const s = document.createElement('span')
    s.tabIndex = 0
    s.setAttribute('data-a11y-tab-sentinel', '')
    s.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;overflow:hidden'
    host.parentElement.insertBefore(s, host)
    s.focus()
    if (document.activeElement === s) return 'sentinel'
    // 焦点陷阱（模态）会立刻把焦点拉回区域里：键盘到得了由陷阱保证，从里面接着走
    return host.contains(document.activeElement) ? 'trapped' : 'none'
  }, root)
  expect(placed, `${root} 不存在，或前面放不下 Tab 起点`).not.toBe('none')
  if (placed === 'sentinel') await page.keyboard.press(tabKey())
  await page.evaluate(() => document.querySelector('[data-a11y-tab-sentinel]')?.remove())
  const entered = await page.evaluate((root) => !!document.querySelector(root)?.contains(document.activeElement), root)
  expect(entered, `从 ${root} 前面按 Tab 没有走进 ${root}（焦点落在 ${await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 120))}）`).toBe(true)
  const stops: string[] = []
  for (let i = 0; i < limit; i++) {
    const here = await describe(root)
    if (here === null) break
    stops.push(here)
    await page.keyboard.press(tabKey())
  }
  expect(stops.filter((s) => s.startsWith('HIDDEN')), `键盘焦点落在了看不见的元素上：${stops.join(' | ')}`).toEqual([])
  expect(stops.length, `Tab 在 ${root} 里一共只落了 ${stops.length} 站：${stops.join(' | ')}`).toBeGreaterThanOrEqual(min)
  return stops.length
}

/** 对话框焦点纪律：连按 Tab 一整圈焦点永远在对话框里；Escape 关闭后焦点回到触发它的控件 */
export async function expectDialogFocusDiscipline(page: Page, dialogSelector: string, trigger: ReturnType<Page['locator']>, rounds = 25) {
  for (let i = 0; i < rounds; i++) {
    await page.keyboard.press(tabKey())
    const inside = await page.evaluate((sel) => !!document.activeElement?.closest(sel), dialogSelector)
    expect(inside, `第 ${i + 1} 次 Tab 后焦点跑出了 ${dialogSelector}`).toBe(true)
  }
  // 焦点停在带气泡的控件上（如锁着的 Pro 功能）时，第一下 Escape 先收气泡（Radix 的层栈：最上面那层先退），对话框要第二下
  if (await page.locator('[role="tooltip"]').count()) await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await expect(page.locator(dialogSelector)).toHaveCount(0)
  await expect(trigger).toBeFocused()
}
