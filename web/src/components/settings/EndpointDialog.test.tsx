/**
 * 「为 X 添加模型服务」对话框（审计 T45）。
 *
 * 盯着四条：① 新建时先选预设，第二步只剩名称 + 密钥；② 模型是一串条目、
 * 第一个是默认；③ 必填只有名称，缺了指出**是哪一格**；④ 隐私说明不虚构安全
 * 保证——特别是权限那句，Windows 上后端根本不做，文案不能说成已经收好了。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { i18n, t } from '@/i18n'
import { EndpointDialog } from './EndpointDialog'
import { fetchAiEndpointModels, type AiEndpoint, type AiEndpointPreset } from '@/lib/api'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  fetchAiEndpointModels: vi.fn(),
}))
const fetchModelsMock = vi.mocked(fetchAiEndpointModels)

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as never

const ag = (key: string, v?: Record<string, unknown>) =>
  t(`settings.agents.${key}`, { ns: 'dialogs', ...(v ?? {}) })

const PRESETS: AiEndpointPreset[] = [
  {
    id: 'glm',
    label: 'GLM',
    agent: 'codex',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    models: ['glm-4.6', 'glm-4.5-air'],
    wire_api: 'responses',
  },
  { id: 'kimi', label: 'Kimi', agent: 'codex', base_url: 'https://api.moonshot.cn/v1', models: [] },
]

const EXISTING: AiEndpoint = {
  id: 'e1',
  label: '我的网关',
  agent: 'codex',
  base_url: 'https://gw.example/v1',
  models: ['a-model', 'b-model'],
  default_model: 'a-model',
  wire_api: 'responses',
  has_key: true,
  key_hint: '…7f2a',
  incompatible: null,
  migratable: null,
}

let host: HTMLDivElement
let root: Root
const onSave = vi.fn()
const onClose = vi.fn()

const text = () => document.body.textContent ?? ''
const buttons = () => [...document.body.querySelectorAll('button')] as HTMLButtonElement[]
const byText = (label: string) => buttons().find((b) => b.textContent?.trim() === label)
const byAria = (label: string) =>
  document.body.querySelector<HTMLElement>(`[aria-label="${label}"]`)
const input = (label: string) => byAria(label) as HTMLInputElement
const step = () => document.body.querySelector('[data-endpoint-step]')?.getAttribute('data-endpoint-step')

async function mount(over: Partial<Parameters<typeof EndpointDialog>[0]> = {}) {
  await act(async () => {
    root.render(
      <EndpointDialog
        agent="codex"
        agentLabel="Codex"
        wireApi
        existing={null}
        presets={PRESETS}
        onClose={onClose}
        onSave={onSave}
        {...over}
      />,
    )
  })
}

/** Radix 的下拉，选项在 portal 里，要先点开 */
const openSelect = async (ariaLabel: string) => {
  const trigger = document.body.querySelector<HTMLElement>(
    `[role="combobox"][aria-label="${ariaLabel}"]`,
  )!
  expect(trigger, `下拉不见了：${ariaLabel}`).toBeTruthy()
  await act(async () => trigger.click())
  return [...document.body.querySelectorAll('[role="option"]')] as HTMLElement[]
}

const type = async (label: string, value: string) => {
  const el = input(label)
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  onSave.mockReset()
  onClose.mockReset()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  if (i18n.language !== 'zh-CN') await i18n.changeLanguage('zh-CN')
})

