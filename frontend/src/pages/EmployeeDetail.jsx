import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import CallNowButton from '../components/CallNowButton.jsx';
import { ActionError, Badge, ConfirmDialog, DataState, Empty, Modal, OutcomeBadge, PageHeader, StatusBadge } from '../components/common.jsx';
import { DncDialogs, PermissionBadges } from './Employees.jsx';
import {
  BUYER_TYPE_LABELS,
  CAMPAIGN_RESULT_LABELS,
  SOURCE_LABELS,
  formatDate,
  formatDateTime,
  formatDuration,
  formatMoney,
  reasonText,
} from '../lib/format.js';

const RESULT_TONES = { QUALIFIED: 'good', REACHABLE: 'info', OUT_OF_REACH: 'neutral' };

function EditDialog({ e, onClose, onSaved }) {
  const { notify } = useApp();
  const [spent, setSpent] = useState(e.list_details?.spent_amount ?? '');
  const [type, setType] = useState(e.buyer_type || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const save = async (ev) => {
    ev.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.patch(`/employees/${encodeURIComponent(e.id)}`, {
        spent_amount: spent === '' ? null : Number(spent),
        buyer_type: type || null,
      });
      notify('Saved.', 'good');
      onSaved();
      onClose();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open title="Edit" onClose={onClose}>
      <form onSubmit={save}>
        <label className="field">
          <span>Spent credit (৳)</span>
          <input type="number" min="0" step="0.01" value={spent} onChange={(ev) => setSpent(ev.target.value)} placeholder="Unknown" />
        </label>
        <label className="field">
          <span>Employee type</span>
          <select value={type} onChange={(ev) => setType(ev.target.value)}>
            <option value="">Not set</option>
            {Object.entries(BUYER_TYPE_LABELS).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <ActionError error={error} onClose={() => setError(null)} />
        <div className="form-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Saving…' : 'Save'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export default function EmployeeDetail() {
  const { id } = useParams();
  const { live, notify } = useApp();
  const { isAdmin } = useAuth();
  const { data, error, loading, reload } = useApi(`/employees/${encodeURIComponent(id)}`, undefined, { deps: [live.ticks.calls] });
  const [dnc, setDnc] = useState(null);
  const [toggle, setToggle] = useState(false);
  const [editing, setEditing] = useState(false);

  return (
    <>
      <p className="breadcrumb">
        <Link to="/employees">← Employees</Link>
      </p>
      <DataState data={data} error={error} loading={loading} onRetry={reload}>
        {(e) => (
          <>
            <PageHeader
              title={
                <span className="bn">
                  {e.name} {e.honorific}
                </span>
              }
              subtitle={`${e.id} · ${e.branch_name} · ${e.phone_masked || 'no number'}`}
              actions={
                <>
                  <CallNowButton employee={e} small={false} onDone={reload} />
                  {e.list_details && (
                    <button type="button" className="btn" onClick={() => setEditing(true)}>
                      Edit
                    </button>
                  )}
                  {!e.do_not_call && (
                    <button type="button" className="btn" onClick={() => setToggle(true)}>
                      {e.calling_enabled ? 'Turn calling OFF' : 'Turn calling ON'}
                    </button>
                  )}
                  {!e.do_not_call && (
                    <button type="button" className="btn btn-ghost-danger" onClick={() => setDnc('add')}>
                      Do not call
                    </button>
                  )}
                  {e.do_not_call && isAdmin && (
                    <button type="button" className="btn" onClick={() => setDnc('remove')}>
                      Remove do-not-call
                    </button>
                  )}
                </>
              }
            />

            <div className="stats">
              {e.list_details ? (
                <>
                  <div className="stat">
                    <div className="stat-label">Credit this month</div>
                    <div className="stat-value">{formatMoney(e.list_details.credit_given)}</div>
                    {e.list_details.expires_on && <div className="stat-note">Until {formatDate(e.list_details.expires_on)}</div>}
                  </div>
                  <div className="stat">
                    <div className="stat-label">Spent this month</div>
                    <div className="stat-value">{e.spending_known ? formatMoney(e.list_details.spent_amount) : '—'}</div>
                  </div>
                  <div className="stat">
                    <div className="stat-label">Type (3 months)</div>
                    <div className="stat-value stat-value-small">{e.buyer_type ? BUYER_TYPE_LABELS[e.buyer_type] : '—'}</div>
                    {e.buyer_type && e.buyer_type !== 'never' && e.used_pct_3m != null && (
                      <div className="stat-note">3-month spent: {Math.round(e.used_pct_3m)}%</div>
                    )}
                  </div>
                </>
              ) : (
                <>
                  <div className="stat">
                    <div className="stat-label">Credit left</div>
                    <div className="stat-value">{formatMoney(e.credit_left)}</div>
                  </div>
                  <div className="stat">
                    <div className="stat-label">Added this month</div>
                    <div className="stat-value">{formatMoney(e.credit_added_month)}</div>
                  </div>
                  <div className="stat">
                    <div className="stat-label">Spent this month</div>
                    <div className="stat-value">{formatMoney(e.spent_month)}</div>
                  </div>
                </>
              )}
              {e.list_details && (
                <div className="stat">
                  <div className="stat-label">Customer ID</div>
                  <div className="stat-value stat-value-small">{e.list_details.customer_id}</div>
                  {e.list_details.department && <div className="stat-note">{e.list_details.department}</div>}
                </div>
              )}
              <div className="stat">
                <div className="stat-label">Calling</div>
                <div className="stat-value stat-value-small">
                  <PermissionBadges e={e} />
                </div>
                {e.eligibility && (
                  <div className="stat-note">
                    {e.eligibility.ok ? 'Can be called automatically.' : reasonText(e.eligibility.reason, e.eligibility.message)}
                  </div>
                )}
              </div>
            </div>
            {e.do_not_call && e.dnc_reason && <p className="alert alert-bad">Do-not-call reason: {e.dnc_reason}</p>}

            <div className={e.list_details ? undefined : 'grid-2'}>
              <section className="card">
                <h2>Campaigns at this branch</h2>
                {e.campaigns?.length ? (
                  <ul className="plain-list">
                    {e.campaigns.map((c) => (
                      <li key={c.campaign_id}>
                        <span>{c.name}</span>
                        {e.spending_known !== false && (
                          <span>
                            <Badge tone={RESULT_TONES[c.result] || 'neutral'}>{CAMPAIGN_RESULT_LABELS[c.result] || c.result}</Badge>
                            {c.result === 'REACHABLE' && <span className="muted small"> · {formatMoney(c.gap)} more to qualify</span>}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Empty title="No active campaigns" />
                )}
              </section>
              {!e.list_details && (
              <section className="card">
                <h2>Recent purchases</h2>
                {e.purchases?.length ? (
                  <ul className="plain-list">
                    {e.purchases.map((p, i) => (
                      <li key={`${p.date}-${i}`}>
                        <span>{formatDate(p.date)}</span>
                        <strong>{formatMoney(p.amount)}</strong>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Empty title="No purchases yet" />
                )}
              </section>
              )}
            </div>

            {e.callbacks?.length > 0 && (
              <section className="card">
                <h2>Callbacks</h2>
                <ul className="plain-list">
                  {e.callbacks.map((cb) => (
                    <li key={cb.id}>
                      <span>{formatDateTime(cb.due_at)}</span>
                      <span className="bn">{cb.requested_text || ''}</span>
                      <StatusBadge status={cb.status} />
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section className="card">
              <h2>Calls</h2>
              {e.calls?.length ? (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>When</th>
                        <th>Started by</th>
                        <th>Status</th>
                        <th>Outcome</th>
                        <th>Duration</th>
                        <th>Summary</th>
                      </tr>
                    </thead>
                    <tbody>
                      {e.calls.map((c) => (
                        <tr key={c.id}>
                          <td className="nowrap">
                            <Link to={`/calls/${c.id}`}>{formatDateTime(c.dialled_at || c.queued_at)}</Link>
                          </td>
                          <td>{SOURCE_LABELS[c.source] || c.source}</td>
                          <td>
                            <StatusBadge status={c.status} label={c.status_label} />
                          </td>
                          <td>
                            <OutcomeBadge outcome={c.outcome} />
                          </td>
                          <td>{formatDuration(c.duration_secs)}</td>
                          <td className="bn summary-cell">{c.summary_bn || <span className="muted">—</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty title="Never called" />
              )}
            </section>

            {editing && <EditDialog e={e} onClose={() => setEditing(false)} onSaved={reload} />}
            {dnc && (
              <DncDialogs
                employee={e}
                mode={dnc}
                onClose={() => setDnc(null)}
                onDone={() => {
                  setDnc(null);
                  reload();
                }}
              />
            )}
            <ConfirmDialog
              open={toggle}
              title={e.calling_enabled ? `Turn calling OFF for ${e.name}?` : `Turn calling ON for ${e.name}?`}
              confirmLabel={e.calling_enabled ? 'Turn calling OFF' : 'Turn calling ON'}
              tone={e.calling_enabled ? 'primary' : 'good'}
              onCancel={() => setToggle(false)}
              onConfirm={async () => {
                await api.patch('/employees/permissions', { employee_ids: [e.id], calling_enabled: !e.calling_enabled });
                notify(`Calling turned ${e.calling_enabled ? 'OFF' : 'ON'} for ${e.name}.`, 'good');
                setToggle(false);
                reload();
              }}
            >
              <p>{e.name}</p>
            </ConfirmDialog>
          </>
        )}
      </DataState>
    </>
  );
}
