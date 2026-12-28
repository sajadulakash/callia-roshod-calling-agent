import { useEffect, useState } from 'react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { ActionError, Badge, ConfirmDialog, DataState, Modal, PageHeader } from '../components/common.jsx';
import { WEEKDAYS, formatClock, formatDateTime, formatNumber, formatTime } from '../lib/format.js';

// Calling controls: on/off switch, each branch's own days, hours and rules, capacity and cost.

const RULE_FIELDS = [
  { key: 'min_days_between_calls', label: 'Days between calls', min: 0, max: 365 },
  { key: 'no_answer_retries', label: 'Retries (no answer)', min: 0, max: 10 },
  { key: 'min_credit_left', label: 'Minimum credit left (৳)', min: 0 },
  { key: 'skip_if_spent_percent', label: 'Skip if spent (%)', min: 1, max: 100 },
  { key: 'attribution_days', label: 'Attribution window (days)', min: 1, max: 60 },
];

const ATTRIBUTION = RULE_FIELDS.find((f) => f.key === 'attribution_days');

const COST_FIELDS = [
  { key: 'max_simultaneous_calls', label: 'Simultaneous calls', min: 1, max: 15 },
  { key: 'max_call_seconds', label: 'Max call length (s)', min: 60, max: 900 },
  { key: 'monthly_credit_budget', label: 'Monthly credit budget', min: 1 },
  { key: 'plan_price_usd', label: 'ElevenLabs plan ($/month)', min: 0, step: '0.01' },
  { key: 'twilio_usd_per_minute', label: 'Twilio rate ($/min)', min: 0, step: '0.0001' },
  { key: 'usd_to_bdt', label: 'USD to BDT', min: 0, step: '0.01' },
  { key: 'monthly_minutes_alert', label: 'Monthly minutes alert', min: 0, optional: true },
];



function opensText(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const sameDay = new Date().toDateString() === d.toDateString();
  const day = d.toLocaleDateString('en-GB', { weekday: 'short', timeZone: 'Asia/Dhaka' });
  return sameDay ? formatTime(iso) : `${day} ${formatTime(iso)}`;
}

// ---------- 1. Calling now ----------
function CallingNow({ status, onChanged }) {
  const { notify } = useApp();
  const [confirmOn, setConfirmOn] = useState(false);
  const [busy, setBusy] = useState(false);
  const on = Boolean(status.master_switch);
  const auto = Boolean(status.auto_calling);

  const setAuto = async (value) => {
    try {
      await api.patch('/settings', { auto_calling: value });
      await onChanged();
    } catch (e) {
      notify(e.message, 'bad');
    }
  };

  const set = async (value) => {
    await api.patch('/settings', { master_switch: value });
    await onChanged();
    notify(value ? 'Calling on.' : 'Calling paused.', value ? 'good' : 'info');
  };

  const click = async () => {
    if (!on) return setConfirmOn(true);
    setBusy(true);
    try {
      await set(false);
    } catch (e) {
      notify(e.message, 'bad');
    } finally {
      setBusy(false);
    }
  };

  const notes = [];
  if (status.telephony === 'simulate') notes.push({ tone: 'info', text: 'Simulation mode' });
  if (status.calls_enabled === false) notes.push({ tone: 'warn', text: 'Real calls disabled' });
  if (status.worker_ok === false) notes.push({ tone: 'bad', text: 'Calling engine offline' });
  if (status.roshod_ok === false) notes.push({ tone: 'bad', text: 'Roshod data unavailable' });
  if (status.over_budget) notes.push({ tone: 'bad', text: 'Credit budget used up' });
  else if (status.credits_warning) notes.push({ tone: 'warn', text: 'Over 80% of credits used' });

  return (
    <section className="card control-bar">
      <button
        type="button"
        className={`master-switch ${on ? 'is-on' : 'is-off'}`}
        onClick={click}
        disabled={busy}
        aria-pressed={on}
      >
        <span className="switch-track" aria-hidden="true">
          <span className="switch-knob" />
        </span>
        <span className="switch-text">{on ? 'Calling ON' : 'Calling paused'}</span>
      </button>
      <label className="check">
        <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
        <span>Auto-calling</span>
      </label>
      {notes.map((n) => (
        <span key={n.text} className={`pill pill-${n.tone}`}>
          {n.text}
        </span>
      ))}
      <ConfirmDialog
        open={confirmOn}
        title="Start calling?"
        confirmLabel="Start"
        tone="good"
        onCancel={() => setConfirmOn(false)}
        onConfirm={async () => {
          await set(true);
          setConfirmOn(false);
        }}
      />
    </section>
  );
}

