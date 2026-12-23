// Small shared pieces: loading / empty / error states, badges, pagination,
// confirm dialog, toasts, page header.
import { useEffect, useRef, useState } from 'react';
import {
  OUTCOME_LABELS,
  OUTCOME_TONES,
  STATUS_LABELS,
  STATUS_TONES,
  reasonText,
} from '../lib/format.js';
import { useApp } from '../context/AppContext.jsx';

export function Loading({ label = 'Loading…' }) {
  return (
    <div className="state state-loading" role="status">
      <span className="spinner" aria-hidden="true" /> {label}
    </div>
  );
}

export function Empty({ title = 'Nothing here yet', children }) {
  return (
    <div className="state state-empty">
      <strong>{title}</strong>
      {children && <div className="muted">{children}</div>}
    </div>
  );
}

export function ErrorBox({ error, onRetry }) {
  if (!error) return null;
  const message = reasonText(error.code, error.message);
  return (
    <div className="state state-error" role="alert">
      <div>
        <strong>Could not load this.</strong> {message}
      </div>
      {onRetry && (
        <button type="button" className="btn btn-small" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

// Inline message for a blocked or failed action.
export function ActionError({ error, onClose }) {
  if (!error) return null;
  return (
    <div className="alert alert-bad" role="alert">
      <span>{reasonText(error.code, error.message)}</span>
      {onClose && (
        <button type="button" className="link-btn" onClick={onClose} aria-label="Dismiss">
          ✕
        </button>
      )}
    </div>
  );
}

// Standard wrapper: shows loading only on first load, keeps old data while refreshing.
export function DataState({ loading, error, data, onRetry, isEmpty, emptyTitle, emptyText, children }) {
  if (error && !data) return <ErrorBox error={error} onRetry={onRetry} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;
  if (isEmpty && isEmpty(data)) return <Empty title={emptyTitle}>{emptyText}</Empty>;
  return (
    <>
      {error && <ErrorBox error={error} onRetry={onRetry} />}
      {children(data)}
    </>
  );
}

export function Badge({ tone = 'neutral', children, title }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      <span className="badge-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

export function StatusBadge({ status, label }) {
  if (!status) return <span className="muted">—</span>;
  return <Badge tone={STATUS_TONES[status] || 'neutral'}>{label || STATUS_LABELS[status] || status}</Badge>;
}

export function OutcomeBadge({ outcome }) {
  if (!outcome) return <span className="muted">—</span>;
  return <Badge tone={OUTCOME_TONES[outcome] || 'neutral'}>{OUTCOME_LABELS[outcome] || outcome}</Badge>;
}

export function PageHeader({ title, subtitle, actions }) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

export function Pagination({ page, pageSize, total, onPage }) {
  if (!total || total <= pageSize) return null;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="pagination">
      <span className="muted">
        {from}–{to} of {total}
      </span>
      <button type="button" className="btn btn-small" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        ← Previous
      </button>
      <span>
        Page {page} of {pages}
      </span>
      <button type="button" className="btn btn-small" disabled={page >= pages} onClick={() => onPage(page + 1)}>
        Next →
      </button>
    </div>
  );
}

// Confirmation dialog. `onConfirm` may be async; errors are shown inside the dialog.
export function ConfirmDialog({ open, title, children, confirmLabel = 'Confirm', tone = 'primary', onConfirm, onCancel, requireText }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [text, setText] = useState('');
  const ref = useRef(null);

  useEffect(() => {
    if (open) {
      setError(null);
      setBusy(false);
      setText('');
      setTimeout(() => ref.current?.focus(), 0);
    }
  }, [open]);

  if (!open) return null;
  const blocked = requireText && !text.trim();

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await onConfirm(requireText ? text.trim() : undefined);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onCancel()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <h2 id="confirm-title">{title}</h2>
        <div className="modal-body">{children}</div>
        {requireText && (
          <label className="field">
            <span>{requireText}</span>
            <input ref={ref} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
        )}
        <ActionError error={error} />
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onCancel} disabled={busy} ref={requireText ? undefined : ref}>
            Cancel
          </button>
          <button type="button" className={`btn btn-${tone}`} onClick={confirm} disabled={busy || blocked}>
            {busy ? 'Working…' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export function Modal({ open, title, children, onClose, wide }) {
  if (!open) return null;
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? 'modal-wide' : ''}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-head">
          <h2>{title}</h2>
          <button type="button" className="link-btn" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Toasts() {
  const { toasts, dismiss } = useApp();
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast toast-${t.tone}`}>
          <span>{t.message}</span>
          <button type="button" className="link-btn" onClick={() => dismiss(t.id)} aria-label="Dismiss">
            ✕
          </button>
        </div>
      ))}
    </div>
  );
}

// Branch filter used on list screens; the choice is shared across screens.
export function BranchSelect({ allowAll = true, label = 'Branch' }) {
  const { branches, branchId, setBranchId } = useApp();
  return (
    <label className="field field-inline">
      <span>{label}</span>
      <select value={branchId} onChange={(e) => setBranchId(e.target.value)}>
        {allowAll && <option value="">All branches</option>}
        {!allowAll && <option value="">Choose a branch…</option>}
        {branches.map((b) => (
          <option key={b.id} value={b.id}>
            {b.name}
            {b.company ? ` (${b.company})` : ''}
          </option>
        ))}
      </select>
    </label>
  );
}

export function SearchBox({ value, onChange, placeholder = 'Search…' }) {
  return (
    <label className="field field-inline field-grow">
      <span className="sr-only">Search</span>
      <input type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} />
    </label>
  );
}
