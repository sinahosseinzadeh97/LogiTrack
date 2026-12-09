import { useState } from 'react'
import { useLanes, useRegions } from '@/api/queries'
import type { DateRange, RegionRow } from '@/api/types'
import { DateRangePicker } from '@/components/filters/DateRangePicker'
import { QueryState } from '@/components/shared/QueryState'
import { Section } from '@/components/shared/Section'
import { STATE_TILES } from '@/lib/brazil'
import { brl, count, days, pct, pctPoints } from '@/lib/format'

/** Green at 97%+ on time, red at 80% or less, interpolated in between. */
function tileColor(onTime: number | null): string {
  if (onTime == null) return 'var(--bg-surface3)'
  const t = Math.min(1, Math.max(0, (onTime - 80) / 17))
  return `hsl(${Math.round(t * 140)} 70% ${38 + t * 6}%)`
}

function TileMap({ rows, selected, onSelect }: { rows: RegionRow[]; selected?: string; onSelect: (s: string) => void }) {
  const byState = new Map(rows.map((r) => [r.state, r]))
  return (
    <div role="list" aria-label="On-time rate by destination state"
      style={{ display: 'grid', gridTemplateColumns: 'repeat(7, minmax(0, 1fr))', gridTemplateRows: 'repeat(8, 52px)', gap: 6, maxWidth: 460 }}>
      {Object.entries(STATE_TILES).map(([state, [col, row]]) => {
        const r = byState.get(state)
        return (
          <button key={state} role="listitem" onClick={() => onSelect(state)}
            title={`${state}: ${pctPoints(r?.on_time_rate)} on time, ${count(r?.orders)} orders`}
            style={{
              gridColumn: col + 1, gridRow: row + 1, border: selected === state ? '2px solid #fff' : '1px solid var(--border)',
              borderRadius: 8, background: tileColor(r?.on_time_rate ?? null), color: '#fff', cursor: 'pointer',
              display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', fontSize: '0.7rem',
            }}>
            <strong style={{ fontSize: '0.8rem' }}>{state}</strong>
            <span className="font-mono">{r?.on_time_rate == null ? '—' : `${r.on_time_rate.toFixed(0)}%`}</span>
          </button>
        )
      })}
    </div>
  )
}

export default function RegionsPage() {
  const [range, setRange] = useState<DateRange>({})
  const [selected, setSelected] = useState<string>()
  const regions = useRegions(range)
  const lanes = useLanes(range)
  const rows = [...(regions.data ?? [])].sort((a, b) => (a.on_time_rate ?? 0) - (b.on_time_rate ?? 0))

  return (
    <div className="page">
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}><DateRangePicker value={range} onChange={setRange} /></div>
      <QueryState isLoading={regions.isLoading} error={regions.error} isEmpty={!rows.length}>
        <div className="grid-2">
          <Section title="On-time rate by destination" subtitle="Each tile is a state, laid out roughly where it sits on the map">
            <TileMap rows={rows} selected={selected} onSelect={setSelected} />
          </Section>
          <Section title="All states" subtitle="Worst on-time rate first">
            <div style={{ overflow: 'auto', maxHeight: 470 }}>
              <table className="data-table">
                <thead><tr><th>State</th><th>Orders</th><th>On time</th><th>Delivery</th><th>Freight</th><th>Distance</th></tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.state} onClick={() => setSelected(r.state)}
                      style={{ background: selected === r.state ? 'rgba(61,127,255,0.1)' : undefined }}>
                      <td><span className="badge badge-gray">{r.state}</span></td>
                      <td className="font-mono">{count(r.orders)}</td>
                      <td className="font-mono">{pctPoints(r.on_time_rate)}</td>
                      <td className="font-mono">{days(r.avg_delivery_days)}</td>
                      <td className="font-mono">{brl(r.avg_freight)}</td>
                      <td className="font-mono">{r.avg_distance_km == null ? '—' : `${count(Math.round(r.avg_distance_km))} km`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Section>
        </div>
      </QueryState>

      <Section title="Slowest lanes" subtitle="Seller state → customer state, 50+ delivered orders, by carrier transit time (handoff to doorstep)">
        <QueryState isLoading={lanes.isLoading} error={lanes.error} isEmpty={!lanes.data?.length}>
          <div style={{ overflowX: 'auto' }}>
            <table className="data-table">
              <thead><tr><th>Lane</th><th>Orders</th><th>Late rate</th><th>Transit, median</th><th>Transit, 90th pct</th></tr></thead>
              <tbody>
                {lanes.data?.map((l) => (
                  <tr key={`${l.seller_state}-${l.customer_state}`} style={{ cursor: 'default' }}>
                    <td><span className="badge badge-gray">{l.seller_state}</span> → <span className="badge badge-gray">{l.customer_state}</span></td>
                    <td className="font-mono">{count(l.orders)}</td>
                    <td className="font-mono">{pct(l.late_rate)}</td>
                    <td className="font-mono">{days(l.transit_p50_days)}</td>
                    <td className="font-mono">{days(l.transit_p90_days)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </QueryState>
      </Section>
    </div>
  )
}