describe('先选预设，再只填所需的（审计 T45）', () => {
  it('新建时第一步只有预设选择：没有地址 / 密钥 / 协议，也没有保存', async () => {
    await mount()
    expect(step()).toBe('preset')
    expect(byAria(ag('endpoint.apiKey'))).toBeNull()
    expect(byAria(ag('endpoint.baseUrl'))).toBeNull()
    expect(byText(t('actions.save', { ns: 'common' }))).toBeUndefined()
  })

  it('选一个预设：地址 / 模型 / 协议由它填好，第二步只剩名称与密钥', async () => {
    await mount()
    const options = await openSelect(ag('endpoint.presetAria'))
    expect(options.map((o) => o.textContent?.trim())).toEqual(['GLM', 'Kimi'])
    await act(async () => options[0].click())

    expect(step()).toBe('form')
    expect(input(ag('endpoint.name')).value).toBe('GLM')
    expect(byAria(ag('endpoint.apiKey'))).toBeTruthy()
    // 预设填好的三项折起来，但内容确实是那份预设的
    expect(text()).toContain(ag('endpoint.presetFilled'))
    expect(input(ag('endpoint.baseUrl')).value).toBe('https://open.bigmodel.cn/api/paas/v4')
    expect([...document.body.querySelectorAll('[data-model-list] > span')].map((s) =>
      s.textContent?.replace(ag('endpoint.modelDefault'), '').trim(),
    )).toEqual(['glm-4.6', 'glm-4.5-air'])
  })

  it('没有合适的预设时可以手动填写，那时字段一起摊开、不折叠', async () => {
    await mount()
    await act(async () => byText(ag('endpoint.manual'))!.click())
    expect(step()).toBe('form')
    expect(text()).not.toContain(ag('endpoint.presetFilled'))
    expect(byAria(ag('endpoint.baseUrl'))).toBeTruthy()
    expect(input(ag('endpoint.name')).value).toBe('')
  })

  it('一条预设都没有时不摆一个只有占位文案的下拉，直接进表单', async () => {
    await mount({ presets: [] })
    expect(step()).toBe('form')
    expect(document.body.querySelector(`[aria-label="${ag('endpoint.presetAria')}"]`)).toBeNull()
  })

  it('编辑已有的接口直接进第二步，模型是它自己那几条', async () => {
    await mount({ existing: EXISTING })
    expect(step()).toBe('form')
    expect(input(ag('endpoint.name')).value).toBe('我的网关')
    expect(text()).toContain('a-model')
    expect(text()).toContain('b-model')
    // 密钥只写不读：留空即保留，占位文案说清这件事
    expect(input(ag('endpoint.apiKey')).placeholder).toContain('…7f2a')
  })
})

describe('Codex 只认 Responses 协议：界面不再让选协议', () => {
  it('编辑 codex 接口时没有协议选择器，保存固定带 responses', async () => {
    await mount({ existing: EXISTING })
    expect(document.body.querySelector('[role="combobox"]')).toBeNull()
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    expect(onSave).toHaveBeenCalledTimes(1)
    expect(onSave.mock.calls[0][0].wire_api).toBe('responses')
  })

  it('Claude 接口保存时不带 wire_api', async () => {
    await mount({ agent: 'claude', wireApi: false, existing: { ...EXISTING, agent: 'claude' } })
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    expect(onSave.mock.calls[0][0].wire_api).toBeUndefined()
  })
})

describe('模型是一串条目，不是一行逗号分隔的字符串', () => {
  it('回车加一条，且不提交对话框；第一个标着「默认」', async () => {
    await mount({ presets: [] })
    // **名字先填上**：空着的话必填校验会先挡下 submit，「没有提交」这条断言
    // 就成了恒真——它证明不了回车没顺手提交（审计 T45 的用例自查）
    await type(ag('endpoint.name'), '我的网关')
    await type(ag('endpoint.modelDraftAria'), 'first-model')
    await act(async () => {
      input(ag('endpoint.modelDraftAria')).dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
    })
    expect(onSave).not.toHaveBeenCalled()
    const chips = [...document.body.querySelectorAll('[data-model-list] > span')]
    expect(chips).toHaveLength(1)
    expect(chips[0].textContent).toContain(ag('endpoint.modelDefault'))
    expect(input(ag('endpoint.modelDraftAria')).value).toBe('')
  })

  it('可以逐条移除；移除之后保存出去的就是剩下的那几条', async () => {
    await mount({ existing: EXISTING })
    await act(async () => byAria(ag('endpoint.modelRemove', { name: 'a-model' }))!.click())
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ models: ['b-model'] }))
  })

  it('「添加」一直摆着：没打字时置灰，打了字可点（来信 TVM-3W7D：以前打了字才冒出来，很多人看不见）', async () => {
    await mount({ presets: [] })
    // 单例控件先核「恰好一颗」再操作（web/AGENTS.md、错题本 M-10）：多渲染一颗时不能悄悄取第一颗过关
    const add = () => {
      const all = document.body.querySelectorAll<HTMLButtonElement>('[data-endpoint-model-add]')
      expect(all).toHaveLength(1)
      return all[0]
    }
    // 框右端一整截是按钮，不是套在输入区里的小钮（2026-12-16 用户）
    expect(add().closest('[data-model-list]')).toBeNull()
    expect(add().className).toContain('border-l')
    expect(add().disabled).toBe(true)
    await type(ag('endpoint.modelDraftAria'), 'llama3:8b')
    expect(add().disabled).toBe(false)
    await act(async () => add().click())
    expect(document.body.querySelectorAll('[data-model-list] > span')).toHaveLength(1)
    expect(add().disabled).toBe(true)
  })

  it('打了型号名没按回车也没点添加就保存：一并保存，不静默丢掉', async () => {
    await mount({ presets: [] })
    await type(ag('endpoint.name'), 'Ollama')
    await type(ag('endpoint.modelDraftAria'), 'llama3:8b')
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ models: ['llama3:8b'] }))
  })

  it('重复的模型名不会加进去两遍', async () => {
    await mount({ existing: EXISTING })
    await type(ag('endpoint.modelDraftAria'), 'a-model')
    await act(async () => byText(ag('endpoint.modelAdd'))!.click())
    expect(document.body.querySelectorAll('[data-model-list] > span')).toHaveLength(2)
  })
})

