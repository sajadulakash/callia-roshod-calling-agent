import { useState } from 'react';
import { api } from '../api/client.js';
import { useApp } from '../context/AppContext.jsx';
import { ConfirmDialog } from './common.jsx';
import { reasonText } from '../lib/format.js';

// "Call now": puts the employee at the front of the queue.
// Blocked reasons come back from the server as {code, message} and are shown in the dialog.
export default function CallNowButton({ employee, small = true, onDone }) {
  const { notify } = useApp();
  const [open, setOpen] = useState(false);
  const blocked = employee?.do_not_call;

  return (
    <>
      <button
        type="button"
        className={`btn btn-primary ${small ? 'btn-small' : ''}`}
        onClick={() => setOpen(true)}
        disabled={blocked}
        title={blocked ? 'This employee asked not to be called.' : 'Call this employee next'}
      >
        Call now
      </button>
      <ConfirmDialog
        open={open}
        title={`Call ${employee?.name || 'this employee'} now?`}
        confirmLabel="Call now"
        onCancel={() => setOpen(false)}
        onConfirm={async () => {
          const res = await api.post('/calls', { employee_id: employee.id });
          setOpen(false);
          notify(`${employee.name} is first in the queue.`, 'good');
          (res?.warnings || []).forEach((w) => notify(`Note: ${reasonText(w.code, w.message)}`, 'warn', 10000));
          onDone?.(res);
        }}
      >
        <p>{employee?.name}</p>
        {employee?.eligibility && !employee.eligibility.ok && (
          <p className="alert alert-warn">{reasonText(employee.eligibility.reason, employee.eligibility.message)}</p>
        )}
      </ConfirmDialog>
    </>
  );
}
