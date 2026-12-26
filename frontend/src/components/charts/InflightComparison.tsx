import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { InflightReport, Ranking } from '@/api/types'
import { Section } from '@/components/shared/Section'
import { failedChecks, worstMorning } from '@/lib/inflight'
import { count, days, shortDate } from '@/lib/format'

const RANKINGS: { key: Ranking; label: string; color: string; dash?: string }[] = [
  { key: 'checkout', label: 'Risk at checkout', color: 'var(--accent-blue)' },
  { key: 'inflight', label: 'Re-scored each morning', color: 'var(--accent-green)' },
  { key: 'due_soonest', label: 'Due soonest (no model)', color: 'var(--text-secondary)', dash: '4 4' },
]

const AXIS = { tick: { fill: 'var(--text-secondary)', fontSize: 11 }, axisLine: false, tickLine: false }
const times = (v: number) => `${v.toFixed(2)}×`

function conditions(r: InflightReport): Record<string, string> {
  const inTime = `, orders with ${r.act_days}+ days left`
  return {
    mean_gain_over_checkout: 'Average gain over the checkout score',
    worst_morning_vs_checkout: 'Worst morning against the checkout score',
    mean_gain_over_due_soonest: 'Average gain over sorting by due date',
    mean_gain_over_checkout_in_time: `Average gain over the checkout score${inTime}`,
    worst_morning_vs_checkout_in_time: `Worst morning against the checkout score${inTime}`,
  }
}

function LiftChart({ report }: { report: InflightReport }) {
  return (
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={report.mornings} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" vertical={false} />
        <XAxis dataKey="as_of" tickFormatter={(v: string) => shortDate(v).split(',')[0]} minTickGap={32} {...AXIS} />
        <YAxis tickFormatter={(v: number) => `${v}×`} {...AXIS} />
        <Tooltip contentStyle={{ background: 'var(--bg-surface2)', border: '1px solid var(--border-strong)', borderRadius: 10 }}
          itemStyle={{ color: 'var(--text-primary)' }}
          labelFormatter={(v) => shortDate(String(v))} formatter={(v) => (typeof v === 'number' ? times(v) : '—')} />
        <Legend iconSize={8} wrapperStyle={{ fontSize: 11 }} itemSorter={null} />
        {RANKINGS.map((x) => (
          <Line key={x.key} dataKey={`${x.key}_lift_in_time`} name={x.label} stroke={x.color} strokeDasharray={x.dash}
            strokeWidth={2} dot={false} isAnimationActive={false} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  )
}

function RankingTable({ report: r }: { report: InflightReport }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="data-table">
        <thead>
          <tr>
            <th>Top {r.k} ranked by</th><th>Late caught</th><th>Lift</th><th>Lift, {r.act_days}+ days left</th><th>Median days left</th>
          </tr>
        </thead>
        <tbody>
          {RANKINGS.map(({ key, label }) => (
            <tr key={key} style={{ cursor: 'default' }}>
              <td>{label}</td>
              <td className="font-mono">{r.summary[key].mean_caught.toFixed(0)}</td>
              <td className="font-mono">{times(r.summary[key].mean_lift)}</td>
              <td className="font-mono">{times(r.summary_in_time[key].mean_lift)}</td>
              <td className="font-mono">{days(r.summary[key].mean_days_left)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function BarTable({ report: r }: { report: InflightReport }) {
  const labels = conditions(r)
  const signed = (v: number) => `${v < 0 ? '−' : '+'}${times(Math.abs(v))}`
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="data-table">
        <thead><tr><th>Condition, all required</th><th>At least</th><th>Result</th><th /></tr></thead>
        <tbody>
          {r.checks.map((c) => {
            const worst = worstMorning(r, c.name)
            return (
              <tr key={c.name} style={{ cursor: 'default' }}>
                <td>{labels[c.name] ?? c.name}</td>
                <td className="font-mono">{signed(c.bar)}</td>
                <td className="font-mono">
                  {signed(c.value)}
                  {worst && <div className="text-muted" style={{ fontSize: '0.75rem', whiteSpace: 'nowrap' }}>{shortDate(worst)}</div>}
                </td>
                <td><span className={`badge ${c.passed ? 'badge-green' : 'badge-danger'}`}>{c.passed ? 'Met' : 'Missed'}</span></td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** The experiment in backend/ml/inflight.py, published whichever way it went. */
export function InflightComparison({ report: r }: { report: InflightReport }) {
  const failed = failedChecks(r)
  return (
    <Section title="Would re-scoring open orders every morning be better?"
      subtitle={`A second model re-scores every open order with what was known that morning: handed to the carrier yet, days in transit, how long the route usually takes, days left. It learned from ${count(r.training.orders)} orders due before the cutoff and was compared on the ${r.mornings.length} Mondays after it.`}>
      <div className="callout">
        <strong>{r.bar_met ? 'Every condition was met on this data.' : `Not adopted: ${failed} of ${r.checks.length} conditions missed.`}</strong>
        {' '}The conditions were fixed before the comparison was run.{' '}
        {r.bar_met
          ? 'The At-risk queue still ranks by the risk at checkout: that decision was made on the full dataset, where one condition was missed.'
          : 'The At-risk queue keeps ranking by the risk at checkout.'}
        {' '}Lift is how many times more often the top {r.k} were late than the whole queue. The first table averages all {r.mornings.length} mornings.
      </div>
      <div className="grid-2">
        <RankingTable report={r} />
        <BarTable report={r} />
      </div>
      <h3 className="section-title">Lift of the top {r.k} each Monday, orders with {r.act_days}+ days left</h3>
      <LiftChart report={r} />
    </Section>
  )
}
