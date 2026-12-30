import { useRef, useState } from 'react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { ActionError, Badge, DataState, PageHeader } from '../components/common.jsx';
import { formatDate, formatDateTime, formatMoney, formatNumber } from '../lib/format.js';

function UploadForm({ onDone }) {
  const { notify, branches, branchId: pageBranch } = useApp();
  const fileRef = useRef(null);
  const [branchId, setBranchId] = useState(pageBranch || '');
  const [file, setFile] = useState(null);
  const [replace, setReplace] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!file || !branchId) return;
    const branch = branches.find((b) => String(b.id) === String(branchId));
    if (replace && !window.confirm(`Replace the whole list of ${branch?.name || 'this branch'}? Everyone not in this file will be removed.`)) return;
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append('file', file);
    form.append('branch_id', branchId);
    form.append('mode', replace ? 'replace' : 'merge');
    try {
      const r = await api.upload('/credit-lists/upload', form);
      notify(`${r.store_codes}: ${formatNumber(r.rows_imported)} employees saved.`, 'good');
      setFile(null);
      setReplace(false);
      if (fileRef.current) fileRef.current.value = '';
      onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card" onSubmit={submit}>
      <h2>Upload</h2>
      <div className="form-row">
        <label className="field">
          <span>Branch</span>
          <select value={branchId} onChange={(e) => setBranchId(e.target.value)} required>
            <option value="">Choose a branch…</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
                {b.company ? ` (${b.company})` : ''}
              </option>
            ))}
          </select>
        </label>
        <label className="field field-grow">
          <span>File (.xlsx or .csv)</span>
          <input ref={fileRef} type="file" accept=".xlsx,.csv" onChange={(e) => setFile(e.target.files?.[0] || null)} required />
        </label>
      </div>
      <label className="check">
        <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
        <span>Replace this branch's whole list</span>
      </label>
      <ActionError error={error} onClose={() => setError(null)} />
      <div className="form-actions">
        <a className="btn btn-excel" href="/api/credit-lists/template" download>
          Download template
        </a>
        <button type="submit" className="btn btn-primary" disabled={busy || !file || !branchId}>
          {busy ? 'Uploading…' : 'Upload'}
        </button>
      </div>
    </form>
  );
}

function PosSync({ status, onDone }) {
  const { notify } = useApp();
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      const r = await api.post('/credit-lists/sync');
      notify(`Synced ${formatNumber(r.matched)} employees.`, 'good');
      onDone();
    } catch (e) {
      notify(e.message, 'bad');
    } finally {
      setBusy(false);
    }
  };
  const t = status?.types || {};
  return (
    <section className="card">
      <div className="settings-head">
        <h2>Spent credit &amp; type from POS</h2>
        <button type="button" className="btn" onClick={run} disabled={busy}>
          {busy ? 'Syncing…' : 'Sync now'}
        </button>
      </div>
      {status ? (
        <div className="stats">
          <div className="stat">
            <div className="stat-label">Last sync</div>
            <div className="stat-value stat-value-small">{formatDateTime(status.at)}</div>
          </div>
          <div className="stat">
            <div className="stat-label">Found</div>
            <div className="stat-value">{formatNumber(status.matched)}</div>
            <div className="stat-note">{formatNumber(status.unmatched)} not in POS</div>
          </div>
          <div className="stat">
            <div className="stat-label">Regular</div>
            <div className="stat-value">{formatNumber(t.regular || 0)}</div>
          </div>
          <div className="stat">
            <div className="stat-label">Infrequent</div>
            <div className="stat-value">{formatNumber(t.infrequent || 0)}</div>
          </div>
          <div className="stat">
            <div className="stat-label">Never bought</div>
            <div className="stat-value">{formatNumber(t.never || 0)}</div>
          </div>
        </div>
      ) : (
        <p className="muted">Not synced yet.</p>
      )}
    </section>
  );
}

export default function CreditLists() {
  const { data, error, loading, reload } = useApi('/credit-lists');

  return (
    <>
      <PageHeader title="Credit lists" />
      <UploadForm onDone={reload} />
      <DataState data={data} error={error} loading={loading} onRetry={reload}>
        {(d) => (
          <>
            {d.pos_sync_available && <PosSync status={d.pos_sync} onDone={reload} />}
            <section className="card">
              <h2>This month</h2>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Branch</th>
                      <th>Code</th>
                      <th className="num">Employees</th>
                      <th className="num">No number</th>
                      <th className="num">Total credit</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.branches.map((b) => (
                      <tr key={b.branch_id}>
                        <td>{b.branch_name}</td>
                        <td>{b.store_code}</td>
                        <td className="num">{b.employees ? formatNumber(b.employees) : <Badge tone="neutral">Empty</Badge>}</td>
                        <td className="num">{b.no_number ? formatNumber(b.no_number) : '—'}</td>
                        <td className="num">{b.employees ? formatMoney(Math.round(b.credit_total)) : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted small">Cleared on the 1st of each month. Valid from {formatDate(d.valid_from)}.</p>
            </section>

            <section className="card">
              <h2>Uploads</h2>
              {d.uploads.length === 0 ? (
                <p className="muted">None this month.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>File</th>
                        <th>Shops</th>
                        <th>Mode</th>
                        <th className="num">Saved</th>
                        <th className="num">No number</th>
                        <th className="num">Skipped</th>
                        <th className="num">Duplicate IDs</th>
                        <th>Uploaded</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.uploads.map((u) => (
                        <tr key={u.id}>
                          <td className="wrap">{u.file_name}</td>
                          <td>{u.store_codes}</td>
                          <td>{u.mode === 'replace' ? 'Replace' : 'Update'}</td>
                          <td className="num">{formatNumber(u.rows_imported)}</td>
                          <td className="num">{formatNumber(u.rows_bad_phone)}</td>
                          <td className="num">{formatNumber(u.rows_skipped)}</td>
                          <td className="num">{formatNumber(u.duplicate_ids)}</td>
                          <td className="nowrap">{formatDateTime(u.uploaded_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </DataState>
    </>
  );
}
