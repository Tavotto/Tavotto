import { expect, type Page } from '@playwright/test'

/**
 * 等导出结果出现在对话框里。全部成功时对话框会自己收起、画布底部给一条回执（「已导出 N 个文件 · 查看文件 · 再次导出」）：
 * 浏览器版没有文件管理器，「查看文件」就是重新打开对话框看结果；有失败 / 警告时对话框一直开着，结果块已在。
 */
export async function showExportResult(page: Page, timeout = 120_000): Promise<void> {
  const result = page.locator('[data-export-result]')
  const receipt = page.locator('[data-toast-layout="pill"][data-status-tone="done"] [data-toast-action]')
  await expect(result.or(receipt).first()).toBeVisible({ timeout })
  if (!(await result.isVisible())) await receipt.click()
  await expect(result).toBeVisible()
}
