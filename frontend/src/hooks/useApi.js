import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api/client.js';

// Loads GET `path` with `params`. Refetches when they change.
// `deps` lets callers force a reload (e.g. a live-update counter).
// Returns {data, error, loading, reload}. Previous data stays visible while reloading.
export function useApi(path, params, { enabled = true, deps = [], interval = 0 } = {}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(Boolean(enabled && path));
  const key = JSON.stringify(params || {});
  const seq = useRef(0);

  const load = useCallback(async () => {
    if (!enabled || !path) {
      setLoading(false);
      return;
    }
    const id = ++seq.current;
    setLoading(true);
    try {
      const result = await api.get(path, params);
      if (id === seq.current) {
        setData(result);
        setError(null);
      }
    } catch (e) {
      if (id === seq.current) setError(e);
    } finally {
      if (id === seq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, key, enabled]);

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, ...deps]);

  useEffect(() => {
    if (!interval || !enabled) return undefined;
    const t = setInterval(load, interval);
    return () => clearInterval(t);
  }, [interval, enabled, load]);

  return { data, error, loading, reload: load, setData };
}

// Runs a write action, tracking busy/error state.
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const run = useCallback(async (fn) => {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e);
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, setError, run };
}

// A value that ticks every second (for running timers).
export function useNow(intervalMs = 1000) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

// Debounces a value.
export function useDebounced(value, ms = 400) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}
