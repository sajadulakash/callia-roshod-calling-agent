import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useApi } from '../hooks/useApi.js';
import { useLive } from '../hooks/useLive.js';

// App-wide state for logged-in screens:
// - branch filter (kept in localStorage, so it stays set between screens and visits)
// - branch list
// - live-update ticks from the WebSocket
// - server status (master switch, live count, warnings)
// - toast messages
const AppContext = createContext(null);
const BRANCH_KEY = 'callia.branch_id';

export function AppProvider({ children }) {
  const [branchId, setBranchIdState] = useState(() => localStorage.getItem(BRANCH_KEY) || '');
  const setBranchId = useCallback((id) => {
    setBranchIdState(id || '');
    if (id) localStorage.setItem(BRANCH_KEY, id);
    else localStorage.removeItem(BRANCH_KEY);
  }, []);

  const live = useLive(true);
  const branches = useApi('/branches');
  const status = useApi('/status', undefined, { deps: [live.ticks.status, live.ticks.settings, live.ticks.calls], interval: 30000 });

  // Drop a stored branch that no longer exists.
  useEffect(() => {
    if (branchId && Array.isArray(branches.data) && !branches.data.some((b) => String(b.id) === String(branchId))) {
      setBranchId('');
    }
  }, [branches.data, branchId, setBranchId]);

  const [toasts, setToasts] = useState([]);
  const nextId = useRef(1);
  const dismiss = useCallback((id) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const notify = useCallback(
    (message, tone = 'info', ms = 6000) => {
      const id = nextId.current++;
      setToasts((t) => [...t, { id, message, tone }]);
      if (ms) setTimeout(() => dismiss(id), ms);
    },
    [dismiss],
  );

  const branchName = useMemo(() => {
    const b = (branches.data || []).find((x) => String(x.id) === String(branchId));
    return b ? b.name : '';
  }, [branches.data, branchId]);

  const value = {
    branchId,
    setBranchId,
    branchName,
    branches: branches.data || [],
    branchesError: branches.error,
    live,
    status: status.data,
    statusError: status.error,
    reloadStatus: status.reload,
    toasts,
    notify,
    dismiss,
  };
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp() {
  return useContext(AppContext);
}
