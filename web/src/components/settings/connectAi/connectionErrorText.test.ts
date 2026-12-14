/** 型号清单读不到（`bad_response`）时连接卡说是地址的问题，不只是「连接异常」（#2896）。 */
import { describe, expect, it } from 'vitest'
import type { AiConnection } from '@/lib/api'
import { connectionErrorText } from './vendors'

const conn = (error: string): AiConnection => ({ id: 'custom', vendor: 'custom', state: 'error', error }) as unknown as AiConnection

describe('connectionErrorText', () => {
  it('bad_response：说清是地址 / 型号清单的问题', () => {
    expect(connectionErrorText(conn('bad_response'))).toBe('没有读到这个地址的型号清单，请核对地址。')
  })
  it('其余未认得的码仍是通用一句', () => {
    expect(connectionErrorText(conn('something_else'))).toBe('连接异常')
  })
})
