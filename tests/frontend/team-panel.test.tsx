/**
 * Every model working in a linked folder: what the student is shown and asked.
 *
 * The backend is tested with scripted models elsewhere. Here the hooks are
 * mocked, and what is tested is the two places the screen stops for the
 * student: the questions before any work, and the permission to run code.
 * Both must send exactly what the student chose, and the second must never
 * read as if something had already run.
 */
import type { CouncilSeat, TeamRun, TeamState, Workspace } from '@studypilot/shared';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const hooks = vi.hoisted(() => ({
  state: null as unknown,
  start: vi.fn(),
  answer: vi.fn(),
  decide: vi.fn(),
  stop: vi.fn(),
}));

vi.mock('../../packages/app/src/hooks/queries', async (original) => {
  const idle = (mutate: unknown) => ({ mutate, isPending: false, error: null });
  return {
    ...(await original<Record<string, unknown>>()),
    useSettings: () => ({ data: { allow_cloud_processing: true } }),
    useTeam: () => ({ data: hooks.state, isPending: false, isError: false, error: null }),
    useTeamActions: () => ({
      start: idle(hooks.start),
      answer: idle(hooks.answer),
      decide: idle(hooks.decide),
      stop: idle(hooks.stop),
    }),
  };
});

import { TeamPanel } from '../../packages/app/src/components/TeamPanel';

const WORKSPACE: Workspace = {
  id: 'w1',
  course_id: 'c1',
  folder_id: null,
  path: '/Users/me/Coursework 2',
  name: 'Coursework 2',
  exists: true,
  file_count: 79,
  total_bytes: 7_300_000,
  kinds: { '.wav': 70 },
  truncated: false,
  output_folder: 'StudyPilot output',
  threads: [],
};

const seat = (key: CouncilSeat['key'], name: string, ready = true): CouncilSeat => ({
  key,
  name,
  model: `${key}-model`,
  ready,
  local: key === 'ollama',
  detail: ready ? '' : 'No API key.',
});

const SEATS = [
  seat('anthropic', 'Claude'),
  seat('openai', 'ChatGPT'),
  seat('gemini', 'Gemini'),
  seat('ollama', 'Local model'),
];

function run(over: Partial<TeamRun>): TeamRun {
  return {
    id: 'r1',
    workspace_id: 'w1',
    status: 'running',
    stage: 'explore',
    phase_detail: '',
    instructions: 'Do task 1.',
    members: [{ key: 'anthropic', name: 'Claude', model: 'm', local: false }],
    dossier: '',
    scouting: [],
    pack_files: [],
    questions: [],
    answers: {},
    plan: {},
    work: {},
    files: [],
    pending_run: {},
    attempts: [],
    summary: '',
    warnings: [],
    error: '',
    created_at: null,
    updated_at: null,
    ...over,
  };
}

function show(state: Partial<TeamState>) {
  hooks.state = {
    seats: SEATS,
    run: null,
    can_run_code: true,
    output_folder: 'StudyPilot output',
    ...state,
  };
  return render(
    <MemoryRouter>
      <TeamPanel workspace={WORKSPACE} />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  for (const mock of [hooks.start, hooks.answer, hooks.decide, hooks.stop]) mock.mockReset();
});

describe('starting', () => {
  it('seats every model that is ready, and sends the ones left ticked with the request', () => {
    show({});
    fireEvent.click(screen.getByRole('checkbox', { name: /Local model/ }));
    fireEvent.change(screen.getByLabelText('What you want done in this folder'), {
      target: { value: '  Do task 1 only.  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Start with 3 models' }));
    expect(hooks.start).toHaveBeenCalledWith({
      allow_cloud: true,
      members: ['anthropic', 'openai', 'gemini'],
      instructions: 'Do task 1 only.',
    });
  });

  it('will not start with one model, and says why', () => {
    show({ seats: [seat('anthropic', 'Claude'), seat('openai', 'ChatGPT', false)] });
    expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled();
    expect(screen.getByText(/needs at least two models, and only Claude is ready/)).toBeVisible();
  });
});

