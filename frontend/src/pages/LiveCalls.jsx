import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi, useNow } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { BranchSelect, ConfirmDialog, DataState, PageHeader, StatusBadge } from '../components/common.jsx';
import { PITCH_LABELS, SOURCE_LABELS, formatDuration, formatTime } from '../lib/format.js';

function Timer({ call, now }) {
  const start = call.answered_at || call.dialled_at || call.queued_at;
  if (!start) return '—';
  return <span className="timer">{formatDuration((now - new Date(start).getTime()) / 1000)}</span>;
}

export default function LiveCalls() {
  const { branchId, live, notify, reloadStatus } = useApp();
  const now = useNow(1000);
  const [hangup, setHangup] = useState(null);
  const { data, error, loading, reload } = useApi('/calls/live', { branch_id: branchId }, { deps: [live.ticks.calls] });

  return (
    <>
      <PageHeader title="Live calls" />
      <div className="toolbar">
        <BranchSelect />
      </div>
      <DataState
        data={data}
        error={error}
        loading={loading}
        onRetry={reload}
        isEmpty={(d) => !d.length}
        emptyTitle="No live calls right now"
        emptyText="Calls appear here as soon as Callia starts dialling."
      >
        {(calls) => (
          <div className="live-grid">
            {calls.map((c) => (
              <div className="card live-card" key={c.id}>
                <div className="live-card-head">
                  <div>
                    <Link to={`/employees/${encodeURIComponent(c.employee_id)}`} className="strong-link">
                      {c.employee_name}
                    </Link>
                    <div className="muted small">
                      {c.phone_masked} · {c.branch_name}
                    </div>
                  </div>
                  <StatusBadge status={c.status} label={c.status_label} />
                </div>
                <div className="live-timer">
                  <Timer call={c} now={now} />
                  <span className="muted small">{c.status === 'in_progress' ? 'talking' : 'ringing'}</span>
                </div>
                <dl className="facts">
                  <dt>Started by</dt>
                  <dd>{SOURCE_LABELS[c.source] || c.source}</dd>
                  <dt>Dialled at</dt>
                  <dd>{formatTime(c.dialled_at)}</dd>
                  {c.pitch && (
                    <>
                      <dt>Pitch</dt>
                      <dd>{PITCH_LABELS[c.pitch] || c.pitch}</dd>
                    </>
                  )}
                </dl>
                <button type="button" className="btn btn-danger btn-block" onClick={() => setHangup(c)}>
                  Hang up
                </button>
              </div>
            ))}
          </div>
        )}
      </DataState>
      <ConfirmDialog
        open={Boolean(hangup)}
        title="Hang up this call?"
        confirmLabel="Hang up"
        tone="danger"
        onCancel={() => setHangup(null)}
        onConfirm={async () => {
          await api.post(`/calls/${hangup.id}/hangup`);
          notify(`Call to ${hangup.employee_name} is being ended.`, 'info');
          setHangup(null);
          reload();
          reloadStatus();
        }}
      >
        <p>
          <strong>{hangup?.employee_name}</strong>
        </p>
      </ConfirmDialog>
    </>
  );
}
