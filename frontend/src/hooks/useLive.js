import { useEffect, useRef, useState } from 'react';

// Connects to /api/ws/live. Each message {type} bumps a counter for that type,
// which screens pass to useApi as a dependency to refetch.
// While the socket is down, `connected` is false and a 3-second poll tick bumps
// every counter so screens keep refreshing ("Reconnecting…").
const TYPES = ['calls', 'queue', 'settings', 'status'];

export function useLive(enabled = true) {
  const [ticks, setTicks] = useState({ calls: 0, queue: 0, settings: 0, status: 0 });
  const [connected, setConnected] = useState(false);
  const [everConnected, setEverConnected] = useState(false);
  const wsRef = useRef(null);
  const retryRef = useRef(null);
  const pollRef = useRef(null);
  const stopped = useRef(false);

  useEffect(() => {
    if (!enabled) return undefined;
    stopped.current = false;
    let attempt = 0;

    const bumpAll = () => setTicks((t) => Object.fromEntries(TYPES.map((k) => [k, t[k] + 1])));

    const startPolling = () => {
      if (pollRef.current) return;
      pollRef.current = setInterval(bumpAll, 3000);
    };
    const stopPolling = () => {
      clearInterval(pollRef.current);
      pollRef.current = null;
    };

    const connect = () => {
      if (stopped.current) return;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      let ws;
      try {
        ws = new WebSocket(`${proto}//${window.location.host}/api/ws/live`);
      } catch {
        scheduleRetry();
        return;
      }
      wsRef.current = ws;
      ws.onopen = () => {
        attempt = 0;
        setConnected(true);
        setEverConnected(true);
        stopPolling();
        bumpAll(); // catch up on anything missed while disconnected
      };
      ws.onmessage = (ev) => {
        let type = null;
        try {
          type = JSON.parse(ev.data)?.type;
        } catch {
          return;
        }
        if (TYPES.includes(type)) {
          setTicks((t) => ({ ...t, [type]: t[type] + 1 }));
        } else if (type) {
          bumpAll();
        }
      };
      ws.onclose = () => {
        setConnected(false);
        startPolling();
        scheduleRetry();
      };
      ws.onerror = () => {
        try {
          ws.close();
        } catch {
          /* ignore */
        }
      };
    };

    const scheduleRetry = () => {
      if (stopped.current) return;
      clearTimeout(retryRef.current);
      const delay = Math.min(15000, 1000 * 2 ** attempt);
      attempt += 1;
      retryRef.current = setTimeout(connect, delay);
    };

    connect();
    return () => {
      stopped.current = true;
      clearTimeout(retryRef.current);
      stopPolling();
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close();
      }
    };
  }, [enabled]);

  return { ticks, connected, everConnected };
}