describe('the questions before any work', () => {
  const waiting = run({
    status: 'waiting_answers',
    stage: 'plan',
    phase_detail: 'Waiting for your answers before any work starts.',
    questions: [
      { id: 'q1', text: 'Which data set should be used?', asked_by: ['Claude', 'Gemini'] },
      { id: 'q2', text: 'Is there a word limit?', asked_by: ['ChatGPT'] },
    ],
  });

  it('asks each one, says who asked, and sends only what was answered', () => {
    show({ run: waiting });
    const form = screen.getByRole('region', { name: 'Questions for you' });
    expect(within(form).getByText('Asked by Claude and Gemini')).toBeVisible();
    // The stage on screen is the asking, not the plan that comes after it.
    expect(screen.getByText('2. Ask you what is open').closest('li')).toHaveAttribute(
      'aria-current',
      'step',
    );
    const boxes = within(form).getAllByPlaceholderText('Your answer…');
    fireEvent.change(boxes[0]!, { target: { value: ' The development set. ' } });
    fireEvent.change(boxes[1]!, { target: { value: '   ' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Continue with 1 answer' }));
    expect(hooks.answer).toHaveBeenCalledWith({ q1: 'The development set.' });
  });

  it('can go on with nothing answered, and can be stopped', () => {
    show({ run: waiting });
    fireEvent.click(screen.getByRole('button', { name: 'Continue without answering' }));
    expect(hooks.answer).toHaveBeenCalledWith({});
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(hooks.stop).toHaveBeenCalled();
  });
});

describe('permission to run the code', () => {
  const asking = run({
    status: 'waiting_approval',
    stage: 'approval',
    files: [{ path: 'StudyPilot output/main.py', bytes: 1200 }],
    pending_run: {
      text: 'python main.py --quick',
      arguments: ['main.py', '--quick'],
      interpreter: '/opt/homebrew/bin/python3',
      cwd: '/Users/me/Coursework 2/StudyPilot output',
      why: 'It trains the model and prints the accuracy.',
      needs: 'numpy',
      minutes: 4,
      proposed_by: 'Claude',
      attempt: 1,
    },
  });

  it('shows the exact command and what it may do, and nothing has run', () => {
    show({ run: asking });
    const card = screen.getByRole('region', { name: 'Permission to run code' });
    expect(within(card).getByText('python main.py --quick')).toBeVisible();
    expect(within(card).getByText(/Nothing has been run/)).toBeVisible();
    expect(within(card).getByText('/Users/me/Coursework 2/StudyPilot output')).toBeVisible();
    expect(within(card).getByText(/can write only inside “StudyPilot output”/)).toBeVisible();
    expect(within(card).getByText('numpy')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Runs of the code' })).toBeNull();
  });

  it('allows it with the network off and the limit shown, unless the student changes them', () => {
    show({ run: asking });
    fireEvent.click(screen.getByRole('button', { name: 'Allow this run' }));
    // Three times what its author expected, and the Python that was found.
    expect(hooks.decide).toHaveBeenCalledWith({
      allow: true,
      network: false,
      timeout_minutes: 12,
      interpreter: '',
      remember: false,
    });
  });

  it('sends another Python, a longer limit and the two choices when they are made', () => {
    show({ run: asking });
    fireEvent.change(screen.getByLabelText('Python to run it with'), {
      target: { value: '/Users/me/miniconda3/bin/python' },
    });
    fireEvent.change(screen.getByLabelText('Time limit in minutes'), { target: { value: '45' } });
    fireEvent.click(screen.getByRole('checkbox', { name: /Let it use the network/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: /run this same command again/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Allow this run' }));
    expect(hooks.decide).toHaveBeenCalledWith({
      allow: true,
      network: true,
      timeout_minutes: 45,
      interpreter: '/Users/me/miniconda3/bin/python',
      remember: true,
    });
  });

  it('can be refused, and cannot be allowed where code cannot be run', () => {
    show({ run: asking, can_run_code: false });
    expect(screen.getByRole('button', { name: 'Allow this run' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Do not run' }));
    expect(hooks.decide).toHaveBeenCalledWith({ allow: false });
  });
});

describe('how it ended', () => {
  const attempt = {
    command: 'python main.py',
    interpreter: '/usr/bin/python3',
    network: false,
    exit_code: 0,
    seconds: 1.4,
    output: 'accuracy: 0.91\n',
    timed_out: false,
    stopped: false,
    ok: true,
    note: 'The run printed an accuracy of 0.91.',
    confirmed_by: ['ChatGPT', 'Gemini'],
    objections: [],
  };
  const files = [
    { path: 'StudyPilot output/main.py', bytes: 1200 },
    { path: 'StudyPilot output/report.docx', bytes: 9000 },
  ];
  const agreed = { consensus: { unanimous: true, agreed: ['Claude', 'ChatGPT', 'Gemini'] } };

  it('says the code ran, shows what it printed, and who checked the report against it', () => {
    show({ run: run({ status: 'done', stage: 'done', files, attempts: [attempt], work: agreed }) });
    expect(
      screen.getByText('Finished: 2 files written, and the code ran without an error'),
    ).toBeVisible();
    expect(screen.getByText(/All 3 models that took part agreed/)).toBeVisible();
    const runs = screen.getByRole('region', { name: 'Runs of the code' });
    expect(within(runs).getByText('Ran without an error')).toBeVisible();
    expect(within(runs).getByText(/accuracy: 0\.91/)).toBeInTheDocument();
    expect(within(runs).getByText(/ChatGPT and Gemini checked that the report/)).toBeVisible();
    expect(screen.getByText('StudyPilot output/report.docx')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Start again from the beginning' })).toBeEnabled();
  });

  it('says so when nothing was run, and when the code still fails', () => {
    const { unmount } = show({
      run: run({
        status: 'done',
        stage: 'done',
        files,
        work: agreed,
        warnings: ['The code was not run: you did not allow it.'],
      }),
    });
    expect(screen.getByText(/read by the models but not tested/)).toBeVisible();
    expect(screen.getByText('The code was not run: you did not allow it.')).toBeVisible();
    unmount();

    const failed = { ...attempt, ok: false, exit_code: 1, output: 'NameError: KERNAL', note: '' };
    show({ run: run({ status: 'done', stage: 'done', files, attempts: [failed], work: agreed }) });
    expect(screen.getByText('Finished: 2 files written, but the code still fails')).toBeVisible();
    expect(screen.getByText('Failed, exit code 1')).toBeVisible();
    expect(screen.getByText(/NameError: KERNAL/)).toBeVisible();
  });
});
