import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi, useDebounced } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import {
  BranchSelect,
  DataState,
  OutcomeBadge,
  PageHeader,
  Pagination,
  SearchBox,
  StatusBadge,
} from '../components/common.jsx';
import { OUTCOME_LABELS, SOURCE_LABELS, STATUS_LABELS, formatDateTime, formatDuration, todayDhaka } from '../lib/format.js';

const PAGE_SIZE = 25;
const STATUSES = ['completed', 'no_answer', 'declined', 'cancelled', 'ended_by_staff', 'failed', 'queued', 'ringing', 'in_progress'];

export default function Calls() {
  const { branchId, live } = useApp();
  const [search, setSearch] = useState('');
  const q = useDebounced(search, 350);
  const [status, setStatus] = useState('');
  const [outcome, setOutcome] = useState('');
  const [from, setFrom] = useState(todayDhaka(-30));
  const [to, setTo] = useState(todayDhaka());
  const [page, setPage] = useState(1);

  useEffect(() => setPage(1), [branchId, q, status, outcome, from, to]);

  const filters = { branch_id: branchId, search: q, status, outcome, from, to };
  const exportQuery = new URLSearchParams(
    Object.entries(filters).filter(([, v]) => v !== undefined && v !== null && v !== ''),
  ).toString();

  const { data, error, loading, reload } = useApi(
    '/calls',
    { branch_id: branchId, search: q, status, outcome, from, to, page, page_size: PAGE_SIZE },
    { deps: [live.ticks.calls] },
  );

  return (
    <>
      <PageHeader title="Call history" />
      <div className="toolbar">
        <BranchSelect />
        <SearchBox value={search} onChange={setSearch} placeholder="Search name or ID…" />
        <label className="field field-inline">
          <span>Status</span>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {STATUS_LABELS[s]}
              </option>
            ))}
          </select>
        </label>
        <label className="field field-inline">
          <span>Outcome</span>
          <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">Any</option>
            {Object.entries(OUTCOME_LABELS).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label className="field field-inline">
          <span>From</span>
          <input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label className="field field-inline">
          <span>To</span>
          <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} />
        </label>
        <a
          className={`btn btn-excel toolbar-end${data?.total ? '' : ' disabled'}`}
          href={`/api/calls/export${exportQuery ? `?${exportQuery}` : ''}`}
          download
          aria-disabled={!data?.total}
          onClick={(e) => !data?.total && e.preventDefault()}
        >
          Export Excel
        </a>
      </div>
      <DataState
        data={data}
        error={error}
        loading={loading}
        onRetry={reload}
        isEmpty={(d) => !d.items?.length}
        emptyTitle="No calls found"
        emptyText="Try a wider date range or fewer filters."
      >
        {(d) => (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Employee</th>
                    <th>Branch</th>
                    <th>Started by</th>
                    <th>Result</th>
                    <th>Summary</th>
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((c) => (
                    <tr key={c.id}>
                      <td className="nowrap">
                        <Link to={`/calls/${c.id}`}>{formatDateTime(c.dialled_at || c.queued_at)}</Link>
                        <div className="muted small">{formatDuration(c.duration_secs)}</div>
                      </td>
                      <td>
                        <Link to={`/employees/${encodeURIComponent(c.employee_id)}`} className="bn">
                          {c.employee_name}
                        </Link>
                        <div className="muted small">{c.phone_masked}</div>
                      </td>
                      <td className="cell-branch" title={c.branch_name}>{c.branch_name}</td>
                      <td>{SOURCE_LABELS[c.source] || c.source}</td>
                      <td>
                        <div className="badge-stack">
                          <StatusBadge status={c.status} label={c.status_label} />
                          {c.outcome && <OutcomeBadge outcome={c.outcome} />}
                        </div>
                        {c.status_reason && <div className="muted small">{c.status_reason}</div>}
                      </td>
                      <td className="bn summary-cell">
                        <Link to={`/calls/${c.id}`} className="plain-link">
                          {c.summary_bn || <span className="muted">Open</span>}
                        </Link>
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
    </>
  );
}
