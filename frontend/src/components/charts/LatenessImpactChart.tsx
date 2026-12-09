import { Bar, BarChart, CartesianGrid, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { LatenessBucket, LatenessImpactRow } from '@/api/types'
import { count, pct } from '@/lib/format'

const BUCKET_LABEL: Record<LatenessBucket, string> = {
  on_time: 'On time',
  '1-3': '1–3 days late',
  '4-7': '4–7 days late',
  '8+': '8+ days late',
}
// Short axis ticks: the full labels overlap at half width and Recharts would drop one.
const tickLabel = (b: LatenessBucket) => (b === 'on_time' ? 'On time' : `${b.replace('-', '–')} days`)

interface TooltipProps {
  active?: boolean
  payload?: { payload: LatenessImpactRow }[]
}

function ImpactTooltip({ active, payload }: TooltipProps) {
  if (!active || !payload?.length) return null
  const r = payload[0].payload
  return (
    <div className="chart-tooltip">
      <div className="text-muted" style={{ fontSize: '0.72rem', marginBottom: 4 }}>{BUCKET_LABEL[r.bucket]}</div>
      <div className="font-mono" style={{ fontWeight: 700 }}>{r.avg_review.toFixed(2)} ★ average</div>
      <div className="text-muted" style={{ fontSize: '0.72rem' }}>
        {pct(r.low_review_share)} gave 1–2 stars · {count(r.orders)} reviewed orders
      </div>
    </div>
  )
}

/** Average review score by how late the order arrived. */
export function LatenessImpactChart({ data }: { data: LatenessImpactRow[] }) {
  return (
    <ResponsiveContainer width="100%" height={220}>
      <BarChart data={data} margin={{ top: 18, right: 8, bottom: 0, left: -24 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" vertical={false} />
        <XAxis dataKey="bucket" tickFormatter={tickLabel} interval={0} tick={{ fill: 'var(--text-secondary)', fontSize: 11 }} axisLine={false} tickLine={false} />
        <YAxis domain={[0, 5]} ticks={[1, 2, 3, 4, 5]} tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
          axisLine={false} tickLine={false} />
        <Tooltip content={<ImpactTooltip />} cursor={{ fill: 'rgba(255,255,255,0.03)' }} />
        <Bar dataKey="avg_review" radius={[4, 4, 0, 0]} maxBarSize={56} isAnimationActive={false}>
          <LabelList dataKey="avg_review" position="top" formatter={(v) => `${Number(v).toFixed(2)}★`}
            style={{ fill: 'var(--text-secondary)', fontSize: 11 }} />
          {data.map((r) => (
            <Cell key={r.bucket} fill={r.bucket === 'on_time' ? 'var(--accent-green)' : r.bucket === '1-3' ? 'var(--warn)' : 'var(--danger)'} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  )
}
