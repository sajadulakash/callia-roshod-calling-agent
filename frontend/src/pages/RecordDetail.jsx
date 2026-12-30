import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { ActionError, DataState, Empty, OutcomeBadge, PageHeader } from '../components/common.jsx';
import { formatDateTime, formatDuration } from '../lib/format.js';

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
  const [editing, setEditing] = useState(false);
  const audio = useRef(null);

  useEffect(() => {
    if (data) {
      setForm(fromReview(data.review));
      setEditing(!data.review);
    }
  }, [data]);

  const cancelEdit = () => {
    setForm(fromReview(data?.review));
    setSaveError(null);
    setEditing(!data?.review);
  };

  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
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
        notes: form.notes,
        line_flags: Object.entries(form.flags).map(([line, note]) => ({ line: Number(line), note })),
      });
      notify('Feedback saved.', 'good');
      setEditing(false);
      reload();
    } catch (e) {
      setSaveError(e);
    } finally {
      setSaving(false);
    }
  }

  async function clear() {
    if (!window.confirm('Delete this feedback?')) return;
    setSaving(true);
    try {
      await api.del(`/records/${encodeURIComponent(id)}/review`);
      setForm(EMPTY);
      notify('Feedback deleted.', 'info');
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
                            {(editing || flagged) && (
                              <button
                                type="button"
                                className={`flag-btn${flagged ? ' on' : ''}`}
                                onClick={() => editing && toggleFlag(i)}
                                disabled={!editing}
                                aria-pressed={flagged}
                              >
                                {flagged ? 'Flagged' : 'Flag'}
                              </button>
                            )}
                          </div>
                          <div className="turn-text bn">{l.message}</div>
                          {flagged && !editing && form.flags[i] && <p className="flag-note-view bn">{form.flags[i]}</p>}
                          {flagged && editing && (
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
                <h2>Review</h2>
                {editing ? (
                  <>
                    <label className="field">
                      <span>Feedback</span>
                      <textarea className="bn" rows={8} value={form.notes} onChange={(e) => set({ notes: e.target.value })} autoFocus={!!c.review} />
                    </label>
                    <p className="muted small">{Object.keys(form.flags).length} line(s) flagged</p>
                    <ActionError error={saveError} onClose={() => setSaveError(null)} />
                    <div className="form-actions">
                      {c.review && (
                        <button type="button" className="btn" disabled={saving} onClick={cancelEdit}>
                          Cancel
                        </button>
                      )}
                      <button type="button" className="btn btn-primary" disabled={saving} onClick={save}>
                        Save
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="field">
                      <span>Feedback</span>
                      {c.review?.notes ? <p className="feedback-view bn">{c.review.notes}</p> : <p className="muted">—</p>}
                    </div>
                    {Object.keys(form.flags).length > 0 && (
                      <p className="muted small">{Object.keys(form.flags).length} line(s) flagged</p>
                    )}
                    <ActionError error={saveError} onClose={() => setSaveError(null)} />
                    <div className="form-actions">
                      <button type="button" className="btn btn-danger-outline" disabled={saving} onClick={clear}>
                        Delete
                      </button>
                      <button type="button" className="btn btn-primary" onClick={() => setEditing(true)}>
                        Edit
                      </button>
                    </div>
                    {c.review?.reviewed_at && <p className="muted small">Saved {formatDateTime(c.review.reviewed_at)}</p>}
                  </>
                )}
              </section>
            </div>
          </>
        )}
      </DataState>
    </>
  );
}
