import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { ActionError, DataState, Empty, OutcomeBadge, PageHeader } from '../components/common.jsx';
import { RATING_LABELS, REVIEW_TAG_LABELS, formatDateTime, formatDuration } from '../lib/format.js';

const EMPTY = { rating: null, tags: [], notes: '', flags: {} };

function fromReview(r) {
  if (!r) return EMPTY;
  const flags = {};
  (r.line_flags || []).forEach((f) => {
    flags[f.line] = f.note || '';
  });
  return { rating: r.rating, tags: r.tags || [], notes: r.notes || '', flags };
}

export default function RecordDetail() {
  const { id } = useParams();
  const { notify } = useApp();
  const { data, error, loading, reload } = useApi(`/records/${encodeURIComponent(id)}`);
  const [form, setForm] = useState(EMPTY);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);
  const audio = useRef(null);

  useEffect(() => {
    if (data) setForm(fromReview(data.review));
  }, [data]);

  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const toggleTag = (t) => set({ tags: form.tags.includes(t) ? form.tags.filter((x) => x !== t) : [...form.tags, t] });
  const toggleFlag = (i) => {
    const flags = { ...form.flags };
    if (i in flags) delete flags[i];
    else flags[i] = '';
    set({ flags });
  };
  const seek = (secs) => {
    if (audio.current && secs !== null && secs !== undefined) {
      audio.current.currentTime = secs;
      audio.current.play().catch(() => {});
    }
  };

  async function save() {
    setSaving(true);
    setSaveError(null);
    try {
      await api.put(`/records/${encodeURIComponent(id)}/review`, {
        rating: form.rating,
        tags: form.tags,
        notes: form.notes,
        line_flags: Object.entries(form.flags).map(([line, note]) => ({ line: Number(line), note })),
      });
      notify('Feedback saved.', 'good');
      reload();
    } catch (e) {
      setSaveError(e);
    } finally {
      setSaving(false);
    }
  }

  async function clear() {
    setSaving(true);
    try {
      await api.del(`/records/${encodeURIComponent(id)}/review`);
      setForm(EMPTY);
      notify('Feedback cleared.', 'info');
      reload();
    } catch (e) {
      setSaveError(e);
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <p className="breadcrumb">
        <Link to="/records">← Records</Link>
      </p>
      <DataState data={data} error={error} loading={loading} onRetry={reload}>
        {(c) => (
          <>
            <PageHeader
              title={<span className="bn">{c.employee_name}</span>}
              subtitle={`${c.branch_name} · ${formatDateTime(c.dialled_at || c.queued_at)} · ${formatDuration(c.duration_secs)}`}
              actions={
                <>
                  <OutcomeBadge outcome={c.outcome} />
                  <Link className="btn" to={`/calls/${c.id}`}>
                    Open call
                  </Link>
                </>
              }
            />
            <section className="card record-player">
              {c.recording?.status === 'saved' ? (
                <audio ref={audio} controls preload="metadata" src={`/api/records/${encodeURIComponent(c.id)}/audio`} />
              ) : (
                <p className="muted">{c.recording?.status === 'missing' ? 'No recording for this call.' : 'Recording is processing.'}</p>
              )}
            </section>
            <div className="review-layout">
              <section className="card">
                <h2>Transcript</h2>
                {!c.transcript?.length ? (
                  <Empty title="No transcript" />
                ) : (
                  <ol className="transcript">
                    {c.transcript.map((l, i) => {
                      const flagged = i in form.flags;
                      const agent = l.role === 'agent';
                      return (
                        <li key={i} className={`turn turn-${agent ? 'agent' : 'user'}${flagged ? ' turn-flagged' : ''}`}>
                          <div className="turn-who">
                            {agent ? 'Callia' : 'Employee'}
                            {l.time_in_call_secs !== undefined && l.time_in_call_secs !== null && (
                              <button type="button" className="link-btn small" onClick={() => seek(l.time_in_call_secs)}>
                                {formatDuration(l.time_in_call_secs)}
                              </button>
                            )}
                            <button
                              type="button"
                              className={`flag-btn${flagged ? ' on' : ''}`}
                              onClick={() => toggleFlag(i)}
                              aria-pressed={flagged}
                            >
                              {flagged ? 'Flagged' : 'Flag'}
                            </button>
                          </div>
                          <div className="turn-text bn">{l.message}</div>
                          {flagged && (
                            <textarea
                              className="flag-note bn"
                              rows={2}
                              value={form.flags[i]}
                              placeholder="What was wrong / what to say"
                              onChange={(e) => set({ flags: { ...form.flags, [i]: e.target.value } })}
                            />
                          )}
                        </li>
                      );
                    })}
                  </ol>
                )}
              </section>
              <section className="card review-panel">
                <h2>Feedback</h2>
                <div className="field">
                  <span>Rating</span>
                  <div className="segmented">
                    {Object.entries(RATING_LABELS).map(([k, v]) => (
                      <button
                        type="button"
                        key={k}
                        className={`seg seg-${k}${form.rating === k ? ' on' : ''}`}
                        aria-pressed={form.rating === k}
                        onClick={() => set({ rating: form.rating === k ? null : k })}
                      >
                        {v}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="field">
                  <span>Issues</span>
                  <div className="chips">
                    {Object.entries(REVIEW_TAG_LABELS).map(([k, v]) => (
                      <button
                        type="button"
                        key={k}
                        className={`chip${form.tags.includes(k) ? ' on' : ''}`}
                        aria-pressed={form.tags.includes(k)}
                        onClick={() => toggleTag(k)}
                      >
                        {v}
                      </button>
                    ))}
                  </div>
                </div>
                <label className="field">
                  <span>Notes</span>
                  <textarea className="bn" rows={5} value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
                </label>
                <p className="muted small">{Object.keys(form.flags).length} line(s) flagged</p>
                <ActionError error={saveError} onClose={() => setSaveError(null)} />
                <div className="form-actions">
                  <button type="button" className="btn btn-primary" disabled={saving} onClick={save}>
                    Save
                  </button>
                  {c.review && (
                    <button type="button" className="btn" disabled={saving} onClick={clear}>
                      Clear
                    </button>
                  )}
                </div>
                {c.review?.reviewed_at && <p className="muted small">Saved {formatDateTime(c.review.reviewed_at)}</p>}
              </section>
            </div>
          </>
        )}
      </DataState>
    </>
  );
}
