import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { StageRow } from '@/api/types'

const STAGES = [
  { key: 'approval_days', label: 'Payment approval', color: 'var(--text-secondary)' },
  { key: 'handling_days', label: 'Seller handling', color: 'var(--warn)' },
  { key: 'transit_days', label: 'Carrier transit', color: 'var(--accent-blue)' },
] as const

/** Mean days per stage, stacked, for on-time vs late orders. */
export function StageBreakdownChart({ data }: { data: StageRow[] }) {
  const rows = data.map((r) => ({ ...r, label: r.outcome === 'late' ? 'Late orders' : 'On-time orders' }))
  return (
    <ResponsiveContainer width="100%" height={150}>
      <BarChart data={rows} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" horizontal={false} />
        <XAxis type="number" unit=" d" tick={{ fill: 'var(--text-secondary)', fontSize: 11 }} axisLine={false} tickLine={false} />
        <YAxis dataKey="label" type="category" width={100} tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
          axisLine={false} tickLine={false} />
        <Tooltip cursor={{ fill: 'rgba(255,255,255,0.03)' }}
          contentStyle={{ background: 'var(--bg-surface2)', border: '1px solid var(--border)', borderRadius: 8, fontSize: 12 }}
          formatter={(v) => `${Number(v).toFixed(1)} days`} />
        <Legend iconSize={8} wrapperStyle={{ fontSize: 11 }} itemSorter={null} />
        {STAGES.map((s) => (
          <Bar key={s.key} dataKey={s.key} name={s.label} stackId="days" fill={s.color} maxBarSize={22} isAnimationActive={false} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  )
}
