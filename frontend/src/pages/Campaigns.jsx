import { useState } from 'react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useApp } from '../context/AppContext.jsx';
import { ActionError, Badge, BranchSelect, ConfirmDialog, DataState, Modal, PageHeader } from '../components/common.jsx';
import { formatDate, formatMoney, todayDhaka } from '../lib/format.js';

const TABS = [
  { key: 'active', label: 'Active' },
  { key: 'upcoming', label: 'Upcoming' },
  { key: 'ended', label: 'Ended' },
];
const TYPE_LABELS = { lottery: 'Lottery', flat_discount: 'Flat discount', other: 'Other' };
const BASIS_LABELS = { per_purchase: 'In one purchase', cumulative: 'Total over the campaign' };
const STATE_TONES = { active: 'good', upcoming: 'info', ended: 'neutral' };

function emptyForm(branchId) {
  return {
    name: '',
    branch_id: branchId || '',
    type: 'lottery',
    basis: 'cumulative',
    threshold: '',
    discount_amount: '',
    reward_text_bn: '',
    starts_on: todayDhaka(),
    ends_on: todayDhaka(30),
  };
}

function CampaignForm({ initial, editing, onClose, onSaved }) {
  const { branches } = useApp();
  const [form, setForm] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const body = {
      name: form.name.trim(),
      branch_id: form.branch_id,
      type: form.type,
      basis: form.basis,
      threshold: form.threshold === '' ? null : Number(form.threshold),
      discount_amount: form.type === 'flat_discount' ? Number(form.discount_amount) : null,
      reward_text_bn: form.reward_text_bn.trim(),
      starts_on: form.starts_on,
      ends_on: form.ends_on,
    };
    try {
      const saved = editing ? await api.patch(`/campaigns/${editing}`, body) : await api.post('/campaigns', body);
      onSaved(saved);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Modal open wide title={editing ? 'Edit campaign' : 'New campaign'} onClose={onClose}>
      <form onSubmit={submit} className="form-grid">
        <label className="field span-2">
          <span>Campaign name (for staff)</span>
          <input value={form.name} onChange={(e) => set('name', e.target.value)} required placeholder="e.g. January lottery" />
        </label>
        <label className="field">
          <span>Branch</span>
          <select value={form.branch_id} onChange={(e) => set('branch_id', e.target.value)} required disabled={Boolean(editing)}>
            <option value="">Choose a branch…</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="field">
          <legend>Type</legend>
          <div className="radio-row">
            {Object.entries(TYPE_LABELS).map(([k, v]) => (
              <label key={k} className="radio">
                <input type="radio" name="type" value={k} checked={form.type === k} onChange={() => set('type', k)} />
                {v}
              </label>
            ))}
          </div>
        </fieldset>
        {!(form.type === 'other' && form.threshold === '') && (
        <fieldset className="field span-2">
          <legend>In one purchase, or total over the campaign?</legend>
          <div className="radio-row">
            <label className="radio">
              <input type="radio" name="basis" checked={form.basis === 'per_purchase'} onChange={() => set('basis', 'per_purchase')} />
              In one purchase (one basket must reach the amount)
            </label>
            <label className="radio">
              <input type="radio" name="basis" checked={form.basis === 'cumulative'} onChange={() => set('basis', 'cumulative')} />
              Total over the campaign (spending adds up)
            </label>
          </div>
        </fieldset>
        )}
        <label className="field">
          <span>{form.type === 'other' ? 'Spend at least (৳, optional)' : 'Spend at least (৳)'}</span>
          <input
            type="number"
            min="1"
            step="1"
            value={form.threshold}
            onChange={(e) => set('threshold', e.target.value)}
            required={form.type !== 'other'}
          />
        </label>
        {form.type === 'flat_discount' ? (
          <label className="field">
            <span>Discount (৳ off)</span>
            <input
              type="number"
              min="1"
              step="1"
              value={form.discount_amount}
              onChange={(e) => set('discount_amount', e.target.value)}
              required
            />
          </label>
        ) : (
          <div />
        )}
        <label className="field span-2">
          <span>What Callia says (Bangla)</span>
          <textarea
            className="bn"
            rows={3}
            value={form.reward_text_bn}
            onChange={(e) => set('reward_text_bn', e.target.value)}
            required
            placeholder="যেমন: অফার চলাকালীন মোট ৩০০০ টাকার কেনাকাটা করলে লটারিতে অংশ নিতে পারবেন।"
          />
        </label>
        <label className="field">
          <span>Starts on</span>
          <input type="date" value={form.starts_on} onChange={(e) => set('starts_on', e.target.value)} required />
        </label>
        <label className="field">
          <span>Ends on</span>
          <input type="date" value={form.ends_on} min={form.starts_on} onChange={(e) => set('ends_on', e.target.value)} required />
        </label>
        <div className="span-2">
          <ActionError error={error} />
        </div>
        <div className="modal-actions span-2">
          <button type="button" className="btn" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Saving…' : editing ? 'Save changes' : 'Create campaign'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export default function Campaigns() {
  const { branchId, notify } = useApp();
  const [tab, setTab] = useState('active');
  const [form, setForm] = useState(null); // {initial, editing}
  const [stop, setStop] = useState(null);
  const { data, error, loading, reload } = useApi('/campaigns', { branch_id: branchId, state: tab });

  return (
    <>
      <PageHeader
        title="Campaigns"
        actions={
          <button type="button" className="btn btn-primary" onClick={() => setForm({ initial: emptyForm(branchId), editing: null })}>
            New campaign
          </button>
        }
      />
      <div className="toolbar">
        <BranchSelect />
        <div className="tabs" role="tablist">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={tab === t.key}
              className={`tab ${tab === t.key ? 'active' : ''}`}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>
      <DataState
        data={data}
        error={error}
        loading={loading}
        onRetry={reload}
        isEmpty={(d) => !d.length}
        emptyTitle={`No ${tab} campaigns`}
        emptyText={tab === 'active' ? 'Create one with “New campaign”.' : undefined}
      >
        {(list) => (
          <div className="card-list">
            {list.map((c) => (
              <div className="card campaign" key={c.id}>
                <div className="campaign-head">
                  <div>
                    <h2>{c.name}</h2>
                    <div className="muted small">
                      {c.branch_name} · {formatDate(c.starts_on)} – {formatDate(c.ends_on)}
                      {c.stopped_at && ' · stopped early'}
                    </div>
                  </div>
                  <Badge tone={STATE_TONES[c.state] || 'neutral'}>{c.state ? c.state[0].toUpperCase() + c.state.slice(1) : '—'}</Badge>
                </div>
                <div className="campaign-facts">
                  <span>{TYPE_LABELS[c.type] || c.type}</span>
                  {c.threshold != null && <span>{BASIS_LABELS[c.basis] || c.basis}</span>}
                  {c.threshold != null && <span>Spend {formatMoney(c.threshold)}</span>}
                  {c.type === 'flat_discount' && <span>{formatMoney(c.discount_amount)} off</span>}
                </div>
                {c.preview_bn && <p className="bn preview-text">“{c.preview_bn}”</p>}
                {c.state !== 'ended' && (
                  <div className="row-actions">
                    <button
                      type="button"
                      className="btn btn-small"
                      onClick={() =>
                        setForm({
                          editing: c.id,
                          initial: {
                            name: c.name,
                            branch_id: String(c.branch_id),
                            type: c.type,
                            basis: c.basis,
                            threshold: String(c.threshold ?? ''),
                            discount_amount: c.discount_amount !== null && c.discount_amount !== undefined ? String(c.discount_amount) : '',
                            reward_text_bn: c.reward_text_bn || '',
                            starts_on: c.starts_on,
                            ends_on: c.ends_on,
                          },
                        })
                      }
                    >
                      Edit
                    </button>
                    <button type="button" className="btn btn-small btn-ghost-danger" onClick={() => setStop(c)}>
                      Stop campaign
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </DataState>

      {form && (
        <CampaignForm
          initial={form.initial}
          editing={form.editing}
          onClose={() => setForm(null)}
          onSaved={() => {
            notify(form.editing ? 'Campaign saved.' : 'Campaign created.', 'good');
            setForm(null);
            reload();
          }}
        />
      )}
      <ConfirmDialog
        open={Boolean(stop)}
        title={`Stop “${stop?.name}”?`}
        confirmLabel="Stop campaign"
        tone="danger"
        onCancel={() => setStop(null)}
        onConfirm={async () => {
          await api.post(`/campaigns/${stop.id}/stop`);
          notify('Campaign stopped. Callia will no longer mention it.', 'info');
          setStop(null);
          reload();
        }}
      >
        <p>This cannot be undone.</p>
      </ConfirmDialog>
    </>
  );
}
