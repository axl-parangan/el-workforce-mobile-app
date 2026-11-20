import { useEffect, useState } from 'react';

/**
 * The current time, refreshed every ``intervalMs``. Timers built on it derive
 * from real timestamps (e.g. the session's clock-in), so leaving and
 * returning to a screen never resets them.
 */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}
