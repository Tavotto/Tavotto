import { afterEach, expect, it, vi } from 'vitest'

// 读取两个真实入口的项目清单，不启动浏览器，也不依赖本机装过哪些浏览器。
async function projects(ci: string | undefined) {
  vi.stubEnv('CI', ci)
  vi.resetModules()
  const regular = (await import('../../playwright.config')).default
  const perf = (await import('../../playwright.perf.config')).default
  return [regular, perf].map(config => config.projects?.map(p => [
    p.name, p.use?.browserName ?? p.use?.defaultBrowserType,
  ]))
}

afterEach(() => {
  vi.unstubAllEnvs()
  vi.resetModules()
})

const chromium = ['chromium', 'chromium']
const webkit = ['webkit', 'webkit']

it.each([undefined, '', 'false', '0'])('本机 CI=%s 时普通和性能测试都只运行 Chromium', async ci => {
  expect(await projects(ci)).toEqual([[chromium], [chromium]])
})

it.each(['true', '1'])('CI=%s 仍能分片运行 WebKit 和英文项目', async ci => {
  expect(await projects(ci)).toEqual([
    [chromium, webkit, ['chromium-en', 'chromium']],
    [chromium, webkit],
  ])
})
