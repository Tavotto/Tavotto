import type { Frame, Page, Request, Response } from '@playwright/test'

/**
 * 等「`navigate` 打开的新文档」发出的那个请求的响应。
 *
 * 只配 `waitForResponse` 不够：监听挂上到导航提交之间，旧页面还在发请求（⌘S 之后它自己就会读一次归档图），
 * 认到那一个，导航一走响应体就没了（`Network.getResponseBody: No resource with given identifier`）。
 * 这里只认主框架导航请求发出、且新文档提交（`framenavigated`）**之后**发出的请求。
 */
export async function responseAfterNavigation(
  page: Page, match: (request: Request) => boolean, navigate: () => Promise<unknown>, timeout = 60_000,
): Promise<Response> {
  let navigating = false
  let committed = false
  const fresh = new Set<Request>()
  const onRequest = (request: Request) => {
    if (committed) fresh.add(request)
    else if (request.isNavigationRequest() && request.frame() === page.mainFrame()) navigating = true
  }
  const onNavigated = (frame: Frame) => {
    if (navigating && frame === page.mainFrame()) committed = true
  }
  page.on('request', onRequest)
  page.on('framenavigated', onNavigated)
  try {
    const [response] = await Promise.all([
      page.waitForResponse(r => fresh.has(r.request()) && match(r.request()), { timeout }),
      navigate(),
    ])
    return response
  } finally {
    page.off('request', onRequest)
    page.off('framenavigated', onNavigated)
  }
}
