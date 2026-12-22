// 壳自带的页面加载失败页 `src-tauri/shell/page-failed.html` 的行为测试（写法与 rescuePage.test.ts 相同：
// 页面不在前端构建里，这里取出它的脚本原文，对着假的 `__TAURI_INTERNALS__.invoke` 跑）。
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'

const HTML = readFileSync(resolve(process.cwd(), '../src-tauri/shell/page-failed.html'), 'utf-8')
const PARSED = new DOMParser().parseFromString(HTML, 'text/html')
const SCRIPT = PARSED.querySelector('script')!.textContent!
PARSED.querySelectorAll('script').forEach((el) => el.remove())
const BODY = PARSED.body.innerHTML

let calls: string[] = []
const internals = window as unknown as Record<string, unknown>

function openPage(query: string, invoke: () => Promise<unknown> = async () => null) {
  calls = []
  document.documentElement.innerHTML = '<head></head><body></body>'
  document.body.innerHTML = BODY
  window.history.replaceState({}, '', `/page-failed.html?${query}`)
  internals.__TAURI_INTERNALS__ = {
    invoke: (cmd: string) => {
      calls.push(cmd)
      return invoke()
    },
  }
  new Function(SCRIPT)()
}

const $ = (id: string) => document.getElementById(id) as HTMLButtonElement
const click = async (id: string) => {
  $(id).click()
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0))
}

afterEach(() => {
  delete internals.__TAURI_INTERNALS__
})

describe('page-failed.html', () => {
  // 文案是维护者批准的原文：改这里之前先重新确认
  it.each([
    ['zh-CN', 'load', '界面没有加载出来', '已自动重试一次，仍未成功。请重新加载。', '重新加载', null],
    ['zh-CN', 'again', '界面仍然没有加载出来', '重新启动 Tavotto 通常可以恢复。', '重新启动 Tavotto', '重新加载'],
    ['zh-CN', 'crash', '界面意外停止了', '重新加载后，可以恢复最近一次自动保存的内容。', '重新加载', null],
    ['en-US', 'load', 'The interface did not load', 'Tavotto tried again automatically without success. Please reload.', 'Reload', null],
    ['en-US', 'again', 'The interface still did not load', 'Restarting Tavotto usually fixes this.', 'Restart Tavotto', 'Reload'],
    ['en-US', 'crash', 'The interface stopped unexpectedly', 'After reloading, you can restore the most recent autosaved changes.', 'Reload', null],
  ])('%s %s 显示批准的文案与按钮，打开时不发命令', (lang, kind, title, body, primary, second) => {
    openPage(`kind=${kind}&lang=${lang}`)
    expect($('title').textContent).toBe(title)
    expect($('body').textContent).toBe(body)
    expect($('primary').textContent).toBe(primary)
    expect($('second').hidden).toBe(second === null)
    if (second) expect($('second').textContent).toBe(second)
    expect(document.querySelector('details')!.open).toBe(false)
    expect(calls).toEqual([])
  })

  it.each([
    ['load', 'primary', 'page_failed_reload', '正在重新加载…'],
    ['crash', 'primary', 'page_failed_reload', '正在重新加载…'],
    ['again', 'primary', 'page_failed_restart', '正在重新启动…'],
    ['again', 'second', 'page_failed_reload', '正在重新加载…'],
  ])('%s 的 %s 只发 %s，之后按钮置灰', async (kind, button, cmd, status) => {
    openPage(`kind=${kind}&lang=zh-CN`)
    await click(button)
    await click(button)
    expect(calls).toEqual([cmd])
    expect($('status').textContent).toBe(status)
    expect($('primary').disabled && $('second').disabled).toBe(true)
  })

  it('壳拒绝时按钮恢复可点', async () => {
    openPage('kind=again&lang=en-US', () => Promise.reject('not_available'))
    await click('primary')
    expect($('primary').disabled || $('second').disabled).toBe(false)
    expect($('status').textContent).toBe('')
  })

  it('技术详情只认闭集错误代码，日志路径按文本显示', () => {
    openPage('kind=again&code=page_process_gone&log=C%3A%5C%3Cb%3Ex&lang=zh-CN')
    expect($('code').textContent).toBe('page_process_gone')
    expect($('log').textContent).toBe('C:\\<b>x')
    openPage('kind=crash&code=anything&lang=zh-CN')
    expect($('code').textContent).toBe('page_process_gone')
    openPage('kind=nope&code=anything&lang=ja')
    expect($('code').textContent).toBe('page_load_failed')
    expect($('title').textContent).toBe('The interface did not load')
  })
})
