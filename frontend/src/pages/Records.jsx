import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi, useDebounced } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { Badge, BranchSelect, DataState, OutcomeBadge, PageHeader, Pagination, SearchBox } from '../components/common.jsx';
import { RATING_LABELS, RATING_TONES, REVIEW_TAG_LABELS, formatDateTime, formatDuration, todayDhaka } from '../lib/format.js';

const PAGE_SIZE = 25;
const REVIEW_FILTERS = [
  ['', 'All'],
  ['unreviewed', 'Not reviewed'],
  ['reviewed', 'Reviewed'],
  ['good', 'Good'],
  ['needs_fix', 'Needs fixing'],
  ['bad', 'Bad'],
];
const AUDIO_LABELS = { saved: 'Recorded', pending: 'Processing', missing: 'No audio' };
const AUDIO_TONES = { saved: 'good', pending: 'neutral', missing: 'neutral' };

export default function Records() {
  const { branchId, live } = useApp();
  const [search, setSearch] = useState('');
  const q = useDebounced(search, 350);
  const [review, setReview] = useState('unreviewed');
  const [from, setFrom] = useState(todayDhaka(-30));
  const [to, setTo] = useState(todayDhaka());
  const [page, setPage] = useState(1);

  useEffect(() => setPage(1), [branchId, q, review, from, to]);

  const filters = { branch_id: branchId, search: q, review, from, to };
  const exportQuery = new URLSearchParams(
    Object.entries(filters).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== 'unreviewed'),
  ).toString();

  const { data, error, loading, reload } = useApi(
    '/records',
    { ...filters, page, page_size: PAGE_SIZE },
    { deps: [live.ticks.calls] },
  );

  return (
    <>
      <PageHeader title="Records" />
      <div className="toolbar">
        <BranchSelect />
        <SearchBox value={search} onChange={setSearch} placeholder="Search name, ID or notes…" />
        <label className="field field-inline">
          <span>Review</span>
          <select value={review} onChange={(e) => setReview(e.target.value)}>
            {REVIEW_FILTERS.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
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
        <a className="btn btn-excel toolbar-end" href={`/api/records/export${exportQuery ? `?${exportQuery}` : ''}`} download>
          Export feedback
        </a>
      </div>
      <DataState
        data={data}
        error={error}
        loading={loading}
        onRetry={reload}
        isEmpty={(d) => !d.items?.length}
        emptyTitle="No calls found"
        emptyText="Try a wider date range or another review filter."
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
                    <th>Outcome</th>
                    <th>Audio</th>
                    <th>Review</th>
                    <th>Summary</th>
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((c) => (
                    <tr key={c.id}>
                      <td className="nowrap">
                        <Link to={`/records/${c.id}`}>{formatDateTime(c.dialled_at || c.queued_at)}</Link>
                        <div className="muted small">{formatDuration(c.duration_secs)}</div>
                      </td>
                      <td className="bn">{c.employee_name}</td>
                      <td className="cell-branch" title={c.branch_name}>
                        {c.branch_name}
                      </td>
                      <td>
                        <OutcomeBadge outcome={c.outcome} />
                      </td>
                      <td>
                        <Badge tone={AUDIO_TONES[c.recording?.status] || 'neutral'}>
                          {AUDIO_LABELS[c.recording?.status] || '—'}
                        </Badge>
                      </td>
                      <td>
                        {c.review?.rating ? (
                          <Badge tone={RATING_TONES[c.review.rating]}>{RATING_LABELS[c.review.rating]}</Badge>
                        ) : c.review ? (
                          <Badge>Reviewed</Badge>
                        ) : (
                          <Link className="btn btn-small" to={`/records/${c.id}`}>
                            Review
                          </Link>
                        )}
                        {c.review && (c.review.tags?.length > 0 || c.review.line_flags?.length > 0) && (
                          <div className="muted small">
                            {[
                              ...c.review.tags.map((t) => REVIEW_TAG_LABELS[t] || t),
                              c.review.line_flags.length ? `${c.review.line_flags.length} flagged` : null,
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </div>
                        )}
                      </td>
                      <td className="bn summary-cell">
                        <Link to={`/records/${c.id}`} className="plain-link">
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
