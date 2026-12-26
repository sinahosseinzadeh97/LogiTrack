import { describe, expect, it } from 'vitest'
import type { InflightReport } from '@/api/types'
import { failedChecks, worstMorning } from './inflight'

const morning = (as_of: string, all: [number, number], inTime: [number | null, number]) => ({
  as_of, checkout_lift: all[0], inflight_lift: all[1], checkout_lift_in_time: inTime[0], inflight_lift_in_time: inTime[1],
})
const report = {
  mornings: [morning('2018-03-05', [2, 2.1], [2, 3]), morning('2018-03-12', [2, 4], [2.2, 1.7]), morning('2018-03-19', [2, 4], [null, 0])],
  checks: [{ passed: true }, { passed: false }],
} as unknown as InflightReport

describe('in-flight comparison', () => {
  it('counts the missed conditions', () => expect(failedChecks(report)).toBe(1))

  it('names the morning behind each worst-morning condition, skipping mornings without a lift', () => {
    expect(worstMorning(report, 'worst_morning_vs_checkout')).toBe('2018-03-05')
    expect(worstMorning(report, 'worst_morning_vs_checkout_in_time')).toBe('2018-03-12')
    expect(worstMorning(report, 'mean_gain_over_checkout')).toBeNull()
  })
})