function BreaksEditor({ value, onChange, disabled }) {
  const list = value || [];
  const setBlock = (i, k, v) => onChange(list.map((b, j) => (j === i ? { ...b, [k]: v } : b)));
  return (
    <>
      {list.length === 0 && <p className="muted">No breaks.</p>}
      {list.map((b, i) => (
        <div className="form-row" key={i}>
          <label className="field">
            <span>Day</span>
            <select value={b.weekday} disabled={disabled} onChange={(e) => setBlock(i, 'weekday', Number(e.target.value))}>
              {WEEKDAYS.map((d, n) => (
                <option key={d} value={n}>
                  {d}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>From</span>
            <input type="time" value={b.start} disabled={disabled} onChange={(e) => setBlock(i, 'start', e.target.value)} required />
          </label>
          <label className="field">
            <span>To</span>
            <input type="time" value={b.end} disabled={disabled} onChange={(e) => setBlock(i, 'end', e.target.value)} required />
          </label>
          {!disabled && (
            <button type="button" className="btn btn-small btn-ghost-danger align-end" onClick={() => onChange(list.filter((_, j) => j !== i))}>
              Remove
            </button>
          )}
        </div>
      ))}
      {!disabled && (
        <button type="button" className="btn btn-small" onClick={() => onChange([...list, { weekday: 4, start: '12:30', end: '14:30' }])}>
          Add a break
        </button>
      )}
    </>
  );
}


// A section with its own Save button that only sends its own settings.
function SectionForm({ title, initial, keys, canEdit, onSaved, children }) {
  const pick = (s) => Object.fromEntries(keys.map((k) => [k, s[k]]));
  const [values, setValues] = useState(() => pick(initial));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!dirty) setValues(pick(initial));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial]);

  const set = (k, v) => {
    setDirty(true);
    setValues((x) => ({ ...x, [k]: v }));
  };

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await api.patch('/settings', values);
      setDirty(false);
      onSaved(saved, title);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card" onSubmit={submit}>
      <h2>{title}</h2>
      {children(values, set, !canEdit)}
      <ActionError error={error} onClose={() => setError(null)} />
      {canEdit && (
        <div className="form-actions">
          <button
            type="button"
            className="btn"
            disabled={busy || !dirty}
            onClick={() => {
              setValues(pick(initial));
              setDirty(false);
            }}
          >
            Undo changes
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy || !dirty}>
            {busy ? 'Saving…' : 'Save'}
          </button>
        </div>
      )}
    </form>
  );
}

function NumberFields({ fields, values, set, disabled, cols = 2 }) {
  return (
    <div className={cols === 3 ? 'form-grid form-grid-3' : 'form-grid'}>
      {fields.map((f) => (
        <label className="field" key={f.key}>
          <span>{f.label}</span>
          <input
            type="number"
            min={f.min}
            max={f.max}
            step={f.step || '1'}
            disabled={disabled}
            value={values[f.key] ?? ''}
            onChange={(e) => set(f.key, e.target.value === '' ? (f.optional ? null : '') : Number(e.target.value))}
          />
        </label>
      ))}
    </div>
  );
}

// ---------- Branches: each branch has its own days, hours and rules ----------
const DAY_ORDER = [5, 6, 0, 1, 2, 3, 4]; // Saturday first, as in Bangladesh
const SHORT_DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const BRANCH_RULES = RULE_FIELDS.filter((f) => f.key !== 'attribution_days');

function effectiveFor(settings, branchId) {
  const own = settings.branch_overrides?.[branchId] || {};
  const pick = (k, fallback) => (own[k] !== undefined ? own[k] : settings[k] ?? fallback);
  return {
    own,
    calling_days: pick('calling_days', [0, 1, 2, 3, 4, 5, 6]),
    calling_hours: pick('calling_hours', { start: '09:00', end: '21:00' }),
    blocked_periods: pick('blocked_periods', []),
    ...Object.fromEntries(BRANCH_RULES.map((f) => [f.key, pick(f.key, '')])),
  };
}

