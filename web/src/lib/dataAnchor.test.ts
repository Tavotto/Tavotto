import { expect, it } from 'vitest'
import { textAnchorPoint } from './dataAnchor'
import type { ManifestElement } from './api'

type Coordinates = NonNullable<ManifestElement['data_coordinates']>

it('reprojects the shifted text baseline on reversed and log axes', () => {
  const coordinates: Coordinates = {
    x: [10, 3, 0.2, 0.9], y: [0.01, 100, 0.86, 0.06], xscale: 'linear', yscale: 'log',
  }
  const f = textAnchorPoint(coordinates, [6, 0.1], 'display')!
  expect(f[0]).toBeCloseTo(0.6, 12)
  expect(f[1]).toBeCloseTo(0.66, 12)
  const data = textAnchorPoint(coordinates, f, 'data')!
  expect(data[0]).toBeCloseTo(6, 12)
  expect(data[1]).toBeCloseTo(0.1, 12)
  expect(textAnchorPoint(coordinates, [1, -2], 'display')).toBeNull()
  expect(textAnchorPoint(coordinates, [0.5, 1000], 'data')).toBeNull()
})

it('preserves the inner and outer branches of an inverted Matplotlib symlog scale', () => {
  const coordinates: Coordinates = {
    x: [10, -10, 0, 1], y: [0.1, 0.9, 1, 0],
    xscale: {linthresh: 2, logstep: 1.8 / Math.log(10)}, yscale: 'logit',
  }
  // Reference fractions from Matplotlib SymmetricalLogTransform(10, 2, 1).
  for (const [x, fraction] of [[-3, 0.8555648305431951], [0.125, 0.4808173114862617], [17.5, -0.06713457386307758]]) {
    const f = textAnchorPoint(coordinates, [x, 0.75], 'display')!
    expect(f[0]).toBeCloseTo(fraction, 12)
    expect(f[1]).toBeCloseTo(0.25, 12)
    const data = textAnchorPoint(coordinates, f, 'data')!
    expect(data[0]).toBeCloseTo(x, 12)
    expect(data[1]).toBeCloseTo(0.75, 12)
  }
})

it('round-trips both sides of a reversed broken axis and excludes the open gap', () => {
  const coordinates: Coordinates = {
    x: [100, 0, 0, 1], y: [0, 1, 1, 0],
    xscale: { low: 10, high: 50, gap: 2 }, yscale: 'linear',
  }
  for (const [x, position] of [[5, 57 / 62], [70, 30 / 62]]) {
    const point = textAnchorPoint(coordinates, [x, 0.5], 'display')!
    expect(point[0]).toBeCloseTo(position, 12)
    expect(textAnchorPoint(coordinates, point, 'data')![0]).toBeCloseTo(x, 12)
  }
  expect(textAnchorPoint(coordinates, [20, 0.5], 'display')).toBeNull()
  expect(textAnchorPoint(coordinates, [51 / 62, 0.5], 'data')).toBeNull()
  coordinates.x = [0, 100, 0.125, 0.9]
  coordinates.xscale = { low: 10, high: 50, gap: 60 * 0.0174 / 0.9826 }
  for (const x of [10, 50]) {
    const point = textAnchorPoint(coordinates, [x, 0.5], 'display')!
    expect(textAnchorPoint(coordinates, point, 'data')![0]).toBeCloseTo(x, 12)
  }
})
