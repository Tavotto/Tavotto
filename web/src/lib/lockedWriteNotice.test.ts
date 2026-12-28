import { beforeEach, describe, expect, it, vi } from 'vitest'

import { formatMessage, i18n } from '@/i18n'
import { noticeFailedWrites, noticeKeptAside, noticeLockedWrites, resetLockedWriteNotices } from '@/lib/lockedWriteNotice'

const deps = () => ({ ui: { setStatus: vi.fn(), clearStatusOwnedBy: vi.fn() } })
const text = (d: ReturnType<typeof deps>, i = 0) => formatMessage(d.ui.setStatus.mock.calls[i][0])

beforeEach(() => resetLockedWriteNotices())

describe('写已有文件被拒的提醒胶囊（ADR 0127 修订 2026-11-28）', () => {
  it('一句话点名文件名（不带路径前缀）；info 胶囊、没有按钮、常驻', async () => {
    await i18n.changeLanguage('zh-CN')
    const d = deps()
    noticeLockedWrites('o', ['data/plotted.csv'], d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(1)
    expect(text(d)).toContain('plotted.csv')
    expect(text(d)).not.toContain('data/')
    expect(d.ui.setStatus.mock.calls[0][1]).toBe('info')
    expect(d.ui.setStatus.mock.calls[0][2]).toEqual({ owner: 'o', sticky: true })
  })

  it('多个文件：点名第一个并给总数；英文同样', async () => {
    await i18n.changeLanguage('en-US')
    const d = deps()
    noticeLockedWrites('o', ['a.csv', 'b.csv', 'c.csv'], d)
    expect(text(d)).toContain('a.csv')
    expect(text(d)).toContain('3 files')
    await i18n.changeLanguage('zh-CN')
  })

  it('同一组文件反复渲染只提醒一次；换了文件再提醒', () => {
    const d = deps()
    noticeLockedWrites('o', ['a.csv'], d)
    noticeLockedWrites('o', ['a.csv'], d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(1)
    noticeLockedWrites('o', ['b.csv'], d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(2)
  })

  it('之后的回包不再带它：撤掉提醒；再被拒时重新提醒', () => {
    const d = deps()
    noticeLockedWrites('o', ['a.csv'], d)
    noticeLockedWrites('o', undefined, d)
    expect(d.ui.clearStatusOwnedBy).toHaveBeenCalledWith('o')
    noticeLockedWrites('o', ['a.csv'], d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(2)
  })

  it('从没提醒过的面板没有 locked_writes：什么都不做', () => {
    const d = deps()
    noticeLockedWrites('o', [], d)
    expect(d.ui.setStatus).not.toHaveBeenCalled()
    expect(d.ui.clearStatusOwnedBy).not.toHaveBeenCalled()
  })
})

describe('脚本与用户同时改了一个文件（ADR 0255）', () => {
  it('说清保留了哪份、脚本那份在哪；只提醒一次，下次没有就撤掉', async () => {
    await i18n.changeLanguage('zh-CN')
    const d = deps()
    const kept = [{ file: 'out/fit_results.csv', saved_as: 'out/fit_results_script.csv' }]
    noticeKeptAside('o', kept, d)
    noticeKeptAside('o', kept, d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(1)
    expect(text(d)).toBe('已保留你对 fit_results.csv 的修改，脚本结果另存为 fit_results_script.csv')
    noticeKeptAside('o', undefined, d)
    expect(d.ui.clearStatusOwnedBy).toHaveBeenCalledWith('o')
  })

  it('多个文件给总数；长文件名中间省略，两个名字仍分得清', async () => {
    await i18n.changeLanguage('zh-CN')
    const d = deps()
    const stem = 'temperature_dependent_photoluminescence_results_2026'
    noticeKeptAside('o', [{ file: `${stem}.csv`, saved_as: `${stem}_script.csv` }], d)
    expect(text(d)).toMatch(/对 temp\S*…\S*2026\.csv 的/)
    expect(text(d)).toMatch(/temp\S*…\S*_script\.csv$/)
    noticeKeptAside('o', [{ file: 'a.csv', saved_as: 'a_script.csv' }, { file: 'b.csv', saved_as: 'b_script.csv' }], d)
    expect(text(d, 1)).toContain('a.csv 等 2 个文件')
  })
})

describe('该放文件夹的地方有用户的同名文件（ADR 0255）', () => {
  it('不说「你的修改」：点名那个文件和另存的文件夹；与同时改动各说各的', async () => {
    await i18n.changeLanguage('zh-CN')
    const d = deps()
    const moved = [
      { file: 'out/results/a.csv', saved_as: 'out/results_script/a.csv' },
      { file: 'out/results/b.csv', saved_as: 'out/results_script/b_script.csv' },
    ]
    noticeKeptAside('o', moved, d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(1)
    expect(text(d)).toBe('已有同名文件 results，脚本结果另存到 results_script 文件夹')
    noticeKeptAside('o', [...moved, { file: 'out/fit.csv', saved_as: 'out/fit_script.csv' }], d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(2)
    expect(text(d, 1)).toBe('已保留你对 fit.csv 的修改，脚本结果另存为 fit_script.csv')
  })
})

describe('结果没能存进项目（ADR 0255）', () => {
  it('点名文件；多个给总数；只提醒一次，下次存进去了就撤掉', async () => {
    await i18n.changeLanguage('zh-CN')
    const d = deps()
    noticeFailedWrites('o', ['out/fit.csv'], d)
    noticeFailedWrites('o', ['out/fit.csv'], d)
    expect(d.ui.setStatus).toHaveBeenCalledTimes(1)
    expect(text(d)).toBe('fit.csv 未能保存到项目')
    noticeFailedWrites('o', ['out/fit.csv', 'b.csv'], d)
    expect(text(d, 1)).toBe('fit.csv 等 2 个文件未能保存到项目')
    noticeFailedWrites('o', undefined, d)
    expect(d.ui.clearStatusOwnedBy).toHaveBeenCalledWith('o')
  })
})
