import { useCallback, useEffect, useState } from 'react';
import { apiRequest } from './client.js';

// GET `path` on mount and whenever it changes; `reload()` fetches again.
export function useLoad(path) {
  const [state, setState] = useState({ path: null, data: null, error: '' });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    apiRequest(path)
      .then((data) => !cancelled && setState({ path, data, error: '' }))
      .catch((err) => !cancelled && setState({ path, data: null, error: err.message }));
    return () => {
      cancelled = true;
    };
  }, [path, tick]);

  const reload = useCallback(() => setTick((n) => n + 1), []);
  const current = state.path === path;
  return { data: current ? state.data : null, error: current ? state.error : '', reload };
}
