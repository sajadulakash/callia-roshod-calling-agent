import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { ActionError, Badge, BranchSelect, ConfirmDialog, DataState, Modal, PageHeader } from '../components/common.jsx';
import { SOURCE_LABELS, dhakaInputToIso, formatDateTime, isoToDhakaInput } from '../lib/format.js';

function RescheduleDialog({ item, onClose, onSaved }) {
  const [value, setValue] = useState(() => isoToDhakaInput(item?.due_at));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api.patch(`/callbacks/${item.id}`, { due_at: dhakaInputToIso(value) });
      onSaved(res);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Modal open title={`Reschedule callback for ${item.employee_name}`} onClose={onClose}>
      <form onSubmit={save}>
        <label className="field">
          <span>New time (Bangladesh time)</span>
          <input type="datetime-local" value={value} onChange={(e) => setValue(e.target.value)} required />
        </label>
        <ActionError error={error} />
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy || !value}>
            {busy ? 'Saving…' : 'Save new time'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export default function Queue() {
  const { branchId, live, notify } = useApp();
  const { data, error, loading, reload } = useApi('/queue', { branch_id: branchId }, { deps: [live.ticks.queue, live.ticks.calls] });
  const [cancel, setCancel] = useState(null);
  const [reschedule, setReschedule] = useState(null);

  return (
    <>
      <PageHeader title="Queue and callbacks" />
      <div className="toolbar">
        <BranchSelect />
      </div>
      <DataState
        data={data}
        error={error}
        loading={loading}
        onRetry={reload}
        isEmpty={(d) => !d.items?.length}
        emptyTitle="Nobody is waiting"
        emptyText="Queued calls and scheduled callbacks will appear here."
      >
        {(d) => (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Employee</th>
                  <th>Branch</th>
                  <th>Type</th>
                  <th>When</th>
                  <th>What they said</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {d.items.map((q) => (
                  <tr key={`${q.kind}-${q.id}`}>
                    <td>{q.position ?? '—'}</td>
                    <td>
                      <Link to={`/employees/${encodeURIComponent(q.employee_id)}`}>{q.employee_name}</Link>
                    </td>
                    <td className="cell-branch" title={q.branch_name}>{q.branch_name}</td>
                    <td>
                      {q.kind === 'callback' ? (
                        <Badge tone="info">Callback scheduled</Badge>
                      ) : (
                        <Badge tone={q.source === 'call_now' ? 'live' : 'neutral'}>Queued · {SOURCE_LABELS[q.source] || q.source}</Badge>
                      )}
                    </td>
                    <td>{q.kind === 'callback' ? formatDateTime(q.due_at) : `Queued ${formatDateTime(q.queued_at)}`}</td>
                    <td className="bn wrap">{q.requested_text || <span className="muted">—</span>}</td>
                    <td className="row-actions">
                      {q.kind === 'callback' && (
                        <button type="button" className="btn btn-small" onClick={() => setReschedule(q)}>
                          Reschedule
                        </button>
                      )}
                      <button type="button" className="btn btn-small btn-ghost-danger" onClick={() => setCancel(q)}>
                        Cancel
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </DataState>

      <ConfirmDialog
        open={Boolean(cancel)}
        title={cancel?.kind === 'callback' ? 'Cancel this callback?' : 'Remove this call from the queue?'}
        confirmLabel={cancel?.kind === 'callback' ? 'Cancel callback' : 'Remove from queue'}
        tone="danger"
        onCancel={() => setCancel(null)}
        onConfirm={async () => {
          const path = cancel.kind === 'callback' ? `/callbacks/${cancel.id}/cancel` : `/calls/${cancel.id}/cancel`;
          await api.post(path);
          notify(cancel.kind === 'callback' ? 'Callback cancelled.' : 'Call removed from the queue.', 'info');
          setCancel(null);
          reload();
        }}
      >
        <p>{cancel?.employee_name}</p>
      </ConfirmDialog>

      {reschedule && (
        <RescheduleDialog
          item={reschedule}
          onClose={() => setReschedule(null)}
          onSaved={(res) => {
            setReschedule(null);
            notify(
              res?.moved
                ? `That time is outside calling hours, so the callback moved to ${formatDateTime(res.due_at)}.`
                : `Callback set for ${formatDateTime(res?.due_at)}.`,
              res?.moved ? 'warn' : 'good',
              10000,
            );
            reload();
          }}
        />
      )}
    </>
  );
}
