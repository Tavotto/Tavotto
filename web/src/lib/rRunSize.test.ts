import { describe, expect, it } from 'vitest'
import { pageColumns } from './pageColumns'
import { rRunDefaultSizeMm } from './rRunSize'

describe('rRunDefaultSizeMm', () => {
  it('取单栏宽、高 3:2；没有栏位给 null', () => {
    expect(rRunDefaultSizeMm(pageColumns({ single: 89, double: 183 }))).toEqual({ width: 89, height: 59.3 })
    expect(rRunDefaultSizeMm([{ id: 'col2', w: 120, label: { zh: 'a', en: 'a' } }])).toEqual({ width: 120, height: 80 })
    expect(rRunDefaultSizeMm([])).toBeNull()
  })
})
