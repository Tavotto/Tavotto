/**
 * 舞台消息协议（`protocol.ts`）：收消息先验来源（同源 + 预期的那一扇窗）再验形状，形状不对的整条丢掉。
 * 判据的主语：`commandFrom` / `messageFrom` 对**一条 MessageEvent**（来源、源、数据）的取舍。
 */
import { describe, expect, it } from 'vitest'
import { SUPPORTED_LOCALES } from '@/i18n/locale'
import { commandFrom, IDLE_COMMAND, isStageCommand, isStageMessage, messageFrom, STAGE_LOCALES, STAGE_PROGRESS, STAGE_RECTS, STAGE_SETTLED } from './protocol'

const ORIGIN = 'http://127.0.0.1:5089'
const parent = {} as Window
const frame = {} as Window
const ev = (data: unknown, source: unknown, origin = ORIGIN) => ({ data, source, origin }) as unknown as MessageEvent

describe('外层 → 舞台：StageCommand', () => {
  it('同源、来自上级窗口、形状对才收', () => {
    expect(commandFrom(ev(IDLE_COMMAND, parent), ORIGIN, parent)).toEqual(IDLE_COMMAND)
    expect(commandFrom(ev(IDLE_COMMAND, parent, 'http://evil.example'), ORIGIN, parent)).toBeNull()
    expect(commandFrom(ev(IDLE_COMMAND, frame), ORIGIN, parent)).toBeNull()
  })

  it.each([
    ['未知时刻', { moment: 'Z' }],
    ['未知模板', { live: '../tutorial' }],
    ['未知指示目标', { target: 'everything' }],
    ['类型不对', { reset: '1' }],
    ['缺字段', { prefetch: undefined }],
    ['缺语言', { locale: undefined }],
    ['不支持的语言', { locale: 'ja-JP' }],
    ['语言写法不规范', { locale: 'en' }],
  ])('%s：整条丢掉', (_name, patch) => {
    expect(isStageCommand({ ...IDLE_COMMAND, ...patch })).toBe(false)
  })
})

describe('StageCommand.locale', () => {
  it('闭集与 i18n 支持的语言同一份（两边各写一份，这里核一致）', () => {
    expect([...STAGE_LOCALES]).toEqual([...SUPPORTED_LOCALES])
  })
  it.each(STAGE_LOCALES)('%s：收', (locale) => {
    expect(isStageCommand({ ...IDLE_COMMAND, locale })).toBe(true)
  })
})

describe('舞台 → 外层', () => {
  const progress = {
    type: STAGE_PROGRESS,
    tool: 'select',
    texts: [],
    live: 'ready',
    render: null,
    selected: [],
    issues: [],
    ylabel: null,
    legendMoved: false,
    suggest: 'idle',
    example: null,
    applied: false,
    exported: false,
    demo: 'idle',
    elementEdit: false,
    checked: true,
  }

  it('只收自己那一扇 iframe 发来的、同源的', () => {
    expect(messageFrom(ev(progress, frame), frame, ORIGIN)).toEqual(progress)
    expect(messageFrom(ev(progress, parent), frame, ORIGIN)).toBeNull()
    expect(messageFrom(ev(progress, frame, 'http://evil.example'), frame, ORIGIN)).toBeNull()
    expect(messageFrom(ev(progress, frame), null, ORIGIN)).toBeNull()
  })

  it('形状校验：未知种类、坏矩形、坏时刻、坏进展一律丢', () => {
    expect(isStageMessage({ type: 'tavotto-stage-ready' })).toBe(true)
    expect(isStageMessage({ type: STAGE_SETTLED, moment: 'J' })).toBe(true)
    expect(isStageMessage({ type: STAGE_SETTLED, moment: 'K' })).toBe(false)
    expect(isStageMessage({ type: STAGE_RECTS, rects: { dialog: { x: 1, y: 2, w: 3, h: 4 } } })).toBe(true)
    expect(isStageMessage({ type: STAGE_RECTS, rects: { dialog: { x: 1, y: 2, w: 3 } } })).toBe(false)
    expect(isStageMessage({ type: STAGE_RECTS, rects: { anything: { x: 1, y: 2, w: 3, h: 4 } } })).toBe(false)
    expect(isStageMessage({ ...progress, demo: 'dancing' })).toBe(false)
    expect(isStageMessage({ ...progress, suggest: undefined })).toBe(false)
    // 示例 id：已知的 id 或 null；缺了、不认识的 id、界面文字都整条丢
    expect(isStageMessage({ ...progress, example: 'ticks' })).toBe(true)
    expect(isStageMessage({ ...progress, example: undefined })).toBe(false)
    expect(isStageMessage({ ...progress, example: 'other' })).toBe(false)
    expect(isStageMessage({ ...progress, example: 3 })).toBe(false)
    expect(isStageMessage({ type: 'tavotto-stage-hack' })).toBe(false)
    expect(isStageMessage(null)).toBe(false)
  })
})

describe('舞台一开始的语言（iframe 地址里的 locale）', () => {
  it('认得的语言照用；没给、不认识的回缺省（不读存储里的偏好）', async () => {
    const { initialLocaleOf } = await import('./protocol')
    expect(initialLocaleOf('?stage=1&locale=en-US')).toBe('en-US')
    expect(initialLocaleOf('?stage=1&locale=zh-CN')).toBe('zh-CN')
    expect(initialLocaleOf('?stage=1')).toBe(IDLE_COMMAND.locale)
    expect(initialLocaleOf('?stage=1&locale=fr')).toBe(IDLE_COMMAND.locale)
  })
})
