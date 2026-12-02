/**
 * Reading a ```diagram block: parts, the links between them, and a walk.
 *
 * A model is good at saying what the parts of a system are and how they
 * connect, and bad at Mermaid's punctuation: one bracket in a label and the
 * whole figure is a block of code. So the model writes the parts as data and
 * the diagram's source is built here, where every label is escaped by code.
 * The data is a model's text, read as data and nothing else; anything that is
 * not a usable diagram is refused, and the caller shows what it can as text.
 */

export type NodeShape = 'box' | 'round' | 'decision' | 'store' | 'io';

export interface DiagramNode {
  id: string;
  label: string;
  /** What the part is and does; shown when the part is chosen. */
  detail: string;
  group: string;
  shape: NodeShape;
}

export interface DiagramEdge {
  from: string;
  to: string;
  label: string;
  dashed: boolean;
}

export interface DiagramStage {
  focus: string[];
  text: string;
}

export interface DiagramSpec {
  title: string;
  direction: 'LR' | 'TD';
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  /** The parts in the order things happen, when there is an order. */
  walk: DiagramStage[];
  note: string;
}

export const MAX_NODES = 12;
const MAX_EDGES = 24;
const MAX_STAGES = 8;
const SHAPES = new Set<NodeShape>(['box', 'round', 'decision', 'store', 'io']);

const text = (value: unknown, limit: number) =>
  typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, limit) : '';

export function parseDiagramSpec(source: string): DiagramSpec | null {
  let raw: unknown;
  try {
    raw = JSON.parse(source);
  } catch {
    return null;
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const spec = raw as Record<string, unknown>;

  const nodes: DiagramNode[] = [];
  const ids = new Map<string, string>();
  for (const entry of Array.isArray(spec.nodes) ? spec.nodes : []) {
    if (!entry || typeof entry !== 'object') continue;
    const item = entry as Record<string, unknown>;
    const given = typeof item.id === 'string' ? item.id.trim() : '';
    const label = text(item.label, 48);
    if (!given || !label || ids.has(given)) continue;
    // Mermaid ids are built here from a counter, never from the model's text.
    const id = `p${nodes.length + 1}`;
    ids.set(given, id);
    nodes.push({
      id,
      label,
      detail: text(item.detail, 420),
      group: text(item.group, 40),
      shape: SHAPES.has(item.shape as NodeShape) ? (item.shape as NodeShape) : 'box',
    });
  }
  if (nodes.length < 2 || nodes.length > MAX_NODES) return null;

  const edges: DiagramEdge[] = [];
  const seen = new Set<string>();
  for (const entry of Array.isArray(spec.edges) ? spec.edges : []) {
    if (!entry || typeof entry !== 'object') continue;
    const item = entry as Record<string, unknown>;
    const from = ids.get(typeof item.from === 'string' ? item.from.trim() : '');
    const to = ids.get(typeof item.to === 'string' ? item.to.trim() : '');
    if (!from || !to || from === to || seen.has(`${from}>${to}`)) continue;
    seen.add(`${from}>${to}`);
    edges.push({ from, to, label: text(item.label, 32), dashed: item.style === 'dashed' });
    if (edges.length >= MAX_EDGES) break;
  }
  if (edges.length === 0) return null;

  const walk: DiagramStage[] = [];
  for (const entry of Array.isArray(spec.walk) ? spec.walk : []) {
    if (!entry || typeof entry !== 'object') continue;
    const item = entry as Record<string, unknown>;
    const focus = (Array.isArray(item.focus) ? item.focus : [])
      .map((value) => ids.get(typeof value === 'string' ? value.trim() : ''))
      .filter((value): value is string => Boolean(value));
    const said = text(item.text, 360);
    if (focus.length > 0 && said) walk.push({ focus, text: said });
    if (walk.length >= MAX_STAGES) break;
  }

  return {
    title: text(spec.title, 120),
    direction: spec.direction === 'TD' || spec.direction === 'TB' ? 'TD' : 'LR',
    nodes,
    edges,
    walk: walk.length >= 2 ? walk : [],
    note: text(spec.note, 300),
  };
}

/**
 * A label as Mermaid will take it: quoted, with what would end the quote
 * spelled out. With `width`, a long label is broken over lines so that a box
 * is a box and not a banner.
 */
export function mermaidLabel(label: string, width = 0): string {
  const escape = (text: string) =>
    text.replace(/#/g, '#35;').replace(/"/g, '#quot;').replace(/</g, '#lt;').replace(/>/g, '#gt;');
  const words = label.replace(/[`\\]/g, ' ').split(/\s+/).filter(Boolean);
  if (width <= 0) return `"${escape(words.join(' '))}"`;
  const lines: string[] = [];
  let line = '';
  for (const word of words) {
    if (line && line.length + word.length + 1 > width) {
      lines.push(line);
      line = word;
    } else {
      line = line ? `${line} ${word}` : word;
    }
  }
  if (line) lines.push(line);
  return `"${lines.map(escape).join('\n')}"`;
}

const OPEN: Record<NodeShape, [string, string]> = {
  box: ['[', ']'],
  round: ['([', '])'],
  decision: ['{', '}'],
  store: ['[(', ')]'],
  io: ['[/', '/]'],
};

/** The diagram as Mermaid flowchart source. Every id and label is produced here. */
export function diagramToMermaid(spec: DiagramSpec): string {
  const lines = [`flowchart ${spec.direction}`];
  const draw = (node: DiagramNode) => {
    const [open, close] = OPEN[node.shape];
    return `${node.id}${open}${mermaidLabel(node.label, 20)}${close}`;
  };
  const groups = new Map<string, DiagramNode[]>();
  for (const node of spec.nodes) {
    if (!node.group) continue;
    groups.set(node.group, [...(groups.get(node.group) ?? []), node]);
  }
  let index = 0;
  for (const [name, members] of groups) {
    index += 1;
    lines.push(`  subgraph g${index}[${mermaidLabel(name)}]`);
    for (const node of members) lines.push(`    ${draw(node)}`);
    lines.push('  end');
  }
  for (const node of spec.nodes) {
    if (!node.group) lines.push(`  ${draw(node)}`);
  }
  for (const edge of spec.edges) {
    const arrow = edge.dashed ? '-.->' : '-->';
    lines.push(
      edge.label
        ? `  ${edge.from} ${arrow}|${mermaidLabel(edge.label)}| ${edge.to}`
        : `  ${edge.from} ${arrow} ${edge.to}`,
    );
  }
  return lines.join('\n');
}

/** The spec's own id for a drawn node, read back from the element Mermaid made for it. */
export function nodeIdOf(element: Element): string | null {
  const direct = element.getAttribute('data-id');
  if (direct && /^p\d+$/.test(direct)) return direct;
  const match = /(?:^|-)(p\d+)-\d+$/.exec(element.id);
  return match?.[1] ?? null;
}
