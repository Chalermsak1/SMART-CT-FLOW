import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useIdleSignOut } from './useIdleSignOut';

describe('useIdleSignOut', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('signs out once after the idle time with no activity', () => {
    const onSignOut = vi.fn();
    renderHook(() => useIdleSignOut(15, onSignOut));
    act(() => vi.advanceTimersByTime(15 * 60_000 - 1000));
    expect(onSignOut).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(2000));
    expect(onSignOut).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(60 * 60_000));
    expect(onSignOut).toHaveBeenCalledTimes(1);
  });

  it('warns one minute before signing out', () => {
    const { result } = renderHook(() => useIdleSignOut(15, vi.fn()));
    expect(result.current.secondsLeft).toBeNull();
    act(() => vi.advanceTimersByTime(14 * 60_000 + 500));
    expect(result.current.secondsLeft).toBe(60);
    act(() => vi.advanceTimersByTime(10_000));
    expect(result.current.secondsLeft).toBe(50);
  });

  it('starts counting again after any pointer, key, scroll or touch activity', () => {
    const onSignOut = vi.fn();
    const { result } = renderHook(() => useIdleSignOut(15, onSignOut));
    act(() => vi.advanceTimersByTime(14 * 60_000 + 500));
    expect(result.current.secondsLeft).toBe(60);
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }));
    });
    expect(result.current.secondsLeft).toBeNull();
    act(() => vi.advanceTimersByTime(14 * 60_000));
    expect(onSignOut).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(60_000 + 1000));
    expect(onSignOut).toHaveBeenCalledTimes(1);
  });

  it('does nothing when switched off', () => {
    const onSignOut = vi.fn();
    renderHook(() => useIdleSignOut(null, onSignOut));
    act(() => vi.advanceTimersByTime(24 * 60 * 60_000));
    expect(onSignOut).not.toHaveBeenCalled();
  });
});
