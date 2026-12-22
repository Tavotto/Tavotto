import { describe, expect, it } from 'vitest'

import { doneSummary, historyWord } from './aiDoneSummary'

const none = { changed: false }

describe('收尾那一句：对外动作', () => {
  it('没做成任何对外动作：沿用原来的话', () => {
    expect(doneSummary(none)).toBe('已完成，脚本没有变化')
    expect(doneSummary({ changed: false, outward: [] })).toBe('已完成，脚本没有变化')
  })

  it('只做了对外动作：不再说「脚本没有变化」', () => {
    expect(doneSummary({ ...none, outward: ['review_shared'] })).toBe('已完成，生成了审阅链接')
    expect(doneSummary({ ...none, outward: ['reply_sent', 'review_updated', 'env_set'] })).toBe(
      '已完成，发送了回复，更新了审阅链接，设置了环境变量',
    )
  })

  it('同时改了脚本 / 排版 / 导出：原来那句保留，动作接在后面', () => {
    expect(doneSummary({ changed: true, outward: ['reply_sent'] })).toBe('改动已写入脚本，发送了回复')
    expect(doneSummary({ changed: true, outcome: 'completed', outward: ['review_updated'] })).toBe(
      '已改，数据核对一致，更新了审阅链接',
    )
    expect(doneSummary({ changed: false, layout_written: true, outward: ['env_set'] })).toBe(
      '已完成，修改了排版，设置了环境变量',
    )
    expect(doneSummary({ changed: false, exports: [{}], outward: ['review_shared'] })).toBe(
      '已完成，导出了文件，生成了审阅链接',
    )
  })

  it('任务历史的词同一份清单；不认识的值不显示', () => {
    expect(historyWord(null, ['review_shared', 'reply_sent'])).toBe('生成了审阅链接，发送了回复')
    expect(historyWord('有改动', ['env_set'])).toBe('有改动，设置了环境变量')
    expect(historyWord(null, ['later_thing' as never])).toBeNull()
    expect(historyWord('有改动', undefined)).toBe('有改动')
  })
})
