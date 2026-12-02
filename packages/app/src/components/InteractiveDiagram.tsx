/**
 * Draws a ```diagram block: a figure the student can question.
 *
 * Every part can be chosen, by clicking it in the drawing or its name under
 * it, and says what it is and what it does. Where the figure has an order (a
 * signal path, a process, a loop) it can be walked through one stage at a
 * time, with the parts in play lit and the rest dimmed.
 *
 * The layout is Mermaid's, from source built in lib/diagram out of data; the
 * colours are the app's own (see `.sp-diagram` in the theme), so it reads the
 * same on the light and the dark surface. If the drawing fails, the parts and
 * their links are still there as text and every explanation still opens.
 */
import { ChevronLeft, ChevronRight, Maximize2, Minimize2, Play, X } from 'lucide-react';
import {
  type KeyboardEvent,
  type MouseEvent,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';

import { type DiagramSpec, diagramToMermaid, nodeIdOf, parseDiagramSpec } from '../lib/diagram';
import { loadMermaid } from './MermaidDiagram';

export function InteractiveDiagram({ source }: { source: string }) {
  const spec = useMemo(() => parseDiagramSpec(source), [source]);
  if (!spec) {
    return (
      <div data-testid="diagram-fallback">
        <p className="text-xs text-[var(--text-muted)]">
          This diagram could not be drawn, so here is its description instead.
        </p>
        <pre className="mt-1 overflow-x-auto rounded-md bg-[var(--surface-sunken)] p-2 text-xs">
          {source}
        </pre>
      </div>
    );
  }
  return <DiagramFigure spec={spec} />;
}

const EDGE_ID = /L[_-](p\d+)[_-](p\d+)[_-]\d+$/;
/** Wider than the card by this factor, a left-to-right figure is turned on its side. */
const TOO_WIDE = 1.35;

function DiagramFigure({ spec }: { spec: DiagramSpec }) {
  // A long chain drawn left to right is wider than the card and would have to
  // be shrunk until it cannot be read; such a figure is drawn top to bottom.
  const [turned, setTurned] = useState(false);
  const code = useMemo(
    () => diagramToMermaid(turned ? { ...spec, direction: 'TD' } : spec),
    [spec, turned],
  );
  const drawingRef = useRef<HTMLDivElement>(null);
  const reactId = useId().replace(/[^a-zA-Z0-9]/g, '');
  const [drawn, setDrawn] = useState<{ code: string; ok: boolean } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [stage, setStage] = useState<number | null>(null);
  const [fullSize, setFullSize] = useState(false);

  const status = drawn && drawn.code === code ? (drawn.ok ? 'ready' : 'failed') : 'loading';
  const byId = useMemo(() => new Map(spec.nodes.map((node) => [node.id, node])), [spec]);
  const walking = stage !== null ? spec.walk[stage] : undefined;
  const chosen = selected ? byId.get(selected) : undefined;
  const lit = useMemo(
    () => new Set(walking ? walking.focus : selected ? [selected] : []),
    [selected, walking],
  );

  // --- draw ------------------------------------------------------------------------
  useEffect(() => {
    let cancelled = false;
    loadMermaid()
      .then(async (mermaid) => {
        await mermaid.parse(code);
        const { svg } = await mermaid.render(`diagram-${reactId}`, code);
        if (cancelled || !drawingRef.current) return;
        drawingRef.current.innerHTML = svg;
        const svgElement = drawingRef.current.querySelector('svg');
        svgElement?.setAttribute('role', 'group');
        svgElement?.setAttribute('aria-label', spec.title || 'Diagram');
        const natural = svgElement?.viewBox?.baseVal?.width ?? 0;
        // The drawing is hidden until it is ready, so the room is its figure's.
        const room = (drawingRef.current.parentElement?.clientWidth ?? 0) - 24;
        if (!turned && spec.direction === 'LR' && room > 0 && natural > room * TOO_WIDE) {
          setTurned(true);
          return;
        }
        // Fitted to the card, but never shrunk past where its labels can be read.
        if (svgElement && natural > 0) {
          svgElement.style.setProperty('--natural-width', `${Math.round(natural)}px`);
        }
        // Each drawn part becomes something that can be chosen.
        for (const element of drawingRef.current.querySelectorAll('g.node')) {
          const id = nodeIdOf(element);
          const node = id ? spec.nodes.find((item) => item.id === id) : undefined;
          if (!node) continue;
          element.setAttribute('data-part', node.id);
          element.setAttribute('role', 'button');
          element.setAttribute('tabindex', '0');
          element.setAttribute('aria-label', `${node.label}: show what it is`);
        }
        for (const path of drawingRef.current.querySelectorAll('path')) {
          const ends = EDGE_ID.exec(path.id);
          if (ends) path.setAttribute('data-link', `${ends[1]} ${ends[2]}`);
        }
        setDrawn({ code, ok: true });
      })
      .catch(() => {
        if (!cancelled) setDrawn({ code, ok: false });
      });
    return () => {
      cancelled = true;
    };
  }, [code, reactId, spec, turned]);

  // --- light what is in play, dim the rest ---------------------------------------------
  useEffect(() => {
    const drawing = drawingRef.current;
    if (!drawing || status !== 'ready') return;
    for (const element of drawing.querySelectorAll('[data-part]')) {
      const on = lit.has(element.getAttribute('data-part') ?? '');
      element.classList.toggle('sp-part-on', on);
      element.classList.toggle('sp-part-off', lit.size > 0 && !on);
      element.setAttribute('aria-pressed', String(on && !walking));
    }
    for (const path of drawing.querySelectorAll('[data-link]')) {
      const [from = '', to = ''] = (path.getAttribute('data-link') ?? '').split(' ');
      // Walking: a link is in play when both its ends are. Choosing: when it touches the part.
      const on = walking ? lit.has(from) && lit.has(to) : lit.has(from) || lit.has(to);
      path.classList.toggle('sp-link-on', on);
      path.classList.toggle('sp-link-off', lit.size > 0 && !on);
    }
    // Walking a tall figure: bring what this stage is about into view.
    if (walking) {
      const first = drawing.querySelector('.sp-part-on');
      if (first && typeof first.scrollIntoView === 'function') {
        first.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    }
  }, [lit, status, walking]);

  const choose = (id: string) => {
    setStage(null);
    setSelected((current) => (current === id ? null : id));
  };
  const partUnder = (target: EventTarget) =>
    target instanceof Element
      ? (target.closest('[data-part]')?.getAttribute('data-part') ?? null)
      : null;
  const onDrawingClick = (event: MouseEvent<HTMLDivElement>) => {
    const id = partUnder(event.target);
    if (id) choose(id);
  };
  const onDrawingKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const id = partUnder(event.target);
    if (!id) return;
    event.preventDefault();
    choose(id);
  };
  const goTo = (next: number | null) => {
    setSelected(null);
    setStage(next);
  };

  return (
    <figure
      className="sp-diagram my-3 rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--surface-page)] p-3"
      data-testid="diagram"
    >
      <figcaption className="mb-2 flex flex-wrap items-center gap-2">
        <span className="rounded-full bg-[var(--surface-selected)] px-2 py-0.5 text-[0.6875rem] font-medium text-[var(--text-accent)]">
          Explore it
        </span>
        <span className="min-w-0 flex-1 basis-[10rem] text-[0.8125rem] font-medium text-[var(--text-primary)]">
          {spec.title || 'Click a part to see what it does'}
        </span>
        {spec.walk.length > 0 && stage === null ? (
          <button
            type="button"
            onClick={() => goTo(0)}
            className="flex items-center gap-1 rounded-[var(--radius-control)] border border-[var(--border-strong)] bg-[var(--surface-raised)] px-2 py-1 text-[0.75rem] font-medium text-[var(--text-primary)] hover:bg-[var(--surface-hover)]"
          >
            <Play size={11} /> Walk through it
          </button>
        ) : null}
        {status === 'ready' ? (
          <button
            type="button"
            onClick={() => setFullSize((current) => !current)}
            aria-label={fullSize ? 'Fit the diagram to the card' : 'Show the diagram at full size'}
            title={fullSize ? 'Fit to the card' : 'Full size'}
            className="rounded-[var(--radius-control)] p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
          >
            {fullSize ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
        ) : null}
      </figcaption>

      {/* Above the drawing and held in view: beside whichever part of a tall figure is chosen. */}
      <div
        aria-live="polite"
        className="sticky top-2 z-10 mb-2 min-h-[3.25rem] rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--surface-sunken)] px-3 py-2 text-[0.8125rem] leading-relaxed shadow-[var(--shadow-card)]"
      >
        {walking ? (
          <div data-testid="diagram-stage">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[0.6875rem] font-semibold uppercase tracking-wide text-[var(--text-accent)]">
                Step {(stage ?? 0) + 1} of {spec.walk.length}
              </span>
              <span className="flex-1" />
              <button
                type="button"
                onClick={() => goTo((stage ?? 0) - 1)}
                disabled={stage === 0}
                aria-label="Previous step"
                className="rounded-[var(--radius-control)] p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] disabled:opacity-30"
              >
                <ChevronLeft size={14} />
              </button>
              <button
                type="button"
                onClick={() => goTo((stage ?? 0) + 1)}
                disabled={stage === spec.walk.length - 1}
                aria-label="Next step"
                className="rounded-[var(--radius-control)] p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] disabled:opacity-30"
              >
                <ChevronRight size={14} />
              </button>
              <button
                type="button"
                onClick={() => goTo(null)}
                aria-label="Stop the walk-through"
                className="rounded-[var(--radius-control)] p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
              >
                <X size={13} />
              </button>
            </div>
            <p className="mt-1 text-[var(--text-primary)]">{walking.text}</p>
          </div>
        ) : chosen ? (
          <p data-testid="diagram-detail" className="text-[var(--text-primary)]">
            <strong className="font-semibold">{chosen.label}.</strong>{' '}
            {chosen.detail || 'No more is said about this part.'}
          </p>
        ) : (
          <p className="text-[var(--text-secondary)]">
            {spec.note || 'Choose a part to read what it is and what it does.'}
          </p>
        )}
      </div>
      {status === 'loading' ? (
        <p className="py-6 text-center text-xs text-[var(--text-muted)]">Drawing the diagram…</p>
      ) : null}
      {/* A drawn part is a button in its own right; the div only hears them. */}
      <div
        ref={drawingRef}
        onClick={onDrawingClick}
        onKeyDown={onDrawingKey}
        className={[
          'sp-diagram-drawing overflow-x-auto',
          fullSize ? '' : 'sp-diagram-fit',
          status === 'ready' ? '' : 'hidden',
        ].join(' ')}
        data-testid="diagram-drawing"
      />
      {status === 'failed' ? (
        <ul
          aria-label="How the parts connect"
          className="list-none space-y-0.5 !pl-0 text-[0.75rem] text-[var(--text-secondary)]"
        >
          {spec.edges.map((edge) => (
            <li key={`${edge.from}-${edge.to}`}>
              {byId.get(edge.from)?.label} → {byId.get(edge.to)?.label}
              {edge.label ? `: ${edge.label}` : ''}
            </li>
          ))}
        </ul>
      ) : null}

      <div role="group" aria-label="Parts of the diagram" className="mt-2 flex flex-wrap gap-1.5">
        {spec.nodes.map((node) => {
          const on = lit.has(node.id);
          return (
            <button
              key={node.id}
              type="button"
              onClick={() => choose(node.id)}
              aria-pressed={selected === node.id}
              className={[
                'max-w-full truncate rounded-full border px-2 py-0.5 text-[0.6875rem] transition-colors',
                on
                  ? 'border-[var(--border-focus)] bg-[var(--surface-selected)] text-[var(--text-accent)]'
                  : 'border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]',
              ].join(' ')}
            >
              {node.label}
            </button>
          );
        })}
      </div>
    </figure>
  );
}
