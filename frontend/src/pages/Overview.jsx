import { useState } from 'react';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { BranchSelect, DataState, PageHeader } from '../components/common.jsx';
import { OUTCOME_LABELS, OUTCOME_TONES, formatDate, formatDuration, formatMoney, formatNumber, todayDhaka } from '../lib/format.js';

function Stat({ label, value, note, tone }) {
  return (
    <div className={`stat ${tone ? `stat-${tone}` : ''}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {note && <div className="stat-note">{note}</div>}
    </div>
  );
}

function DayChart({ days }) {
  if (!days?.length) return <p className="muted">No calls in this period.</p>;
  const max = Math.max(1, ...days.map((d) => d.calls || 0));
  return (
    <div className="chart" role="img" aria-label="Calls per day">
      <div className="chart-legend">
        <span><i className="sw sw-calls" /> Calls made</span>
        <span><i className="sw sw-received" /> Received (answered)</span>
      </div>
      <div className="bars">
        {days.map((d) => (
          <div className="bar-col" key={d.date} title={`${formatDate(d.date)}: ${d.calls} calls, ${d.received} received`}>
            <div className="bar-stack">
              <div className="bar bar-calls" style={{ height: `${((d.calls || 0) / max) * 100}%` }}>
                <div className="bar bar-received" style={{ height: d.calls ? `${((d.received || 0) / d.calls) * 100}%` : 0 }} />
              </div>
            </div>
            <div className="bar-num">{d.calls}</div>
            <div className="bar-label">{formatDate(d.date).split(' ').slice(0, 2).join(' ')}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function Overview() {
  const { branchId, live, status } = useApp();
  const [from, setFrom] = useState(todayDhaka(-6));
  const [to, setTo] = useState(todayDhaka());
  const { data, error, loading, reload } = useApi(
    '/overview',
    { from, to, branch_id: branchId },
    { deps: [live.ticks.calls] },
  );

  return (
    <>
      <PageHeader title="Overview" />
      {status && (
        <div className="stats">
          <Stat
            label="Live calls"
            value={
              <>
                {status.live_count} <span className="muted small">of {status.max_simultaneous_calls}</span>
              </>
            }
            tone="primary"
          />
          <Stat label="Credits used" value={formatNumber(status.credits_month_used)} note={`of ${formatNumber(status.credits_month_budget)}`} />
          <Stat
            label="Calls left (est.)"
            value={status.calls_left_this_month == null ? '—' : formatNumber(status.calls_left_this_month)}
          />
          <Stat
            label="Branches open"
            value={`${(status.branches || []).filter((b) => b.open_now && !b.paused).length} of ${(status.branches || []).length}`}
          />
        </div>
      )}
      <div className="toolbar">
        <BranchSelect />
        <label className="field field-inline">
          <span>From</span>
          <input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label className="field field-inline">
          <span>To</span>
          <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} />
        </label>
      </div>
      <DataState data={data} error={error} loading={loading} onRetry={reload}>
        {(d) => (
          <>
            <div className="stats">
              <Stat label="Total calls" value={formatNumber(d.total_calls)} />
              <Stat label="Received" value={formatNumber(d.received)} tone="good" />
              <Stat label="Declined" value={formatNumber(d.declined)} tone="warn" />
              <Stat label="No answer" value={formatNumber(d.no_answer)} tone="warn" />
              <Stat label="Failed" value={formatNumber(d.failed)} tone="bad" />
              <Stat label="Average talk time" value={formatDuration(d.avg_talk_secs)} />
              <Stat
                label="Credit spent after calls"
                value={formatMoney(d.credit_spent_after_calls)}
                tone="primary"
              />
            </div>
            <div className="grid-2">
              <section className="card">
                <h2>Calls per day</h2>
                <DayChart days={d.by_day} />
              </section>
              <section className="card">
                <h2>What people said</h2>
                <ul className="outcome-list">
                  {Object.keys(OUTCOME_LABELS).map((k) => (
                    <li key={k}>
                      <span className={`badge badge-${OUTCOME_TONES[k]}`}>
                        <span className="badge-dot" aria-hidden="true" />
                        {OUTCOME_LABELS[k]}
                      </span>
                      <strong>{formatNumber(d.outcomes?.[k] ?? 0)}</strong>
                    </li>
                  ))}
                </ul>
              </section>
            </div>
          </>
        )}
      </DataState>
    </>
  );
}