function daysText(days) {
  if (!days || days.length === 7) return 'Every day';
  const idx = DAY_ORDER.map((d) => days.includes(d));
  const first = idx.indexOf(true);
  const last = idx.lastIndexOf(true);
  const run = idx.slice(first, last + 1).every(Boolean);
  if (run && last - first >= 2) return `${SHORT_DAYS[DAY_ORDER[first]]} – ${SHORT_DAYS[DAY_ORDER[last]]}`;
  return DAY_ORDER.filter((d) => days.includes(d)).map((d) => SHORT_DAYS[d]).join(', ');
}

async function saveBranch(settings, branchId, patch) {
  const all = { ...(settings.branch_overrides || {}) };
  const mine = { ...(all[branchId] || {}), ...patch };
  if (!mine.calling_paused) delete mine.calling_paused;
  all[branchId] = mine;
  return api.patch('/settings', { branch_overrides: all });
}

function BranchSettings({ branch, settings, onClose, onSaved }) {
  const eff = effectiveFor(settings, branch.id);
  const [v, setV] = useState(eff);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k, x) => setV((o) => ({ ...o, [k]: x }));
  const toggleDay = (d) =>
    set('calling_days', v.calling_days.includes(d) ? v.calling_days.filter((x) => x !== d) : [...v.calling_days, d]);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const patch = {
        calling_days: v.calling_days,
        calling_hours: v.calling_hours,
        blocked_periods: (v.blocked_periods || []).map((b) => ({ weekday: Number(b.weekday), start: b.start, end: b.end })),
      };
      BRANCH_RULES.forEach((f) => {
        if (v[f.key] !== '' && v[f.key] !== null) patch[f.key] = Number(v[f.key]);
      });
      const saved = await saveBranch(settings, branch.id, patch);
      onSaved(saved, branch.name);
      onClose();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open wide title={branch.name} onClose={onClose}>
      <form onSubmit={submit}>
        <h3>Calling days</h3>
        <div className="day-picker">
          {DAY_ORDER.map((d) => (
            <label key={d} className={`day-chip ${v.calling_days.includes(d) ? 'on' : ''}`}>
              <input type="checkbox" checked={v.calling_days.includes(d)} onChange={() => toggleDay(d)} />
              {SHORT_DAYS[d]}
            </label>
          ))}
        </div>

        <h3>Calling hours</h3>
        <div className="form-row">
          <label className="field">
            <span>Start</span>
            <input type="time" value={v.calling_hours.start} onChange={(e) => set('calling_hours', { ...v.calling_hours, start: e.target.value })} required />
          </label>
          <label className="field">
            <span>End</span>
            <input type="time" value={v.calling_hours.end} onChange={(e) => set('calling_hours', { ...v.calling_hours, end: e.target.value })} required />
          </label>
        </div>

        <h3>No-call breaks</h3>
        <BreaksEditor value={v.blocked_periods} onChange={(x) => set('blocked_periods', x)} />

        <h3>Rules</h3>
        <div className="form-grid">
          {BRANCH_RULES.map((f) => (
            <label className="field" key={f.key}>
              <span>{f.label}</span>
              <input type="number" min={f.min} max={f.max} value={v[f.key] ?? ''} onChange={(e) => set(f.key, e.target.value)} />
            </label>
          ))}
        </div>

        <ActionError error={error} onClose={() => setError(null)} />
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy || !v.calling_days.length || v.calling_hours.start >= v.calling_hours.end}
          >
            {busy ? 'Saving…' : 'Save'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function Branches({ settings, branches, status, onSaved }) {
  const { notify } = useApp();
  const [open, setOpen] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const liveById = Object.fromEntries((status?.branches || []).map((b) => [b.id, b]));

  const togglePause = async (b, paused) => {
    setBusyId(b.id);
    try {
      const saved = await saveBranch(settings, b.id, { calling_paused: !paused });
      onSaved(saved, null);
      notify(paused ? `${b.name} on.` : `${b.name} paused.`, 'good');
    } catch (e) {
      notify(e.message, 'bad');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section className="card">
      <h2>Branches</h2>
      <div className="table-wrap">
        <table className="table branch-table">
          <thead>
            <tr>
              <th>Branch</th>
              <th>Calling</th>
              <th>Days</th>
              <th>Hours</th>
              <th>Now</th>
              <th aria-label="Settings" />
            </tr>
          </thead>
          <tbody>
            {branches.map((b) => {
              const eff = effectiveFor(settings, b.id);
              const paused = Boolean(eff.own.calling_paused);
              const live = liveById[b.id];
              return (
                <tr key={b.id} className="row-click" onClick={() => setOpen(b)}>
                  <td>
                    <strong>{b.name}</strong>
                    {b.company && <div className="muted small">{b.company}</div>}
                  </td>
                  <td onClick={(e) => e.stopPropagation()}>
                    <button
                      type="button"
                      className={`master-switch switch-sm ${paused ? 'is-off' : 'is-on'}`}
                      onClick={() => togglePause(b, paused)}
                      disabled={busyId === b.id}
                      aria-pressed={!paused}
                      aria-label={`Calling at ${b.name}`}
                    >
                      <span className="switch-track" aria-hidden="true">
                        <span className="switch-knob" />
                      </span>
                      <span className="switch-text">{paused ? 'Paused' : 'On'}</span>
                    </button>
                  </td>
                  <td>{daysText(eff.calling_days)}</td>
                  <td>
                    {formatClock(eff.calling_hours.start)} – {formatClock(eff.calling_hours.end)}
                  </td>
                  <td>
                    {paused ? (
                      <Badge tone="warn">Paused</Badge>
                    ) : live?.open_now ? (
                      <Badge tone="good">Open</Badge>
                    ) : live ? (
                      <Badge tone="neutral">Opens {opensText(live.next_opening)}</Badge>
                    ) : null}
                  </td>
                  <td className="row-actions">
                    <button type="button" className="btn btn-small" onClick={(e) => { e.stopPropagation(); setOpen(b); }}>
                      Settings
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {open && <BranchSettings branch={open} settings={settings} onClose={() => setOpen(null)} onSaved={onSaved} />}
    </section>
  );
}

// ---------- 5. Cost ----------
function CostSummary({ status }) {
  return (
    <div className="stats">
      <div className="stat">
        <div className="stat-label">Cost per minute</div>
        <div className="stat-value">{status.cost_per_minute_bdt == null ? '—' : `৳${formatNumber(status.cost_per_minute_bdt)}`}</div>
        {status.cost_per_minute_usd != null && <div className="stat-note">${status.cost_per_minute_usd}</div>}
      </div>
      <div className="stat">
        <div className="stat-label">Per 2-min call</div>
        <div className="stat-value">{status.cost_two_minute_call_bdt == null ? '—' : `৳${formatNumber(status.cost_two_minute_call_bdt)}`}</div>
      </div>
      <div className="stat">
        <div className="stat-label">Credits per minute</div>
        <div className="stat-value">{formatNumber(status.credits_per_minute)}</div>
        <div className="stat-note">{status.credits_per_minute_measured ? 'Measured' : 'Estimate'}</div>
      </div>
      <div className="stat">
        <div className="stat-label">Minutes this month</div>
        <div className="stat-value">{formatNumber(status.talk_minutes_month)}</div>
      </div>
    </div>
  );
}

export default function CallSettings() {
  const { live, notify, status, reloadStatus, branches } = useApp();
  const { data, error, loading, reload, setData } = useApi('/settings', undefined, { deps: [live.ticks.settings] });

  const saved = (s, what) => {
    if (s) setData(s);
    if (what) notify(`${what} saved.`, 'good');
    reloadStatus();
  };

  return (
    <>
      <PageHeader title="Call settings" />
      {status ? <CallingNow status={status} onChanged={reloadStatus} /> : null}
      <DataState data={data} error={error} loading={loading} onRetry={reload}>
        {(s) => (
          <>
            <Branches settings={s} branches={branches} status={status} onSaved={saved} />

            <SectionForm
              title="Capacity and cost"
              initial={s}
              keys={[...COST_FIELDS.map((f) => f.key), 'attribution_days', 'stop_at_budget']}
              canEdit
              onSaved={saved}
            >
              {(v, set, disabled) => (
                <>
                  {status && <CostSummary status={status} />}
                  <NumberFields fields={[...COST_FIELDS, ATTRIBUTION]} values={v} set={set} disabled={disabled} cols={3} />
                  <label className="check">
                    <input type="checkbox" checked={Boolean(v.stop_at_budget)} disabled={disabled} onChange={(e) => set('stop_at_budget', e.target.checked)} />
                    <span>Stop calls when budget is used up</span>
                  </label>
                </>
              )}
            </SectionForm>
          </>
        )}
      </DataState>
    </>
  );
}
