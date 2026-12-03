/**
 * The Mac app's window while its engine starts, and when it does not.
 *
 * The shell is mocked: what is tested is what the student is shown and what
 * they can do about it. A start that fails must offer to start again from
 * the window, since quitting the app is not a way to recover that anyone
 * should have to find out. A start that runs long must say where to look,
 * because the usual reason is a macOS password question behind the window.
 */
import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const shell = vi.hoisted(() => ({ prepare: vi.fn(), restart: vi.fn() }));

vi.mock('../../apps/desktop/src/platform', () => ({
  desktopPlatform: { kind: 'desktop' },
  prepareDesktopPlatform: shell.prepare,
  restartDesktopEngine: shell.restart,
}));
vi.mock('@studypilot/app', () => ({ StudyPilotApp: () => <p>The app itself</p> }));
vi.mock('@studypilot/ui/theme.css', () => ({}));
vi.mock('katex/dist/katex.min.css', () => ({}));

/** A promise settled from the test, standing in for a start still under way. */
function pending() {
  let resolve!: () => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<void>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

async function openWindow() {
  document.body.innerHTML = '<div id="root"></div>';
  vi.resetModules();
  await act(async () => {
    await import('../../apps/desktop/src/main');
  });
}

/** Let settled promises and the renders they cause run. */
const settle = () => act(async () => {});

beforeEach(() => {
  shell.prepare.mockReset();
  shell.restart.mockReset().mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
});

describe('a start that fails', () => {
  it('says why and starts the engine again from the window', async () => {
    shell.prepare
      .mockRejectedValueOnce(new Error('The StudyPilot engine stopped while it was starting.'))
      .mockResolvedValueOnce(undefined);
    await openWindow();
    await settle();

    expect(screen.getByRole('alert')).toHaveTextContent('could not start its local engine');
    expect(screen.getByRole('alert')).toHaveTextContent('stopped while it was starting');
    expect(screen.queryByText(/Quit and reopen/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await settle();
    expect(shell.restart).toHaveBeenCalledTimes(1);
    expect(shell.prepare).toHaveBeenCalledTimes(2);
    expect(screen.getByText('The app itself')).toBeVisible();
  });

  it('can be tried as often as it takes', async () => {
    shell.prepare.mockRejectedValue(new Error('no'));
    await openWindow();
    await settle();
    for (let tries = 1; tries <= 3; tries += 1) {
      fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
      await settle();
      expect(shell.restart).toHaveBeenCalledTimes(tries);
      expect(screen.getByRole('alert')).toBeVisible();
    }
  });
});

describe('a start that runs long', () => {
  it('says where to look, and only later offers to start again', async () => {
    vi.useFakeTimers();
    const first = pending();
    shell.prepare.mockReturnValueOnce(first.promise).mockResolvedValueOnce(undefined);
    await openWindow();

    expect(screen.getByRole('status')).toHaveTextContent('Starting the StudyPilot engine');
    expect(screen.queryByText(/asking for your password/)).toBeNull();

    await act(async () => void vi.advanceTimersByTime(10_000));
    expect(screen.getByText(/asking for your password/)).toBeVisible();
    // Starting again now would only make macOS ask its question again.
    expect(screen.queryByRole('button')).toBeNull();

    await act(async () => void vi.advanceTimersByTime(50_000));
    fireEvent.click(screen.getByRole('button', { name: 'Start the engine again' }));
    await settle();
    expect(shell.restart).toHaveBeenCalledTimes(1);
    expect(screen.getByText('The app itself')).toBeVisible();

    // The start that was given up on fails late. It is no longer the window's business.
    first.reject(new Error('killed'));
    await settle();
    expect(screen.getByText('The app itself')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('opens the app as soon as the engine answers, however long that took', async () => {
    vi.useFakeTimers();
    const start = pending();
    shell.prepare.mockReturnValueOnce(start.promise);
    await openWindow();
    await act(async () => void vi.advanceTimersByTime(240_000));
    expect(screen.getByRole('status')).toBeVisible();
    start.resolve();
    await settle();
    expect(screen.getByText('The app itself')).toBeVisible();
    expect(shell.restart).not.toHaveBeenCalled();
  });
});
