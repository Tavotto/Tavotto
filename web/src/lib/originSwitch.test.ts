import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { formatMessage } from '@/i18n'
import { intakeKindOf, planIntake, reportProblems } from './canvasFileIntake'
import { CURRENT } from './featureAnnouncement'
import { loadOriginSwitch, originEnabled, useOriginSwitch } from './originSwitch'
import { useUiStore } from '@/store/uiStore'

const answer = (body: unknown, status = 200) =>
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })))

const file = (name: string) => new File([new Uint8Array([1])], name)

describe('打开 Origin 工程的开关', () => {
  beforeEach(() => useOriginSwitch.setState({ on: false }))
  afterEach(() => vi.unstubAllGlobals())

  it('按后端的回答办；没问到时保持原样', async () => {
    answer({ origin_projects: true })
    await loadOriginSwitch()
    expect(originEnabled()).toBe(true)
    answer({}, 503)
    await loadOriginSwitch()
    expect(originEnabled()).toBe(true)
    answer({ script_backed_figure: true })
    await loadOriginSwitch()
    expect(originEnabled()).toBe(false)
  })

  it('关着时 .opju 与 .opj 都是不认识的文件，提示与别的未知文件同一句', () => {
    expect(intakeKindOf(file('a.opju'))).toBe('other')
    const say = (name: string) => {
      reportProblems(planIntake([file(name)]).unsupported)
      return formatMessage(useUiStore.getState().status)
    }
    for (const name of ['a.opju', 'a.opj']) expect(say(name)).toBe(say('a.xyz').replace('a.xyz', name))
  })

  it('关着时「新功能」卡不介绍它，也不记成看过', () => {
    const page = CURRENT.find((a) => a.id === 'origin')!
    expect(page.available()).toBe(false)
    useOriginSwitch.setState({ on: true })
    expect(page.available()).toBe(true)
  })
})