describe('必填与错误定位', () => {
  it('必填只有名称一项，并且标了出来', async () => {
    await mount({ presets: [] })
    const nameRow = input(ag('endpoint.name')).closest('label')!
    expect(nameRow.textContent).toContain(ag('endpoint.requiredAria'))
    // 地址不是必填：留空的语义是「用这个 CLI 自己的登录态」
    const urlRow = input(ag('endpoint.baseUrl')).closest('label')!
    expect(urlRow.textContent).not.toContain(ag('endpoint.requiredAria'))
  })

  it('名字空着点保存：指出是哪一格，不发保存', async () => {
    await mount({ presets: [] })
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    expect(onSave).not.toHaveBeenCalled()
    const alert = document.body.querySelector('[role="alert"]')!
    expect(alert.textContent).toBe(ag('endpoint.nameRequired'))
    expect(input(ag('endpoint.name')).getAttribute('aria-invalid')).toBe('true')
  })

  it('填上名字之后错误消失，保存真的发出去', async () => {
    await mount({ presets: [] })
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    await type(ag('endpoint.name'), '  我的网关  ')
    expect(document.body.querySelector('[role="alert"]')).toBeNull()
    await act(async () => byText(t('actions.save', { ns: 'common' }))!.click())
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ label: '我的网关', agent: 'codex' }))
  })
})

describe('标题与折叠头', () => {
  it('没有宿主名（兼容端点入口）时标题不留空名字', async () => {
    await mount({ presets: [], agentLabel: '' })
    const title = document.body.querySelector('[role="dialog"] h2, [role="dialog"] [id]')?.textContent ?? ''
    expect(text()).toContain(ag('endpoint.addTitleGeneric'))
    expect(text()).not.toMatch(/为\s{2,}添加|for\s{2,}/)
    expect(title).not.toBe('')
  })

  it('折叠头只有 Summary 自带的那一个箭头', async () => {
    await mount({ presets: [] })
    for (const summary of document.body.querySelectorAll('summary')) {
      expect(summary.querySelectorAll('svg').length, summary.textContent ?? '').toBe(1)
    }
  })
})

describe('隐私说明说的是核过的事实（审计 T45）', () => {
  it('首屏一句短话，细节展开才有', async () => {
    await mount({ presets: [] })
    expect(text()).toContain(ag('endpoint.keyNote'))
    expect(text()).toContain(ag('endpoint.keyNoteMore'))
  })

  it('不承诺 Windows 上有权限保护——后端在那儿根本不做这一步', async () => {
    await mount({ presets: [] })
    const perms = ag('endpoint.keyNotePerms')
    expect(perms).toContain('Windows')
    // 「已经收好了」这种既成事实的说法不许出现：`_harden()` 是保存时才跑的
    expect(ag('endpoint.keyNote')).not.toContain('权限')
    await i18n.changeLanguage('en-US')
    expect(ag('endpoint.keyNotePerms')).toContain('Windows')
  })
})

