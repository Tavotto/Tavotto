import type { ManifestElement, TextCoordinateScale } from '@/lib/api'

function axisValue(scale: TextCoordinateScale, value: number, inverse: boolean, tolerance = 0): number {
  if (scale === 'linear') return value
  if (scale === 'log') return inverse ? Math.exp(value) : Math.log(value)
  if (scale === 'logit') {
    if (!inverse) return Math.log(value) - Math.log1p(-value)
    const exp = Math.exp(-Math.abs(value))
    return value >= 0 ? 1 / (1 + exp) : exp / (1 + exp)
  }
  if ('gap' in scale) {
    const { low, high, gap } = scale
    // Keep the displayed endpoints valid after conversion through figure fractions.
    if (inverse && Math.abs(value - low) <= tolerance) return low
    if (inverse && Math.abs(value - (low + gap)) <= tolerance) return high
    if (value <= low) return value
    const start = inverse ? low + gap : high
    if (value < start) return NaN
    return (inverse ? high : low + gap) + (value - start)
  }
  const { linthresh, logstep } = scale
  // The linear branch maps zero to zero in both directions.
  if (scale.positive_only && value <= 0) return NaN
  const magnitude = Math.abs(value)
  if (magnitude <= linthresh) return value
  return Math.sign(value) * (inverse
    ? linthresh * Math.exp((magnitude - linthresh) / logstep)
    : linthresh + logstep * Math.log(magnitude / linthresh))
}

/** Convert a data-bound text's baseline between data units and displayed figure fractions. */
export function textAnchorPoint(
  coordinates: ManifestElement['data_coordinates'], value: unknown, target: 'data' | 'display',
): [number, number] | null {
  if (!coordinates || !Array.isArray(value) || value.length !== 2) return null
  const result: [number, number] = [0, 0]
  for (const [i, axis] of (['x', 'y'] as const).entries()) {
    const [a, b, u, v] = coordinates[axis]
    const scale = coordinates[axis === 'x' ? 'xscale' : 'yscale']
    const lo = axisValue(scale, a, false)
    const hi = axisValue(scale, b, false)
    const val = value[i]
    if (![val, u, v, lo, hi].every(Number.isFinite) || u === v || lo === hi) return null
    if (target === 'data') {
      const tolerance = 8 * Number.EPSILON * Math.abs(hi - lo)
      result[i] = axisValue(scale, lo + (val - u) / (v - u) * (hi - lo), true, tolerance)
      if ((scale === 'log' && result[i] <= 0) ||
          (scale === 'logit' && (result[i] <= 0 || result[i] >= 1))) return null
    } else {
      result[i] = u + (axisValue(scale, val, false) - lo) / (hi - lo) * (v - u)
    }
    if (!Number.isFinite(result[i])) return null
  }
  return result
}
