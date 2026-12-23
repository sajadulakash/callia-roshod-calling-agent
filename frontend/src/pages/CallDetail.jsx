import { Link, useParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { DataState, Empty, OutcomeBadge, PageHeader, StatusBadge } from '../components/common.jsx';
import { PITCH_LABELS, SOURCE_LABELS, formatDateTime, formatDuration, formatNumber } from '../lib/format.js';

function Transcript({ lines }) {
  if (!lines?.length) return <Empty title="No transcript" />;
  return (
    <ol className="transcript">
      {lines.map((l, i) => (
        <li key={i} className={`turn turn-${l.role === 'agent' ? 'agent' : 'user'}`}>
          <div className="turn-who">
            {l.role === 'agent' ? 'Callia' : 'Employee'}
            {l.time_in_call_secs !== undefined && l.time_in_call_secs !== null && (
              <span className="muted small"> · {formatDuration(l.time_in_call_secs)}</span>
            )}
          </div>
          <div className="turn-text bn">{l.message}</div>
        </li>
      ))}
    </ol>
  );
}

export default function CallDetail() {
  const { id } = useParams();
  const { live } = useApp();
  const { data, error, loading, reload } = useApi(`/calls/${encodeURIComponent(id)}`, undefined, { deps: [live.ticks.calls] });

  return (
    <>
      <p className="breadcrumb">
        <Link to="/calls">← Call history</Link>
      </p>
      <DataState data={data} error={error} loading={loading} onRetry={reload}>
        {(c) => (
          <>
            <PageHeader
              title={
                <span>
                  Call to <span className="bn">{c.employee_name}</span>
                </span>
              }
              subtitle={`${c.branch_name} · ${c.phone_masked || ''}`}
              actions={
                <Link className="btn" to={`/employees/${encodeURIComponent(c.employee_id)}`}>
                  Open employee
                </Link>
              }
            />
            <div className="grid-2">
              <section className="card">
                <h2>Result</h2>
                <dl className="facts">
                  <dt>Status</dt>
                  <dd>
                    <StatusBadge status={c.status} label={c.status_label} />
                    {c.status_reason && <span className="muted small"> {c.status_reason}</span>}
                  </dd>
                  <dt>Outcome</dt>
                  <dd>
                    <OutcomeBadge outcome={c.outcome} />
                  </dd>
                  <dt>Started by</dt>
                  <dd>{SOURCE_LABELS[c.source] || c.source}</dd>
                  {c.pitch && (
                    <>
                      <dt>Pitch</dt>
                      <dd>{PITCH_LABELS[c.pitch] || c.pitch}</dd>
                    </>
                  )}
                  <dt>Queued</dt>
                  <dd>{formatDateTime(c.queued_at)}</dd>
                  <dt>Dialled</dt>
                  <dd>{formatDateTime(c.dialled_at)}</dd>
                  <dt>Answered</dt>
                  <dd>{formatDateTime(c.answered_at)}</dd>
                  <dt>Ended</dt>
                  <dd>{formatDateTime(c.ended_at)}</dd>
                  <dt>Duration</dt>
                  <dd>{formatDuration(c.duration_secs)}</dd>
                  {c.hangup_by_name && (
                    <>
                      <dt>Ended by</dt>
                      <dd>{c.hangup_by_name}</dd>
                    </>
                  )}
                  {c.credits_used !== null && c.credits_used !== undefined && (
                    <>
                      <dt>Credits used</dt>
                      <dd>{formatNumber(c.credits_used)}</dd>
                    </>
                  )}
                </dl>
              </section>
              <section className="card">
                <h2>Summary</h2>
                {c.summary_bn ? <p className="bn summary">{c.summary_bn}</p> : <p className="muted">No summary yet.</p>}
              </section>
            </div>
            <section className="card">
              <h2>Transcript</h2>
              <Transcript lines={c.transcript} />
            </section>
          </>
        )}
      </DataState>
    </>
  );
}
