import { useEffect, useRef, useState } from 'react';

const ACTIVITY = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'scroll', 'touchstart'] as const;
const WARN_SEC = 60;

/**
 * Signs a shared computer out after `minutes` without pointer, key, scroll or touch activity.
 * `secondsLeft` counts down during the last minute so the page can warn; it is null otherwise.
 * Pass `null` minutes to switch it off (signed out, or the offline demo).
 */
export function useIdleSignOut(minutes: number | null, onSignOut: () => void): { secondsLeft: number | null } {
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const last = useRef(0);
  const fired = useRef(false);
  const signOut = useRef(onSignOut);
  useEffect(() => {
    signOut.current = onSignOut;
  }, [onSignOut]);

  useEffect(() => {
    if (minutes == null || minutes <= 0) return;
    const limit = minutes * 60_000;
    last.current = Date.now();
    fired.current = false;
    const tick = () => {
      if (fired.current) return;
      const left = Math.ceil((limit - (Date.now() - last.current)) / 1000);
      if (left <= 0) {
        fired.current = true;
        setSecondsLeft(null);
        signOut.current();
      } else setSecondsLeft(left <= WARN_SEC ? left : null);
    };
    const onActivity = () => {
      if (fired.current) return;
      last.current = Date.now();
      setSecondsLeft(null);
    };
    const opts = { passive: true, capture: true } as const;
    ACTIVITY.forEach((ev) => window.addEventListener(ev, onActivity, opts));
    const id = window.setInterval(tick, 1000);
    return () => {
      window.clearInterval(id);
      ACTIVITY.forEach((ev) => window.removeEventListener(ev, onActivity, opts));
    };
  }, [minutes]);

  return { secondsLeft };
}
