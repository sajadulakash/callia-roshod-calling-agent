import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi, useDebounced } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import CallNowButton from '../components/CallNowButton.jsx';
import {
  Badge,
  BranchSelect,
  ConfirmDialog,
  DataState,
  OutcomeBadge,
  PageHeader,
  Pagination,
  SearchBox,
  StatusBadge,
} from '../components/common.jsx';
import { BUYER_TYPE_LABELS, formatDateTime, formatMoney } from '../lib/format.js';

const PAGE_SIZE = 25;

export function PermissionBadges({ e }) {
  if (e.do_not_call) return <Badge tone="bad" title={e.dnc_reason || ''}>Do not call</Badge>;
  if (!e.calling_enabled) return <Badge tone="neutral">Calling off</Badge>;
  return <Badge tone="good">Calling on</Badge>;
}

export function DncDialogs({ employee, mode, onClose, onDone }) {
  const { notify } = useApp();
  if (!employee) return null;
  if (mode === 'add') {
    return (
      <ConfirmDialog
        open
        title={`Add ${employee.name} to do-not-call?`}
        confirmLabel="Add to do-not-call"
        tone="danger"
        requireText="Reason (required)"
        onCancel={onClose}
        onConfirm={async (reason) => {
          await api.post(`/employees/${encodeURIComponent(employee.id)}/do-not-call`, { reason });
          notify(`${employee.name} will not be called again. Their waiting calls were cancelled.`, 'info');
          onDone();
        }}
      >
        <p>{employee.name} will not be called again.</p>
      </ConfirmDialog>
    );
  }
  return (
    <ConfirmDialog
      open
      title={`Remove ${employee.name} from do-not-call?`}
      confirmLabel="Remove from do-not-call"
      tone="danger"
      requireText="Reason (required)"
      onCancel={onClose}
      onConfirm={async (reason) => {
        await api.del(`/employees/${encodeURIComponent(employee.id)}/do-not-call`, { reason });
        notify(`${employee.name} can be called again.`, 'good');
        onDone();
      }}
    >
      {employee.dnc_reason && <p className="muted">Original reason: {employee.dnc_reason}</p>}
    </ConfirmDialog>
  );
}

