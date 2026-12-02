import { expect, type Page } from '@playwright/test'

/**
 * 「从数据到图」默认开（1.0）：首页先按本机缓存（缺省当关）画一版旧的，后台问到能力后再换成带「只有数据，还没有图」入口卡的版（`tafFlagStore`）。
 * 换版会让 Logo 与内容整体下移一次（新手版约 10px、老手版约 54px），真实能力探测慢的机器（Windows 打包产物冷启动）上换版可以晚到数秒。
 * **凡是从首页起步、要量位置 / 做位移断言 / 焦点走键盘 / 抓拖放区的用例，都要先等这次换版落定**，否则量到的是换版前后各一半。
 * 开着：等入口卡出现；显式关着（`dataFigure:false`）：等那次能力请求回来，且没有入口卡冒出来。只等可观测的条件，不用 sleep。
 * `caps` 要在触发首页挂载的动作（goto / 点首页按钮）之前用 `watchCapabilities` 登记，免得响应已经过去才开始等；只在首页 goto 时用 `gotoHome` 最省事。
 */
export const watchCapabilities = (page: Page) =>
  page.waitForResponse((r) => r.url().includes('/api/ai/capabilities'), { timeout: 20_000 }).catch(() => null)

export async function homeSettled(page: Page, dataFigure: boolean, caps: Promise<unknown>) {
  if (dataFigure) {
    await expect(page.locator('[data-home-entry="data"]')).toBeVisible()
    await expect(page.locator('[data-home-narrative]')).toHaveCount(0)
    return
  }
  await caps
  await expect(page.locator('[data-home-entry]')).toHaveCount(0)
}

/** 打开首页并等换版落定（缺省按「数据出图开」；用例显式关了它就传 `dataFigure:false`） */
export async function gotoHome(page: Page, baseURL: string, dataFigure = true) {
  const caps = watchCapabilities(page)
  await page.goto(baseURL)
  await homeSettled(page, dataFigure, caps)
}
