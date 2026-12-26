import type { InflightReport } from '@/api/types'

export const failedChecks = (r: InflightReport): number => r.checks.filter((c) => !c.passed).length

/** The morning behind a "worst morning" condition: where the re-scored list fell furthest behind. */
export function worstMorning(r: InflightReport, check: string): string | null {
  if (!check.startsWith('worst_morning')) return null
  const suffix = check.endsWith('_in_time') ? 'lift_in_time' : 'lift'
  let worst: { as_of: string; gain: number } | null = null
  for (const m of r.mornings) {
    const inflight = m[`inflight_${suffix}`]
    const checkout = m[`checkout_${suffix}`]
    if (inflight == null || checkout == null) continue
    const gain = inflight - checkout
    if (!worst || gain < worst.gain) worst = { as_of: m.as_of, gain }
  }
  return worst?.as_of ?? null
}