export default function Employees() {
  const { branchId, live, notify } = useApp();
  const { isAdmin } = useAuth();
  const [search, setSearch] = useState('');
  const q = useDebounced(search, 350);
  const [spentFrom, setSpentFrom] = useState('');
  const [spentTo, setSpentTo] = useState('');
  const sFrom = useDebounced(spentFrom, 350);
  const sTo = useDebounced(spentTo, 350);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(() => new Set());
  const [bulk, setBulk] = useState(null); // true = on, false = off
  const [dnc, setDnc] = useState(null); // {employee, mode}

  useEffect(() => {
    setPage(1);
    setSelected(new Set());
  }, [branchId, q, sFrom, sTo]);

  const { data, error, loading, reload } = useApi(
    '/employees',
    { branch_id: branchId, search: q, spent_from: sFrom, spent_to: sTo, page, page_size: PAGE_SIZE },
    { deps: [live.ticks.calls] },
  );

  const items = data?.items || [];
  const allOnPage = items.length > 0 && items.every((e) => selected.has(e.id));
  const toggle = (id) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const toggleAll = () =>
    setSelected((s) => {
      const n = new Set(s);
      if (allOnPage) items.forEach((e) => n.delete(e.id));
      else items.forEach((e) => n.add(e.id));
      return n;
    });

  return (
    <>
      <PageHeader title="Employees" />
      <div className="toolbar">
        <BranchSelect />
        <SearchBox value={search} onChange={setSearch} placeholder="Search by name, ID or phone…" />
        <label className="field field-inline">
          <span>Spent % from</span>
          <input type="number" className="input-pct" min="0" step="1" value={spentFrom}
            onChange={(e) => setSpentFrom(e.target.value)} placeholder="0" />
        </label>
        <label className="field field-inline">
          <span>to</span>
          <input type="number" className="input-pct" min="0" step="1" value={spentTo}
            onChange={(e) => setSpentTo(e.target.value)} placeholder="100" />
        </label>
      </div>

      {selected.size > 0 && (
        <div className="bulk-bar">
          <strong>{selected.size} selected</strong>
          <button type="button" className="btn btn-small btn-good" onClick={() => setBulk(true)}>
            Turn calling ON
          </button>
          <button type="button" className="btn btn-small" onClick={() => setBulk(false)}>
            Turn calling OFF
          </button>
          <button type="button" className="link-btn" onClick={() => setSelected(new Set())}>
            Clear selection
          </button>
        </div>
      )}

      <DataState
        data={data}
        error={error}
        loading={loading}
        onRetry={reload}
        isEmpty={(d) => !d.items?.length}
        emptyTitle={q ? 'No employees match your search' : 'No employees found'}
      >
        {(d) => (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th className="col-check">
                      <input type="checkbox" checked={allOnPage} onChange={toggleAll} aria-label="Select all on this page" />
                    </th>
                    <th>Name</th>
                    <th>Branch</th>
                    <th className="num">Credit<span className="th-sub">This month</span></th>
                    <th className="num">Spent<span className="th-sub">This month</span></th>
                    {d.editable && <th>Type<span className="th-sub">3 months</span></th>}
                    <th>Calling<span className="th-sub">Last call</span></th>
                    <th aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((e) => (
                    <tr key={e.id} className={selected.has(e.id) ? 'selected' : ''}>
                      <td className="col-check">
                        <input type="checkbox" checked={selected.has(e.id)} onChange={() => toggle(e.id)} aria-label={`Select ${e.name}`} />
                      </td>
                      <td>
                        <Link to={`/employees/${encodeURIComponent(e.id)}`} className="strong-link bn">
                          {e.name}
                        </Link>
                        <div className="muted small">{e.phone_masked || '—'} · {e.id}</div>
                      </td>
                      <td className="cell-branch" title={e.branch_name}>{e.branch_name}</td>
                      <td className="num">
                        {formatMoney(e.credit_added_month || e.credit_left)}
                      </td>
                      <td className="num">
                        {e.spending_known ? formatMoney(e.spent_month) : <span className="muted">—</span>}
                      </td>
                      {d.editable && (
                        <td>
                          {e.buyer_type ? <Badge tone="neutral">{BUYER_TYPE_LABELS[e.buyer_type]}</Badge> : <span className="muted">—</span>}
                          {e.buyer_type && e.buyer_type !== 'never' && e.used_pct_3m != null && (
                            <div className="muted small">3-month spent: {Math.round(e.used_pct_3m)}%</div>
                          )}
                        </td>
                      )}
                      <td>
                        <PermissionBadges e={e} />
                        {e.last_call ? (
                          <>
                            <div className="muted small">{formatDateTime(e.last_call.at)}</div>
                            {e.last_call.outcome ? (
                              <OutcomeBadge outcome={e.last_call.outcome} />
                            ) : (
                              <StatusBadge status={e.last_call.status} />
                            )}
                          </>
                        ) : (
                          <div className="muted small">Never called</div>
                        )}
                      </td>
                      <td className="row-actions stack">
                        <CallNowButton employee={e} onDone={reload} small />
                        {!e.do_not_call && (
                          <button type="button" className="btn btn-small btn-ghost-danger" onClick={() => setDnc({ employee: e, mode: 'add' })}>
                            Do not call
                          </button>
                        )}
                        {e.do_not_call && isAdmin && (
                          <button type="button" className="btn btn-small" onClick={() => setDnc({ employee: e, mode: 'remove' })}>
                            Remove do-not-call
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={d.page || page} pageSize={d.page_size || PAGE_SIZE} total={d.total} onPage={setPage} />
          </>
        )}
      </DataState>

      <ConfirmDialog
        open={bulk !== null}
        title={bulk ? `Turn calling ON for ${selected.size} employees?` : `Turn calling OFF for ${selected.size} employees?`}
        confirmLabel={bulk ? 'Turn calling ON' : 'Turn calling OFF'}
        tone={bulk ? 'good' : 'primary'}
        onCancel={() => setBulk(null)}
        onConfirm={async () => {
          const res = await api.patch('/employees/permissions', { employee_ids: [...selected], calling_enabled: bulk });
          notify(`Calling turned ${bulk ? 'ON' : 'OFF'} for ${res?.updated ?? selected.size} employees.`, 'good');
          setBulk(null);
          setSelected(new Set());
          reload();
        }}
      >
        <p>{selected.size} selected</p>
      </ConfirmDialog>

      {dnc && (
        <DncDialogs
          employee={dnc.employee}
          mode={dnc.mode}
          onClose={() => setDnc(null)}
          onDone={() => {
            setDnc(null);
            reload();
          }}
        />
      )}
    </>
  );
}
