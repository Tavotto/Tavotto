import { defineConfig as playwrightConfig, type PlaywrightTestConfig } from '@playwright/test'

// GitHub Actions 和 Windows Lab 都提供 CI=true。本地的 CI=false / CI=0 不能启用 WebKit。
export const inCI = process.env.CI === 'true' || process.env.CI === '1'

/** 普通测试和性能测试共用。收集用例之前限定本机项目，显式点错项目时也不会启动浏览器。 */
export function defineConfig(config: PlaywrightTestConfig) {
  if (inCI) return playwrightConfig(config)

  const projects = config.projects?.filter(project => project.name === 'chromium')
  if (projects?.length !== 1) throw new Error('Expected one local Chromium project')
  return playwrightConfig({ ...config, projects })
}
