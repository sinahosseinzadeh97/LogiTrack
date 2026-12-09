import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { PromisePoint } from '@/api/types'
import { count, days, pct, shortDate } from '@/lib/format'

interface TooltipProps {
  active?: boolean
  payload?: { payload: PromisePoint }[]
}

function PromiseTooltip({ active, payload }: TooltipProps) {
  if (!active || !payload?.length) return null
  const p = payload[0].payload
  return (
    <div className="chart-tooltip">
      <div className="text-muted" style={{ fontSize: '0.72rem', marginBottom: 4 }}>Week of {shortDate(p.period)}</div>
      <div className="font-mono" style={{ fontWeight: 700 }}>
        promised {days(p.avg_promised_days)} · took {days(p.avg_actual_days)}
      </div>
      <div className="text-muted" style={{ fontSize: '0.72rem' }}>
        {pct(p.early_7d_share)} arrived a week or more early · {count(p.orders)} orders
      </div>
    </div>
  )
}

/** Days promised at checkout vs days actually taken, per purchase week. */
export function PromiseChart({ data }: { data: PromisePoint[] }) {
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" vertical={false} />
        <XAxis dataKey="period" tickFormatter={(v: string) => v.slice(0, 7)} minTickGap={32}
          tick={{ fill: 'var(--text-secondary)', fontSize: 11 }} axisLine={false} tickLine={false} />
        <YAxis unit=" d" tick={{ fill: 'var(--text-secondary)', fontSize: 11 }} axisLine={false} tickLine={false} />
        <Tooltip content={<PromiseTooltip />} cursor={{ stroke: 'rgba(255,255,255,0.08)' }} />
        <Legend iconSize={8} wrapperStyle={{ fontSize: 11 }} />
        <Line type="monotone" dataKey="avg_promised_days" name="Promised" stroke="var(--warn)" strokeWidth={2}
          dot={false} isAnimationActive={false} />
        <Line type="monotone" dataKey="avg_actual_days" name="Actual" stroke="var(--accent-blue)" strokeWidth={2}
          dot={false} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  )
}
