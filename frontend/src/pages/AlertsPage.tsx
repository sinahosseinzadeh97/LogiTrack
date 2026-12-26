import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useBacktest, useBacktestWindow } from '@/api/queries'
import type { BacktestItem } from '@/api/types'
import { OutcomeBadge, RiskBar } from '@/components/shared/Badges'
import { KPICard } from '@/components/shared/KPICard'
import { QueryState } from '@/components/shared/QueryState'
import { Section } from '@/components/shared/Section'
import { ShipmentDrawer } from '@/components/shipments/ShipmentDrawer'
import { MAX_CAPACITY, parseCapacity } from '@/lib/capacity'
import { count, lift, pct, shortDate, shortId, titleCase } from '@/lib/format'

// Days worth replaying: the March 2018 backlog and the May 2018 truckers' strike.
const INTERESTING_DAYS = [
  { label: 'Mar 15 — backlog', date: '2018-03-15' },
  { label: 'May 24 — truckers’ strike', date: '2018-05-24' },
  { label: 'Jul 10 — quiet week', date: '2018-07-10' },
]

function QueueTable({ items, threshold, onSelect }: { items: BacktestItem[]; threshold: number; onSelect: (id: string) => void }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="data-table">
        <thead>
          <tr><th>Order</th><th>Bought</th><th>Due in</th><th>To</th><th>Category</th><th>P(late)</th><th>What happened</th></tr>
        </thead>
        <tbody>
          {items.map((i) => (
            <tr key={i.order_id} onClick={() => onSelect(i.order_id)} tabIndex={0}
              onKeyDown={(e) => e.key === 'Enter' && onSelect(i.order_id)}>
              <td className="font-mono" style={{ fontSize: '0.78rem' }}>{shortId(i.order_id, 10)}</td>
              <td className="text-muted">{shortDate(i.purchase_ts)}</td>
              <td className="font-mono">{i.days_to_promise} d</td>
              <td><span className="badge badge-gray">{i.customer_state ?? '?'}</span></td>
              <td style={{ maxWidth: 170, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{titleCase(i.category)}</td>
              <td><RiskBar probability={i.delay_probability} threshold={threshold} /></td>
              <td>
                <OutcomeBadge outcome={i.outcome} />
                {i.outcome === 'late' && <span className="font-mono text-muted" style={{ marginLeft: 6, fontSize: '0.75rem' }}>+{i.delay_days} d</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function AlertsPage() {
  const range = useBacktestWindow()
  const [picked, setPicked] = useState<string>()
  const asOf = picked ?? range.data?.default_as_of
  // Kept as typed, so the box can be cleared; the last good answer stays up meanwhile.
  const [typed, setTyped] = useState<string>()
  const capacity = typed === undefined ? range.data?.default_capacity : parseCapacity(typed)
  const invalid = typed !== undefined && capacity === undefined
  const backtest = useBacktest(asOf, capacity)
  const [selected, setSelected] = useState<string | null>(null)
  const s = backtest.data?.stats
  const top = backtest.data?.at_capacity
  const threshold = range.data?.threshold ?? 0.5

  return (
    <div className="page">
      <div className="callout">
        The model was trained only on orders bought before <strong>{shortDate(range.data?.cutoff)}</strong>.
        Pick any later day to see the queue an operations team would have had that morning: orders
        in transit and not yet due, ranked by the late-delivery risk the model gave them at checkout and cut to
        the number your team can handle. We know how each one ended, so the numbers below are what the queue would
        really have achieved. Re-scoring it every morning was tested too:{' '}
        <Link to="/model" className="text-blue">see the result</Link>.
      </div>

      <QueryState isLoading={range.isLoading} error={range.error} loading={<div className="skeleton" style={{ height: 44 }} />}>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <label className="field">
            <span>Replay the morning of</span>
            <input className="input" type="date" value={asOf ?? ''} min={range.data?.min_date} max={range.data?.max_date}
              onChange={(e) => e.target.value && setPicked(e.target.value)} />
          </label>
          <label className="field">
            <span>Our team can handle (orders a day)</span>
            <input className="input" type="number" min={1} max={MAX_CAPACITY} step={1}
              value={typed ?? range.data?.default_capacity ?? ''} onChange={(e) => setTyped(e.target.value)}
              aria-invalid={invalid} aria-describedby={invalid ? 'capacity-note' : undefined} />
          </label>
          {INTERESTING_DAYS.map((d) => (
            <button key={d.date} className={`btn btn-sm ${asOf === d.date ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setPicked(d.date)}>
              {d.label}
            </button>
          ))}
        </div>
        {invalid && (
          <p id="capacity-note" role="alert" className="text-warn" style={{ fontSize: '0.8rem' }}>
            Enter a whole number of orders from 1 to {MAX_CAPACITY}.
          </p>
        )}
      </QueryState>

      <div className="grid-kpi">
        <KPICard loading={backtest.isLoading} title="In transit" value={s?.in_transit} decimals={0} tone="blue"
          hint={s ? `${count(s.overdue)} more were already overdue` : undefined} />
        <KPICard loading={backtest.isLoading} title="Late orders caught" value={top?.late_caught} decimals={0} tone="green"
          hint={top ? `Among the ${count(top.checked)} checked; ${pct(top.recall)} of the queue’s late orders` : undefined} />
        <KPICard loading={backtest.isLoading} title={`Precision@${top?.capacity ?? 'K'}`} value={top?.precision == null ? null : top.precision * 100}
          suffix="%" tone="danger" hint="Share of the checked orders that were late" />
        <KPICard loading={backtest.isLoading} title={`Lift@${top?.capacity ?? 'K'}`} value={top?.lift} suffix="×" tone="warn"
          hint={s ? `Against the ${pct(s.base_rate)} late rate of the whole queue` : undefined} />
      </div>

      {s && (
        <p className="text-muted" style={{ fontSize: '0.8rem' }}>
          For comparison, the model’s own cut-off (P(late) ≥ {pct(threshold, 0)}, chosen for the best F1) ignores capacity:
          it flags {count(s.flagged)} orders that morning, {pct(s.precision)} of them late ({lift(s.precision, s.base_rate)} the
          queue’s rate), and catches {pct(s.recall)} of the late ones.
        </p>
      )}

      <Section title={`The ${count(top?.checked)} riskiest orders on ${shortDate(backtest.data?.as_of)}`}
        subtitle="Highest risk first. Click a row for the full order and the features the model saw.">
        <QueryState isLoading={backtest.isLoading} error={backtest.error} isEmpty={!backtest.data?.items.length}
          emptyTitle="No orders were in transit that day">
          <QueueTable items={backtest.data?.items ?? []} threshold={threshold} onSelect={setSelected} />
        </QueryState>
      </Section>

      <ShipmentDrawer orderId={selected} threshold={threshold} onClose={() => setSelected(null)} />
    </div>
  )
}
