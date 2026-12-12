import zh from '@/i18n/locales/zh-CN/dialogs.json'
import { describe, expect, it } from 'vitest'
import { hostErrorText, parseDisconnectAll, parseHostList } from '@/lib/hostConnect'

const errors: Record<string, string> = zh.settings.hosts.error

describe('hostConnect 技能', () => {
  it('列表里的 skill 字段被解析，认不出的当 missing', () => {
    const raw = JSON.stringify({
      ok: true,
      action: 'list',
      server: true,
      hosts: [
        { id: 'cursor', label: 'Cursor', installed: true, connected: true, skill: 'modified' },
        { id: 'zcode', label: 'ZCode', installed: false, connected: false, skill: 'weird' },
        { id: 'codex', label: 'Codex', installed: true, connected: true },
      ],
    })
    expect(parseHostList(raw).hosts.map((h) => h.skill)).toEqual(['modified', 'missing', 'missing'])
  })

  it('旧引擎没有 state 时按 installed / connected 推；经插件接入照实带出来', () => {
    const base = { label: 'x', skill: 'current' }
    const raw = JSON.stringify({
      ok: true,
      action: 'list',
      hosts: [
        { ...base, id: 'a', installed: true, connected: true },
        { ...base, id: 'b', installed: true, connected: false },
        { ...base, id: 'c', installed: false, connected: false },
        { ...base, id: 'd', installed: true, connected: false, state: 'needs_repair' },
        { ...base, id: 'e', installed: true, connected: true, via_plugin: true },
      ],
    })
    const hosts = parseHostList(raw).hosts
    expect(hosts.map((h) => h.state)).toEqual(['connected', 'available', 'not_installed', 'needs_repair', 'connected'])
    expect(hosts.map((h) => h.viaPlugin)).toEqual([undefined, undefined, undefined, undefined, true])
  })

  it('全部断开：只报没断开的那几家', () => {
    const raw = JSON.stringify({ ok: false, action: 'disconnect-all', hosts: [{ id: 'a', ok: true }, { id: 'b', ok: false }] })
    expect(parseDisconnectAll(raw)).toEqual(['b'])
    expect(() => parseDisconnectAll('{"action":"sync","hosts":[]}')).toThrow()
  })

  it('技能失败码有译文', () => {
    for (const c of ['skill_source_missing', 'skill_write_failed']) {
      expect(hostErrorText(c, 'Cursor')).not.toBe(hostErrorText('nope', 'Cursor'))
    }
  })

  it('界面上的每一句失败说明都没有路径、命令名与下划线码，也不剩没填上的占位', () => {
    for (const [c, text] of Object.entries(errors)) {
      const shown = hostErrorText(c, 'Cursor')
      expect(shown, c).not.toMatch(/\{\{|_|tavotto-cli|MCP/)
      expect(text, c).not.toContain('Tavotto') // 产品名只能插值
    }
  })
})
