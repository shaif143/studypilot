/**
 * A ```diagram block: parts and links as data, drawn and made to answer.
 *
 * Mermaid is mocked, as in the other diagram tests: what is tested is that a
 * model's data becomes safe diagram source, that every part can be chosen and
 * says what it is, that a walk goes through its stages, and that all of it
 * still works when the drawing itself fails.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const drawn = vi.hoisted(() => ({ code: '' }));

vi.mock('mermaid', () => ({
  default: {
    initialize: vi.fn(),
    parse: vi.fn(async (code: string) => {
      if (code.includes('Unparseable')) throw new Error('Parse error');
      return true;
    }),
    render: vi.fn(async (_id: string, code: string) => {
      drawn.code = code;
      return {
        svg:
          '<svg><g class="node" id="flowchart-p1-0"><rect></rect></g>' +
          '<g class="node" id="flowchart-p2-1"><rect></rect></g>' +
          '<g class="node" data-id="p3" id="x"><rect></rect></g>' +
          '<path id="L_p1_p2_0" class="flowchart-link"></path>' +
          '<path id="L_p2_p3_0" class="flowchart-link"></path></svg>',
      };
    }),
  },
}));

import { GroundedAnswer } from '@studypilot/app';
import { InteractiveDiagram } from '../../packages/app/src/components/InteractiveDiagram';
import {
  diagramToMermaid,
  mermaidLabel,
  nodeIdOf,
  parseDiagramSpec,
} from '../../packages/app/src/lib/diagram';

const SPEC = {
  title: 'Who controls what',
  direction: 'LR',
  nodes: [
    { id: 'surgeon', label: 'Surgeon', detail: 'Sits at the control station.', shape: 'round' },
    {
      id: 'handles',
      label: 'Operating handles (two)',
      detail: 'Held by the surgeon; they feed force back.',
      group: 'Control "station"',
    },
    { id: 'arm', label: 'Robot arm', detail: 'Holds one instrument.' },
  ],
  edges: [
    { from: 'surgeon', to: 'handles', label: 'moves' },
    { from: 'handles', to: 'arm', label: 'commands' },
    { from: 'arm', to: 'handles', label: 'force', style: 'dashed' },
    { from: 'arm', to: 'nowhere' },
  ],
  walk: [
    { focus: ['surgeon', 'handles'], text: 'The surgeon moves the handles.' },
    { focus: ['handles', 'arm'], text: 'The arm copies the motion.' },
  ],
  note: 'Click a part.',
};

describe('reading a diagram', () => {
  it('keeps what is usable and drops what points nowhere', () => {
    const spec = parseDiagramSpec(JSON.stringify(SPEC));
    expect(spec?.nodes.map((node) => node.id)).toEqual(['p1', 'p2', 'p3']);
    expect(spec?.edges.map((edge) => `${edge.from}>${edge.to}`)).toEqual([
      'p1>p2',
      'p2>p3',
      'p3>p2',
    ]);
    expect(spec?.edges[2]?.dashed).toBe(true);
    expect(spec?.walk).toHaveLength(2);
  });

  it('refuses what is not a diagram', () => {
    expect(parseDiagramSpec('flowchart LR\n a --> b')).toBeNull();
    expect(parseDiagramSpec('{"nodes": [{"id": "a", "label": "A"}], "edges": []}')).toBeNull();
    const noLinks = { nodes: SPEC.nodes, edges: [{ from: 'x', to: 'y' }] };
    expect(parseDiagramSpec(JSON.stringify(noLinks))).toBeNull();
  });

  it('builds the source itself, so no label can break it', () => {
    const spec = parseDiagramSpec(JSON.stringify(SPEC));
    const code = diagramToMermaid(spec!);
    expect(code.split('\n')[0]).toBe('flowchart LR');
    // Ids are counters, never the model's text; labels are quoted and escaped.
    expect(code).toContain('p1(["Surgeon"])');
    expect(code).toContain('p2["Operating handles\n(two)"]');
    expect(code).toContain('subgraph g1["Control #quot;station#quot;"]');
    expect(code).toContain('p1 -->|"moves"| p2');
    expect(code).toContain('p3 -.->|"force"| p2');
    expect(code).not.toContain('nowhere');
    expect(mermaidLabel('a "b" <c> `d` #1')).toBe('"a #quot;b#quot; #lt;c#gt; d #35;1"');
  });

  it('finds its own part in what Mermaid drew', () => {
    const holder = document.createElement('div');
    holder.innerHTML =
      '<svg><g id="flowchart-p4-12"></g><g id="diagram-r1-flowchart-p11-3"></g>' +
      '<g data-id="p2" id="other"></g><g id="flowchart-surgeon-0"></g></svg>';
    const ids = [...holder.querySelectorAll('g')].map((element) => nodeIdOf(element));
    expect(ids).toEqual(['p4', 'p11', 'p2', null]);
  });
});

describe('InteractiveDiagram', () => {
  const source = JSON.stringify(SPEC);

  it('says what a part is when it is chosen, in the drawing or by name', async () => {
    const { container } = render(<InteractiveDiagram source={source} />);
    await waitFor(() => expect(container.querySelector('[data-part="p1"]')).not.toBeNull());
    expect(screen.getByText('Click a part.')).toBeInTheDocument();

    // In the drawing: the part is a button, and choosing it lights it and its links.
    const drawnPart = container.querySelector('[data-part="p2"]') as Element;
    expect(drawnPart.getAttribute('role')).toBe('button');
    fireEvent.click(drawnPart.querySelector('rect') as Element);
    expect(screen.getByTestId('diagram-detail')).toHaveTextContent(
      'Operating handles (two). Held by the surgeon; they feed force back.',
    );
    await waitFor(() => expect(drawnPart.classList.contains('sp-part-on')).toBe(true));
    expect(container.querySelector('[data-part="p1"]')?.classList.contains('sp-part-off')).toBe(
      true,
    );
    expect(container.querySelector('#L_p1_p2_0')?.classList.contains('sp-link-on')).toBe(true);

    // By name, and from the keyboard.
    fireEvent.click(screen.getByRole('button', { name: 'Robot arm' }));
    expect(screen.getByTestId('diagram-detail')).toHaveTextContent('Holds one instrument.');
    fireEvent.keyDown(container.querySelector('[data-part="p1"]') as Element, { key: 'Enter' });
    expect(screen.getByTestId('diagram-detail')).toHaveTextContent('Sits at the control station.');
    // Choosing it again lets go of it.
    fireEvent.click(screen.getByRole('button', { name: 'Surgeon' }));
    expect(screen.queryByTestId('diagram-detail')).toBeNull();
  });

  it('walks through its stages, lighting what is in play', async () => {
    const { container } = render(<InteractiveDiagram source={source} />);
    await waitFor(() => expect(container.querySelector('[data-part="p1"]')).not.toBeNull());

    fireEvent.click(screen.getByRole('button', { name: 'Walk through it' }));
    const stage = screen.getByTestId('diagram-stage');
    expect(stage).toHaveTextContent('Step 1 of 2');
    expect(stage).toHaveTextContent('The surgeon moves the handles.');
    expect(within(stage).getByRole('button', { name: 'Previous step' })).toBeDisabled();
    await waitFor(() =>
      expect(container.querySelector('[data-part="p3"]')?.classList.contains('sp-part-off')).toBe(
        true,
      ),
    );
    // A link is in play only when both its ends are.
    expect(container.querySelector('#L_p1_p2_0')?.classList.contains('sp-link-on')).toBe(true);
    expect(container.querySelector('#L_p2_p3_0')?.classList.contains('sp-link-off')).toBe(true);

    fireEvent.click(within(stage).getByRole('button', { name: 'Next step' }));
    expect(screen.getByTestId('diagram-stage')).toHaveTextContent('The arm copies the motion.');
    expect(screen.getByRole('button', { name: 'Next step' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Stop the walk-through' }));
    expect(screen.queryByTestId('diagram-stage')).toBeNull();
    expect(screen.getByRole('button', { name: 'Walk through it' })).toBeInTheDocument();
  });

  it('still explains every part when the drawing fails', async () => {
    const failing = {
      ...SPEC,
      nodes: SPEC.nodes.map((n) => ({ ...n, label: `Unparseable ${n.id}` })),
    };
    render(<InteractiveDiagram source={JSON.stringify(failing)} />);
    const links = await screen.findByRole('list', { name: 'How the parts connect' });
    expect(links).toHaveTextContent('Unparseable surgeon → Unparseable handles: moves');
    fireEvent.click(screen.getByRole('button', { name: 'Unparseable arm' }));
    expect(screen.getByTestId('diagram-detail')).toHaveTextContent('Holds one instrument.');
  });

  it('shows the text of a block that is not a diagram', () => {
    render(<InteractiveDiagram source="{not json" />);
    expect(screen.getByTestId('diagram-fallback')).toHaveTextContent('{not json');
  });

  it('is what a ```diagram fence in an explanation becomes', async () => {
    const markdown = ['How it connects:', '', '```diagram', source, '```'].join('\n');
    render(<GroundedAnswer markdown={markdown} citations={[]} />);
    expect(await screen.findByTestId('diagram')).toHaveTextContent('Who controls what');
    await waitFor(() => expect(drawn.code).toContain('flowchart LR'));
  });
});
