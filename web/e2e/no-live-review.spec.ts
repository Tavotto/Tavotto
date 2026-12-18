import { expect, test } from './fixtures'

// e2e 起的应用不许连线上审阅服务：每查一次额度都会叫醒线上数据库并计费。
// 判据：入口照常开着（不是靠关掉功能躲过去），而两条线路的额度都取不到——连上生产会回一个数字，这条就红。
test('默认夹具：审阅入口开着，但两条线路都连不到线上', async ({ app, request }) => {
  const a = await app()
  const cap = await request.get(`${a.baseURL}/api/review/capability`)
  expect((await cap.json()).enabled).toBe(true)
  for (const line of ['cn', 'global']) {
    const r = await request.get(`${a.baseURL}/api/review/quota?line=${line}`)
    expect(r.status()).toBe(200)
    expect((await r.json()).new_left, line).toBeNull()
  }
})
