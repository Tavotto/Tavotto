/**
 * 图内文字的快捷编辑弹层排版：格式条与元素名同一行、盖不住名字，右缘与文字框、各行控件对齐；
 * 改过值之后恢复钮落在标签列里，不压标签、不挤动控件。
 *
 * 只比同一屏里元素之间的相对位置，不钉字体名与绝对像素（各平台字宽不同）。
 */
import { expect, test, waitForFigureEdit } from './fixtures'
import type { Page } from '@playwright/test'

const measure = (page: Page) =>
  page.locator('[data-quick-popover]').evaluate((card) => {
    const one = (root: Element, sel: string) => {
      const all = root.querySelectorAll(sel)
      if (all.length !== 1) throw new Error(`${sel}: ${all.length}`)
      return all[0]
    }
    const rect = (n: Element | Range) => {
      const r = n.getBoundingClientRect()
      return { left: r.left, right: r.right, top: r.top, bottom: r.bottom }
    }
    const text = (n: Element) => {
      const range = document.createRange()
      range.selectNodeContents(n)
      return rect(range)
    }
    const head = one(card, '[data-quick-head]')
    return {
      card: rect(card),
      head: text(head),
      headCut: head.scrollWidth > head.clientWidth + 1,
      bar: rect(one(document.body, '[data-rich-pill]')),
      field: rect(one(card, '[data-rich-mode]')),
      rows: [...card.querySelectorAll('[data-row-grid]')].map((row) => {
        const reset = row.querySelector('[data-reset-prop]')
        const label = one(row, '[data-row-label]')
        return { label: text(label), control: rect(label.nextElementSibling!), reset: reset && rect(reset) }
      }),
    }
  })

const openLegendCard = async (app: () => Promise<{ baseURL: string }>, page: Page) => {
  const a = await app()
  await page.setViewportSize({ width: 1500, height: 950 })
  await page.goto(a.baseURL)
  await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  const at = await page.locator('[data-element-svg] [id="axes_0.legend.texts_0"]').evaluate((n) => {
    const r = n.getBoundingClientRect()
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
  })
  await page.mouse.dblclick(at.x, at.y)
  const popover = page.locator('[data-quick-popover]')
  await expect(page.locator('[data-rich-pill]')).toBeVisible()
  await expect.poll(() => popover.evaluate((el) => el.getAnimations({ subtree: true }).length)).toBe(0)
  return popover
}

for (const locale of ['zh-CN', 'en-US'] as const) {
  test.describe(locale, () => {
    test.use({ locale })

    test(`快捷编辑弹层：格式条不盖元素名，控件右缘对齐，恢复钮不压标签（${locale}）`, async ({ app, page }) => {
      const popover = await openLegendCard(app, page)

      const m = await measure(page)
      expect(m.headCut, '元素名应当完整').toBe(false)
      expect(m.bar.left, '格式条盖住了元素名').toBeGreaterThanOrEqual(m.head.right)
      expect(m.bar.top).toBeGreaterThanOrEqual(m.card.top)
      expect(m.bar.bottom).toBeLessThanOrEqual(m.field.top)
      expect(Math.abs(m.bar.right - m.field.right)).toBeLessThanOrEqual(0.5)
      expect(m.rows.length).toBeGreaterThanOrEqual(4)
      for (const row of m.rows) {
        expect(Math.abs(row.control.right - m.field.right)).toBeLessThanOrEqual(0.5)
        // 控件占这一行的大半，标签与控件之间不留大空档
        expect(row.control.right - row.control.left).toBeGreaterThan((m.field.right - m.field.left) * 0.7)
      }

      await popover.locator('[data-prop="weight"] button').click()
      await popover.locator('[data-prop="ha"] [data-value="right"]').click()
      await expect(popover.locator('[data-reset-prop]')).not.toHaveCount(0)
      const after = await popover.evaluate((card) =>
        [...card.querySelectorAll('[data-row-grid]')].map((row) => {
          const label = row.querySelector('[data-row-label]')!
          // 只量看得见的字：改过之后标签里多一句只给读屏的「已修改」（裁成 1px 的盒），它不占版面
          const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT)
          let right = -Infinity
          while (walker.nextNode()) {
            if (walker.currentNode.parentElement!.getBoundingClientRect().width <= 1) continue
            const range = document.createRange()
            range.selectNodeContents(walker.currentNode)
            right = Math.max(right, range.getBoundingClientRect().right)
          }
          const c = label.nextElementSibling!.getBoundingClientRect()
          return {
            label: right,
            control: { left: c.left, right: c.right },
            reset: row.querySelector('[data-reset-prop]')?.getBoundingClientRect().toJSON() as DOMRect | undefined,
          }
        }),
      )
      after.forEach((row, i) => {
        expect(Number.isFinite(row.label), '没有量到标签文字').toBe(true)
        expect(row.control.left).toBeCloseTo(m.rows[i].control.left, 0)
        expect(row.control.right).toBeCloseTo(m.rows[i].control.right, 0)
        if (!row.reset) return
        expect(row.reset.left, '恢复钮压住了标签').toBeGreaterThanOrEqual(row.label - 0.5)
        expect(row.reset.right).toBeLessThanOrEqual(row.control.left)
      })
    })
  })
}

test('快捷编辑弹层的色号框：右缘对齐、回车生效、Esc 放弃输入不关卡片，取色面板的 Esc 只收面板', async ({ app, page }) => {
  const popover = await openLegendCard(app, page)
  const hex = popover.locator('[data-prop="color"] [data-color-hex]')
  await expect(hex).toBeVisible()
  const right = (sel: string) => popover.locator(sel).evaluate((n) => n.getBoundingClientRect().right)
  expect(Math.abs((await right('[data-prop="color"] [data-color-hex]')) - (await right('[data-rich-mode]')))).toBeLessThanOrEqual(0.5)

  await hex.fill('#C0392B')
  await hex.press('Enter')
  await expect(popover.locator('[data-prop="color"] [data-reset-prop]')).toBeVisible()
  await expect(hex).toHaveValue('#C0392B')

  // 打到一半恰好是合法的三位简写：Esc 必须放弃它，而不是随失焦写进去
  await hex.fill('#0af')
  await hex.press('Escape')
  await expect(hex).toHaveValue('#C0392B')
  await expect(popover).toHaveAttribute('data-state', 'open')

  await popover.locator('[data-prop="color"] [data-color-swatch]').click()
  const panel = page.locator('[data-popover]')
  await expect(panel).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(popover).toHaveAttribute('data-state', 'open')
})