describe('厂商目录：分组、申请 Key 链接、从服务商获取型号', () => {
  const CATALOG: AiEndpointPreset[] = [
    {
      id: 'deepseek',
      label: 'DeepSeek',
      label_key: 'vendor.deepseek',
      region: 'cn',
      agent: 'claude',
      base_url: 'https://api.deepseek.com/anthropic',
      key_url: 'https://platform.deepseek.com/api_keys',
      models: ['deepseek-v4-pro'],
    },
    {
      id: 'kimi-code',
      label: 'Kimi Code',
      label_key: 'vendor.kimiCode',
      region: 'cn',
      agent: 'claude',
      base_url: 'https://api.kimi.com/coding/',
      key_url: 'https://www.kimi.com/code/console',
      key_hint_key: 'vendorKey.kimiCode',
      models: [],
    },
    {
      id: 'zai',
      label: 'Z.AI',
      label_key: 'vendor.zai',
      region: 'global',
      agent: 'claude',
      base_url: 'https://api.z.ai/api/anthropic',
      key_url: 'https://z.ai/manage-apikey/apikey-list',
      models: [],
    },
    {
      id: 'custom-claude',
      label: 'Custom',
      label_key: 'vendor.customClaude',
      region: 'custom',
      agent: 'claude',
      base_url: '',
      key_url: '',
      models: [],
    },
  ]
  const mountCatalog = (over: Partial<Parameters<typeof EndpointDialog>[0]> = {}) =>
    mount({ agent: 'claude', agentLabel: 'Claude Code', wireApi: false, presets: CATALOG, ...over })
  const pick = async (idx: number) => {
    const options = await openSelect(ag('endpoint.presetAria'))
    await act(async () => options[idx].click())
  }
  const modelChips = () =>
    [...document.body.querySelectorAll('[data-model-list] > span')].map((e) =>
      e.textContent?.replace(ag('endpoint.modelDefault'), '').trim(),
    )

  beforeEach(() => fetchModelsMock.mockReset())

  it('预设下拉按「国内 / 海外 / 其他」分组，名字走 i18n 键', async () => {
    await mountCatalog()
    const options = await openSelect(ag('endpoint.presetAria'))
    expect(options.map((o) => o.textContent?.trim())).toEqual([
      ag('vendor.deepseek'),
      ag('vendor.kimiCode'),
      ag('vendor.zai'),
      ag('vendor.customClaude'),
    ])
    const labels = [...document.body.querySelectorAll('[role="group"] > [id], [role="group"]')].map(
      (g) => g.getAttribute('aria-labelledby'),
    )
    expect(labels.filter(Boolean)).toHaveLength(3)
    for (const title of [ag('endpoint.regionCn'), ag('endpoint.regionGlobal'), ag('endpoint.regionCustom')]) {
      expect(document.body.textContent).toContain(title)
    }
    // 国内组的标题排在海外组之前
    const body = document.body.textContent ?? ''
    expect(body.indexOf(ag('endpoint.regionCn'))).toBeLessThan(body.indexOf(ag('endpoint.regionGlobal')))
  })

  it('选中后显示「去申请 Key」外链与 key 提示；没有 key_url 的预设不显示', async () => {
    await mountCatalog()
    await pick(1)
    const link = document.body.querySelector<HTMLAnchorElement>('[data-key-link]')!
    expect(link.href).toBe('https://www.kimi.com/code/console')
    expect(link.target).toBe('_blank')
    expect(link.rel).toContain('noreferrer')
    expect(link.textContent).toContain(ag('endpoint.getKey'))
    expect(document.body.querySelector('[data-key-hint]')?.textContent).toBe(ag('vendorKey.kimiCode'))
    expect(input(ag('endpoint.name')).value).toBe(ag('vendor.kimiCode'))

    // 换成没有 key_url 的「自定义」：链接和提示都不在
    await act(async () => root.unmount())
    root = createRoot(host)
    await mountCatalog()
    await pick(3)
    expect(document.body.querySelector('[data-key-link]')).toBeNull()
    expect(document.body.querySelector('[data-key-hint]')).toBeNull()
  })

  it('「从服务商获取」：取到的型号点一下加入列表，已有的不重复列出', async () => {
    fetchModelsMock.mockResolvedValue({ models: ['deepseek-v4-pro', 'm-new'], source: 'live', reason: null })
    await mountCatalog()
    await pick(0)
    await type(ag('endpoint.apiKey'), 'sk-typed')
    // 预设折叠区里的按钮要先展开才在 DOM 里可见——折叠的 details 内容仍在 DOM 里，直接点
    await act(async () => byText(ag('endpoint.fetchModels'))!.click())

    expect(fetchModelsMock).toHaveBeenCalledWith(
      expect.objectContaining({ base_url: 'https://api.deepseek.com/anthropic', api_key: 'sk-typed' }),
    )
    const fetchedBox = document.body.querySelector('[data-model-fetched]')!
    const chips = [...fetchedBox.querySelectorAll('button')]
    expect(chips.map((c) => c.textContent)).toEqual(['m-new']) // deepseek-v4-pro 已在列表里
    await act(async () => chips[0].click())
    expect(modelChips()).toEqual(['deepseek-v4-pro', 'm-new'])
    expect(document.body.querySelector('[data-model-fetched]')).toBeNull()
  })

  it('没取到时只说一句原因，已有型号一个不动', async () => {
    fetchModelsMock.mockResolvedValue({ models: [], source: 'none', reason: 'unauthorized' })
    await mountCatalog()
    await pick(0)
    await act(async () => byText(ag('endpoint.fetchModels'))!.click())
    expect(document.body.querySelector('[role="status"]')?.textContent).toBe(ag('endpoint.fetchReason.unauthorized'))
    expect(modelChips()).toEqual(['deepseek-v4-pro'])

    // 请求本身失败（后端没应）也只是一句话，不抛
    // 后端回了个看不懂的形状（老后端 / 被代理改写）：同样只是一句话，不抛
    fetchModelsMock.mockResolvedValue({} as never)
    await act(async () => byText(ag('endpoint.fetchModels'))!.click())
    expect(document.body.querySelector('[role="status"]')?.textContent).toBe(ag('endpoint.fetchReason.network'))
  })

  it('后端说地址改了要重填密钥 / 明文 http：各显示对应一句', async () => {
    await mountCatalog()
    await pick(0)
    for (const reason of ['key_origin_mismatch', 'insecure_url'] as const) {
      fetchModelsMock.mockResolvedValue({ models: [], source: 'none', reason })
      await act(async () => byText(ag('endpoint.fetchModels'))!.click())
      expect(document.body.querySelector('[role="status"]')?.textContent).toBe(
        ag(`endpoint.fetchReason.${reason}`),
      )
    }
  })

  it('没有接口地址时按钮是灰的；编辑已存接口时带上 id，让后端补密钥', async () => {
    await mountCatalog({ presets: [] })
    expect(byText(ag('endpoint.fetchModels'))!.disabled).toBe(true)

    await act(async () => root.unmount())
    root = createRoot(host)
    fetchModelsMock.mockResolvedValue({ models: [], source: 'none', reason: 'no_key' })
    await mountCatalog({ presets: [], existing: { ...EXISTING, agent: 'claude' } })
    await act(async () => byText(ag('endpoint.fetchModels'))!.click())
    expect(fetchModelsMock).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'e1', base_url: 'https://gw.example/v1', api_key: undefined }),
    )
  })
})

describe('明文 http 地址的提示', () => {
  it('地址是 http:// 时地址框下一句提醒；https 或留空不显示', async () => {
    await mount({ presets: [] })
    const note = () => document.body.querySelector('[data-endpoint-insecure]')
    expect(note()).toBeNull()
    await type(ag('endpoint.baseUrl'), 'http://192.168.1.20:8000/v1')
    expect(note()?.textContent).toBe(t('settings.agents.endpoint.insecureLan', { ns: 'dialogs' }))
    await type(ag('endpoint.baseUrl'), 'https://api.example.com/v1')
    expect(note()).toBeNull()
  })
})
