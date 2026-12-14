import { useCallback, useEffect, useRef, useState } from 'react';

export interface LiveClock {
  /** Simulated hospital time, minutes since 00:00. */
  time: number;
  running: boolean;
  /** Simulated minutes advanced per real-world second. */
  rate: number;
  setRate: (r: number) => void;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  step: (minutes: number) => void;
  reset: (to: number) => void;
}

/**
 * Simulated hospital clock, decoupled from browser time. Advances `rate`
 * simulated minutes per real second while running, clamped to `max`.
 */
export function useLiveClock({ initial, rate: initialRate, max, autoplay = false }: { initial: number; rate: number; max: number; autoplay?: boolean }): LiveClock {
  const [time, setTime] = useState(initial);
  const [running, setRunning] = useState(autoplay);
  const [rate, setRate] = useState(initialRate);
  const maxRef = useRef(max);
  const timeRef = useRef(time);

  useEffect(() => {
    maxRef.current = max;
    timeRef.current = time;
  }, [max, time]);

  useEffect(() => {
    if (!running) return;
    let last = performance.now();
    const id = window.setInterval(() => {
      const now = performance.now();
      const dt = Math.min(1, (now - last) / 1000); // ignore long tab sleeps
      last = now;
      setTime((t) => Math.min(maxRef.current, t + dt * rate));
      // auto-stop at the end of the simulated day
      if (timeRef.current + dt * rate >= maxRef.current) setRunning(false);
    }, 100);
    return () => window.clearInterval(id);
  }, [running, rate]);

  const play = useCallback(() => setRunning(true), []);
  const pause = useCallback(() => setRunning(false), []);
  const toggle = useCallback(() => setRunning((r) => !r), []);
  const step = useCallback((minutes: number) => setTime((t) => Math.min(maxRef.current, t + minutes)), []);
  const reset = useCallback((to: number) => setTime(to), []);

  return { time, running, rate, setRate, play, pause, toggle, step, reset };
}
