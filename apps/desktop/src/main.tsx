import '@studypilot/ui/theme.css';
import 'katex/dist/katex.min.css';

import { StudyPilotApp } from '@studypilot/app';
import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { HashRouter } from 'react-router-dom';

import { desktopPlatform, prepareDesktopPlatform, restartDesktopEngine } from './platform';

const container = document.getElementById('root');
if (!container) throw new Error('Missing #root element');

const root = createRoot(container);

const PANEL: React.CSSProperties = {
  display: 'flex',
  height: '100vh',
  alignItems: 'center',
  justifyContent: 'center',
  padding: '2rem',
  fontFamily: 'ui-sans-serif, -apple-system, system-ui, sans-serif',
  textAlign: 'center',
  color: 'var(--text-primary)',
  background: 'var(--surface-page)',
};

const BUTTON: React.CSSProperties = {
  marginTop: '1rem',
  padding: '0.45rem 0.9rem',
  font: 'inherit',
  fontSize: '0.8125rem',
  fontWeight: 600,
  color: 'inherit',
  background: 'transparent',
  border: '1px solid currentColor',
  borderRadius: 8,
  cursor: 'pointer',
};

/** After this long a start is not the usual few seconds, and the screen says more. */
const SLOW_AFTER_MS = 10_000;
/** After this long the student is offered a way out as well as an explanation. */
const STUCK_AFTER_MS = 60_000;

/**
 * Shown while the bundled engine starts.
 *
 * The backend is a self-extracting executable, so a cold launch takes a few
 * seconds. Saying so is better than an empty window. A start that takes much
 * longer is nearly always macOS asking for the login password before it lets
 * the engine read the saved keys, and that question can open behind another
 * window, so the screen says where to look instead of only spinning.
 */
function Starting({ onRestart }: { onRestart: () => void }) {
  const [waited, setWaited] = useState<'short' | 'slow' | 'stuck'>('short');
  useEffect(() => {
    const slow = window.setTimeout(() => setWaited('slow'), SLOW_AFTER_MS);
    const stuck = window.setTimeout(() => setWaited('stuck'), STUCK_AFTER_MS);
    return () => {
      window.clearTimeout(slow);
      window.clearTimeout(stuck);
    };
  }, []);

  return (
    <div style={PANEL} role="status">
      <div style={{ maxWidth: '26rem' }}>
        <div
          style={{
            width: 20,
            height: 20,
            margin: '0 auto',
            borderRadius: '50%',
            border: '2px solid currentColor',
            borderTopColor: 'transparent',
            opacity: 0.5,
            animation: 'spin 0.8s linear infinite',
          }}
        />
        <p style={{ marginTop: '1rem', fontSize: '0.875rem', opacity: 0.75 }}>
          Starting the StudyPilot engine…
        </p>
        {waited === 'short' ? (
          <p style={{ marginTop: '0.35rem', fontSize: '0.75rem', opacity: 0.5 }}>
            The first launch after an update takes a few seconds longer.
          </p>
        ) : (
          <p style={{ marginTop: '0.5rem', fontSize: '0.8125rem', lineHeight: 1.6, opacity: 0.75 }}>
            This is taking longer than usual. If macOS is asking for your password to unlock your
            saved keys, answer it and StudyPilot will carry on. The question may be behind this
            window.
          </p>
        )}
        {waited === 'stuck' && (
          <button type="button" style={BUTTON} onClick={onRestart}>
            Start the engine again
          </button>
        )}
        <style>{'@keyframes spin { to { transform: rotate(360deg) } }'}</style>
      </div>
    </div>
  );
}

function StartupFailure({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div style={PANEL} role="alert">
      <div style={{ maxWidth: '28rem' }}>
        <h1 style={{ fontSize: '1rem', fontWeight: 600 }}>
          StudyPilot could not start its local engine
        </h1>
        <p style={{ marginTop: '0.5rem', fontSize: '0.875rem', lineHeight: 1.6, opacity: 0.8 }}>
          {message}
        </p>
        <button type="button" style={BUTTON} onClick={onRetry} autoFocus>
          Try again
        </button>
        <p style={{ marginTop: '0.75rem', fontSize: '0.8125rem', opacity: 0.6 }}>
          If it keeps happening, the bundled backend may be missing or blocked by macOS security
          settings. Your documents and progress are not affected.
        </p>
      </div>
    </div>
  );
}

/** Which start the window is waiting on, so an abandoned one cannot draw over its successor. */
let attempt = 0;

/**
 * The webview must know the sidecar's address and token before the first
 * request, so the shell is asked for them before the app renders. A failure
 * here means the engine did not start, which is reported with a way to start
 * it again rather than left as an app that silently cannot load anything.
 */
function boot(): void {
  const mine = ++attempt;
  // Keyed, so the slow-start timers begin again with each start.
  root.render(<Starting key={mine} onRestart={restart} />);
  prepareDesktopPlatform()
    .then(() => {
      if (mine !== attempt) return;
      root.render(
        <StrictMode>
          {/* Hash routing avoids depending on the custom protocol's path handling. */}
          <HashRouter>
            <StudyPilotApp platform={desktopPlatform} />
          </HashRouter>
        </StrictMode>,
      );
    })
    .catch((error: unknown) => {
      if (mine !== attempt) return;
      root.render(
        <StartupFailure
          message={
            error instanceof Error
              ? error.message
              : String(error ?? 'The engine reported no address.')
          }
          onRetry={restart}
        />,
      );
    });
}

/** Stop whatever engine there is, start a new one, and wait for it from the beginning. */
function restart(): void {
  // Claimed now, so the start being abandoned cannot report while this one is being asked for.
  attempt += 1;
  restartDesktopEngine().then(boot, boot);
}

// The window paints the starting screen immediately; the shell starts the engine in parallel.
boot();
