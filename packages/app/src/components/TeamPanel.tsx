/**
 * Every model the student has, working in one linked folder.
 *
 * The chat beside this is one model with tools. This is the other way to do
 * an assignment: all the models, checking each other. It goes in stages, and
 * the screen shows each of them rather than only the end.
 *
 * 1. One model goes through the folder and reports what is there. The others
 *    read that report and the files it named, and may ask for more.
 * 2. Anything the brief leaves open is asked of the student, before any work.
 * 3. They agree a plan, then do the work, each by the same discussion as an
 *    assignment's: drafts alone, reviews, a neutral ruling, a vote.
 * 4. The agreed files are written into the output folder. If there is code,
 *    one model asks to run it. Nothing runs until the student has read the
 *    exact command and allowed it, and then it runs in a sandbox.
 */
import type {
  CouncilRun,
  TeamAttempt,
  TeamDiscussion,
  TeamPendingRun,
  TeamQuestion,
  TeamRun,
  Workspace,
} from '@studypilot/shared';
import {
  Badge,
  Button,
  Callout,
  Card,
  Input,
  SectionHeading,
  Spinner,
  Textarea,
} from '@studypilot/ui';
import {
  AlertTriangle,
  Check,
  CircleDashed,
  FileText,
  FolderSearch,
  HelpCircle,
  Play,
  ShieldCheck,
  Square,
  Terminal,
  Users,
  X,
} from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { describeError, useSettings, useTeam, useTeamActions } from '../hooks/queries';
import { formatBytes } from '../lib/assistant';
import { RunView, Seats } from './CouncilPanel';
import { GroundedAnswer } from './GroundedAnswer';

const STAGES: Array<{ key: string; label: string; stages: TeamRun['stage'][] }> = [
  { key: 'explore', label: 'Go through the folder', stages: ['explore'] },
  { key: 'requests', label: 'Ask you what is open', stages: ['requests'] },
  { key: 'plan', label: 'Agree the plan', stages: ['plan'] },
  { key: 'work', label: 'Do the work', stages: ['work'] },
  { key: 'run', label: 'Run the code', stages: ['check', 'approval', 'run'] },
];

const isActive = (run: TeamRun | null) =>
  Boolean(run && (run.status === 'queued' || run.status === 'running'));
const isWaiting = (run: TeamRun | null) =>
  Boolean(run && (run.status === 'waiting_answers' || run.status === 'waiting_approval'));

/** A plan or the work, in the shape the assignment's discussion view shows. */
function asDiscussion(
  run: TeamRun,
  record: TeamDiscussion,
  kind: 'guide' | 'solution',
): CouncilRun | null {
  if (!record.events && !record.result_markdown && !record.status) return null;
  const finished = record.status === 'done';
  const active = isActive(run);
  return {
    id: `${run.id}:${kind}`,
    document_id: '',
    kind,
    // A discussion the run stopped in the middle of did not finish.
    status: finished ? 'done' : active ? 'running' : 'cancelled',
    phase: record.phase ?? '',
    phase_detail: finished
      ? ''
      : active
        ? run.phase_detail
        : 'It was stopped before this was agreed.',
    members: record.members ?? run.members,
    reference_document_ids: [],
    citations: [],
    events: record.events ?? [],
    result_markdown: record.result_markdown ?? '',
    consensus: record.consensus ?? {},
    warnings: record.warnings ?? [],
    error: '',
    created_at: run.created_at,
    updated_at: run.updated_at,
  } as CouncilRun;
}

export function TeamPanel({ workspace }: { workspace: Workspace }) {
  const settings = useSettings();
  const allowCloud = Boolean(settings.data?.allow_cloud_processing);
  const team = useTeam(workspace.id, allowCloud);
  const { start, answer, decide, stop } = useTeamActions(workspace.id, allowCloud);

  const run = team.data?.run ?? null;
  const seats = team.data?.seats ?? [];
  const [leftOut, setLeftOut] = useState<Set<string>>(() => new Set());
  const ready = seats.filter((seat) => seat.ready && !leftOut.has(seat.key));
  const active = isActive(run);
  const waiting = isWaiting(run);
  const locked = active || waiting;
  const [wanted, setWanted] = useState('');
  const output = team.data?.output_folder || workspace.output_folder;

  const plan = run ? asDiscussion(run, run.plan, 'guide') : null;
  const work = run ? asDiscussion(run, run.work, 'solution') : null;
  const failure = start.error ?? answer.error ?? decide.error ?? stop.error ?? null;

  return (
    <Card>
      <SectionHeading
        title="Do it with all your models"
        description="One model goes through the folder and the others check what it found. They ask you what the brief leaves open, agree a plan, do the work by checking each other, and write the files into this folder. If there is code, it is run on this Mac only after you allow it."
      />

      {team.isError ? (
        <Callout tone="danger" className="mt-3" icon={<AlertTriangle size={14} />}>
          {describeError(team.error)}
        </Callout>
      ) : null}

      <Seats
        seats={seats}
        loading={team.isPending}
        leftOut={leftOut}
        disabled={locked}
        onToggle={(key, takePart) =>
          setLeftOut((current) => {
            const next = new Set(current);
            if (takePart) next.delete(key);
            else next.add(key);
            return next;
          })
        }
      />

      <label className="mt-4 block">
        <span className="mb-1.5 block text-[0.8125rem] font-medium text-[var(--text-primary)]">
          What do you want? <span className="font-normal text-[var(--text-muted)]">Optional</span>
        </span>
        <Textarea
          rows={3}
          value={locked ? (run?.instructions ?? '') : wanted}
          maxLength={6000}
          disabled={locked}
          aria-label="What you want done in this folder"
          placeholder="Say it in your own words: which task to do, what to hand in, the length, the format. With nothing here, they do what the brief in the folder asks."
          onChange={(event) => setWanted(event.target.value)}
          className="bg-[var(--surface-raised)]"
        />
      </label>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {locked ? (
          <Button
            variant="secondary"
            icon={<Square size={13} />}
            loading={stop.isPending}
            onClick={() => stop.mutate()}
          >
            Stop
          </Button>
        ) : (
          <Button
            variant="primary"
            icon={<Users size={14} />}
            disabled={ready.length < 2 || !workspace.exists}
            loading={start.isPending}
            onClick={() =>
              start.mutate({
                allow_cloud: allowCloud,
                members: ready.map((seat) => seat.key),
                instructions: wanted.trim(),
              })
            }
          >
            {run
              ? 'Start again from the beginning'
              : ready.length < 2
                ? 'Start'
                : `Start with ${ready.length} models`}
          </Button>
        )}
        <p className="min-w-0 flex-1 basis-[16rem] text-[0.6875rem] leading-snug text-[var(--text-muted)]">
          Every model reads the files, so this takes several times as long and costs several times
          as much as one conversation. What they read is sent to each cloud model you leave ticked.
        </p>
      </div>

      {ready.length < 2 && !team.isPending ? (
        <Callout tone="caution" className="mt-3" icon={<AlertTriangle size={14} />}>
          This needs at least two models, and{' '}
          {ready.length === 1 ? `only ${ready[0]?.name} is ready` : 'none is ready'}.{' '}
          {allowCloud ? null : 'Cloud processing is off, so only the local model may be used. '}
          <Link to="/settings" className="underline">
            Set the others up in Settings
          </Link>
          .
        </Callout>
      ) : null}
      {failure ? (
        <Callout tone="danger" className="mt-3" icon={<AlertTriangle size={14} />}>
          {describeError(failure)}
        </Callout>
      ) : null}

      {run ? (
        <div className="mt-5 space-y-4 border-t border-[var(--border-subtle)] pt-4">
          <Progress run={run} />

          {run.status === 'done' ? <Outcome run={run} /> : null}
          {run.status === 'failed' ? (
            <Callout tone="danger" icon={<AlertTriangle size={14} />} title="This did not finish">
              {run.error || 'It failed.'} What had been done is kept below.
            </Callout>
          ) : null}
          {run.status === 'cancelled' ? (
            <Callout tone="neutral" icon={<Square size={13} />}>
              {run.phase_detail || 'Stopped. What had been done is kept below.'}
            </Callout>
          ) : null}
          {run.warnings.map((warning) => (
            <Callout key={warning} tone="caution" icon={<AlertTriangle size={14} />}>
              {warning}
            </Callout>
          ))}

          {run.status === 'waiting_answers' ? (
            <Questions
              key={run.id}
              questions={run.questions}
              sending={answer.isPending}
              onSend={(answers) => answer.mutate(answers)}
            />
          ) : null}

          {run.status === 'waiting_approval' ? (
            <Permission
              key={`${run.id}:${run.pending_run.attempt ?? 1}`}
              pending={run.pending_run}
              output={output}
              canRun={Boolean(team.data?.can_run_code)}
              sending={decide.isPending}
              onDecide={(decision) => decide.mutate(decision)}
            />
          ) : null}

          {run.attempts.length > 0 ? <Attempts attempts={run.attempts} /> : null}

          {run.files.length > 0 ? (
            <section aria-label="Files written">
              <h3 className="flex items-center gap-2 text-[0.8125rem] font-semibold text-[var(--text-primary)]">
                <FileText size={14} className="text-[var(--text-secondary)]" />
                Written into this folder
              </h3>
              <ul className="mt-1.5 space-y-1 text-[0.8125rem] text-[var(--text-primary)]">
                {run.files.map((file) => (
                  <li key={file.path} className="flex flex-wrap items-baseline gap-x-2">
                    <code className="[overflow-wrap:anywhere]">{file.path}</code>
                    <span className="text-[0.6875rem] text-[var(--text-muted)]">
                      {formatBytes(file.bytes)}
                    </span>
                  </li>
                ))}
              </ul>
              {run.summary ? (
                <div className="mt-3 rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--surface-raised)] p-4">
                  <GroundedAnswer markdown={run.summary} citations={[]} />
                </div>
              ) : null}
            </section>
          ) : null}

          {work ? (
            <section aria-label="The work">
              <h3 className="text-[0.8125rem] font-semibold text-[var(--text-primary)]">
                How the work was agreed
              </h3>
              <RunView run={work} title={workspace.name} discussionOnly />
            </section>
          ) : null}
          {plan ? (
            <section aria-label="The plan">
              <h3 className="text-[0.8125rem] font-semibold text-[var(--text-primary)]">
                The plan
              </h3>
              <RunView run={plan} title={workspace.name} heading="The agreed plan" />
            </section>
          ) : null}

          {run.questions.length > 0 && run.status !== 'waiting_answers' ? (
            <Answered questions={run.questions} answers={run.answers} />
          ) : null}
          {run.dossier || run.scouting.length > 0 ? <Dossier run={run} /> : null}
        </div>
      ) : null}
    </Card>
  );
}

// --- how it ended ------------------------------------------------------------------------
/** One line on what there is now, and how far it was checked. Running is said first. */
function Outcome({ run }: { run: TeamRun }) {
  const last = run.attempts[run.attempts.length - 1];
  const written = `${run.files.length} file${run.files.length === 1 ? '' : 's'} written`;
  const voters = run.work.consensus?.agreed?.length ?? 0;
  const agreed = run.work.consensus?.unanimous
    ? `All ${voters} models that took part agreed on the work.`
    : 'The models did not all agree on the work: see the objections below.';
  if (run.files.length === 0) {
    return (
      <Callout tone="caution" icon={<AlertTriangle size={14} />} title="Finished, with no files">
        The models agreed an answer but sent no files to save. Their answer is below.
      </Callout>
    );
  }
  if (!last) {
    return (
      <Callout tone="caution" icon={<AlertTriangle size={14} />} title={`Finished: ${written}`}>
        {agreed} Nothing was run, so the code has been read by the models but not tested.
      </Callout>
    );
  }
  if (last.ok) {
    return (
      <Callout
        tone="grounded"
        icon={<Check size={14} />}
        title={`Finished: ${written}, and the code ran without an error`}
      >
        {agreed} A clean run shows the code works on your files. It does not show the method is the
        one your marker wants, so read the report before you rely on it.
      </Callout>
    );
  }
  return (
    <Callout
      tone="danger"
      icon={<AlertTriangle size={14} />}
      title={`Finished: ${written}, but the code still fails`}
    >
      {agreed} The last run and what it printed are below.
    </Callout>
  );
}

// --- where it has got to -----------------------------------------------------------------
function Progress({ run }: { run: TeamRun }) {
  // While it waits for answers the next stage is already named; the one on screen is the asking.
  const at =
    run.status === 'waiting_answers'
      ? 1
      : STAGES.findIndex((stage) => stage.stages.includes(run.stage));
  const finished = run.stage === 'done';
  const active = isActive(run);
  return (
    <div>
      <ol aria-label="Stages" className="flex list-none flex-wrap gap-x-4 gap-y-1.5 !pl-0">
        {STAGES.map((stage, index) => {
          const done = finished || (at >= 0 && index < at);
          const current = !finished && index === at;
          const skipped = stage.key === 'run' && finished && run.attempts.length === 0;
          return (
            <li
              key={stage.key}
              aria-current={current ? 'step' : undefined}
              className={[
                'flex items-center gap-1.5 text-[0.75rem]',
                current
                  ? 'font-semibold text-[var(--text-primary)]'
                  : done && !skipped
                    ? 'text-[var(--text-secondary)]'
                    : 'text-[var(--text-muted)]',
              ].join(' ')}
            >
              {current && active ? (
                <Spinner size={12} />
              ) : done && !skipped ? (
                <Check size={13} className="text-[var(--signal-grounded)]" />
              ) : (
                <CircleDashed size={13} />
              )}
              {index + 1}. {stage.label}
              {skipped ? ' (not run)' : ''}
            </li>
          );
        })}
      </ol>
      {(active || isWaiting(run)) && run.phase_detail ? (
        <p
          role="status"
          className="mt-2 text-[0.8125rem] text-[var(--text-secondary)] [overflow-wrap:anywhere]"
        >
          {run.phase_detail}
        </p>
      ) : null}
    </div>
  );
}

// --- what the brief leaves open ----------------------------------------------------------
function Questions({
  questions,
  sending,
  onSend,
}: {
  questions: TeamQuestion[];
  sending: boolean;
  onSend: (answers: Record<string, string>) => void;
}) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const given = Object.values(answers).filter((text) => text.trim()).length;
  return (
    <section
      aria-label="Questions for you"
      className="rounded-[var(--radius-card)] border border-[var(--color-accent-600)]/40 bg-[var(--surface-raised)] p-4"
    >
      <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
        <HelpCircle size={15} className="text-[var(--text-accent)]" />
        Before they start: {questions.length} question{questions.length === 1 ? '' : 's'} for you
      </h3>
      <p className="mt-1 text-[0.75rem] text-[var(--text-secondary)]">
        These are things the files do not settle. Answer the ones you can. For one you leave empty,
        the models are told you did not answer, and they must say what they assumed.
      </p>
      <ol className="mt-3 space-y-3">
        {questions.map((question, index) => (
          <li key={question.id}>
            <label className="block">
              <span className="block text-[0.8125rem] font-medium text-[var(--text-primary)]">
                {index + 1}. {question.text}
              </span>
              <span className="mb-1 block text-[0.6875rem] text-[var(--text-muted)]">
                Asked by {question.asked_by.join(' and ')}
              </span>
              <Textarea
                rows={2}
                maxLength={2000}
                value={answers[question.id] ?? ''}
                disabled={sending}
                placeholder="Your answer…"
                onChange={(event) =>
                  setAnswers((current) => ({ ...current, [question.id]: event.target.value }))
                }
              />
            </label>
          </li>
        ))}
      </ol>
      <Button
        variant="primary"
        className="mt-3"
        icon={<Play size={13} />}
        loading={sending}
        onClick={() =>
          onSend(
            Object.fromEntries(
              Object.entries(answers)
                .map(([id, text]) => [id, text.trim()] as const)
                .filter(([, text]) => text),
            ),
          )
        }
      >
        {given === 0
          ? 'Continue without answering'
          : `Continue with ${given} answer${given === 1 ? '' : 's'}`}
      </Button>
    </section>
  );
}

function Answered({
  questions,
  answers,
}: {
  questions: TeamQuestion[];
  answers: Record<string, string>;
}) {
  return (
    <details className="rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--surface-page)]">
      <summary className="flex cursor-pointer select-none items-center gap-2 px-3 py-2 text-[0.8125rem] font-semibold text-[var(--text-primary)]">
        <HelpCircle size={14} className="text-[var(--text-secondary)]" />
        What you were asked
        <span className="font-normal text-[var(--text-secondary)]">
          {questions.length} question{questions.length === 1 ? '' : 's'}
        </span>
      </summary>
      <ol className="space-y-2 border-t border-[var(--border-subtle)] px-3 py-2 text-[0.8125rem]">
        {questions.map((question) => (
          <li key={question.id}>
            <p className="font-medium text-[var(--text-primary)]">{question.text}</p>
            <p className="text-[var(--text-secondary)]">
              {answers[question.id]?.trim() || 'Not answered.'}
            </p>
          </li>
        ))}
      </ol>
    </details>
  );
}

// --- may this be run on your Mac? --------------------------------------------------------
function Permission({
  pending,
  output,
  canRun,
  sending,
  onDecide,
}: {
  pending: TeamPendingRun;
  output: string;
  canRun: boolean;
  sending: boolean;
  onDecide: (decision: {
    allow: boolean;
    network?: boolean;
    timeout_minutes?: number;
    interpreter?: string;
    remember?: boolean;
  }) => void;
}) {
  const expected = pending.minutes ?? 0;
  const [interpreter, setInterpreter] = useState(pending.interpreter ?? '');
  const [network, setNetwork] = useState(false);
  const [minutes, setMinutes] = useState(String(Math.max(10, Math.ceil(expected * 3))));
  const [remember, setRemember] = useState(false);
  const limit = Number(minutes);
  const valid = Number.isFinite(limit) && limit >= 1 && limit <= 180 && interpreter.trim() !== '';
  const again = (pending.attempt ?? 1) > 1;

  return (
    <section
      aria-label="Permission to run code"
      className="rounded-[var(--radius-card)] border border-[var(--signal-caution)]/50 bg-[var(--signal-caution-bg)] p-4"
    >
      <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
        <Terminal size={15} />
        {again
          ? `${pending.proposed_by ?? 'A model'} corrected the code and asks to run it again`
          : `${pending.proposed_by ?? 'A model'} asks to run the code on this Mac`}
      </h3>
      <p className="mt-1 text-[0.75rem] text-[var(--text-secondary)]">
        Nothing has been run. This is the exact command, and it runs only if you allow it.
      </p>
      <pre className="mt-2 overflow-x-auto rounded-[var(--radius-control)] border border-[var(--border-strong)] bg-[var(--surface-raised)] p-3 text-[0.8125rem] text-[var(--text-primary)]">
        <code>{pending.text}</code>
      </pre>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[0.75rem] text-[var(--text-secondary)]">
        <dt className="font-medium text-[var(--text-primary)]">Runs in</dt>
        <dd className="[overflow-wrap:anywhere]">{pending.cwd}</dd>
        {pending.why ? (
          <>
            <dt className="font-medium text-[var(--text-primary)]">Why</dt>
            <dd>{pending.why}</dd>
          </>
        ) : null}
        {pending.needs && pending.needs.toLowerCase() !== 'none' ? (
          <>
            <dt className="font-medium text-[var(--text-primary)]">It needs</dt>
            <dd>{pending.needs}</dd>
          </>
        ) : null}
        {expected > 0 ? (
          <>
            <dt className="font-medium text-[var(--text-primary)]">Expected to take</dt>
            <dd>
              about {expected} minute{expected === 1 ? '' : 's'}
            </dd>
          </>
        ) : null}
      </dl>

      <ul className="mt-3 list-none space-y-1 !pl-0 text-[0.75rem] text-[var(--text-primary)]">
        {[
          `It can write only inside “${output}”. Your own files cannot be changed or deleted.`,
          'It cannot use the network unless you turn that on below, so nothing can be sent anywhere.',
          'It cannot read your saved keys, passwords or SSH keys, and it is not given your API keys.',
          'It is stopped when the time limit is reached, and you can stop it yourself at any time.',
        ].map((line) => (
          <li key={line} className="flex items-start gap-2">
            <ShieldCheck size={13} className="mt-0.5 shrink-0 text-[var(--signal-grounded)]" />
            {line}
          </li>
        ))}
      </ul>

      <div className="mt-3 grid grid-cols-1 gap-3 @2xl:grid-cols-[1fr_9rem]">
        <label className="block text-[0.75rem] font-medium text-[var(--text-primary)]">
          Python to run it with
          <Input
            className="mt-1"
            value={interpreter}
            disabled={sending}
            spellCheck={false}
            aria-label="Python to run it with"
            onChange={(event) => setInterpreter(event.target.value)}
          />
          <span className="mt-0.5 block font-normal text-[var(--text-muted)]">
            Use the one that has the packages your course uses. Missing packages are reported, not
            installed.
          </span>
        </label>
        <label className="block text-[0.75rem] font-medium text-[var(--text-primary)]">
          Stop it after
          <span className="mt-1 flex items-center gap-1.5">
            <Input
              type="number"
              min={1}
              max={180}
              value={minutes}
              disabled={sending}
              aria-label="Time limit in minutes"
              onChange={(event) => setMinutes(event.target.value)}
            />
            <span className="font-normal">minutes</span>
          </span>
        </label>
      </div>
      <div className="mt-2 space-y-1.5 text-[0.75rem] text-[var(--text-primary)]">
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            className="mt-0.5 accent-[var(--color-accent-600)]"
            checked={network}
            disabled={sending}
            onChange={(event) => setNetwork(event.target.checked)}
          />
          <span>
            Let it use the network. Leave this off unless the code has to download something: with
            it on, the code could send what it reads somewhere.
          </span>
        </label>
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            className="mt-0.5 accent-[var(--color-accent-600)]"
            checked={remember}
            disabled={sending}
            onChange={(event) => setRemember(event.target.checked)}
          />
          <span>
            If it fails and is corrected, run this same command again without asking me, up to three
            runs in all.
          </span>
        </label>
      </div>

      {canRun ? null : (
        <Callout tone="caution" className="mt-3" icon={<AlertTriangle size={14} />}>
          Code cannot be run here: it needs the Mac app, where it can be kept in a sandbox.
        </Callout>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          variant="primary"
          icon={<Play size={13} />}
          disabled={!valid || !canRun}
          loading={sending}
          onClick={() =>
            onDecide({
              allow: true,
              network,
              timeout_minutes: limit,
              interpreter:
                interpreter.trim() === (pending.interpreter ?? '') ? '' : interpreter.trim(),
              remember,
            })
          }
        >
          Allow this run
        </Button>
        <Button
          variant="secondary"
          icon={<X size={13} />}
          disabled={sending}
          onClick={() => onDecide({ allow: false })}
        >
          Do not run
        </Button>
      </div>
    </section>
  );
}

// --- what running it showed --------------------------------------------------------------
function Attempts({ attempts }: { attempts: TeamAttempt[] }) {
  return (
    <section aria-label="Runs of the code">
      <h3 className="flex items-center gap-2 text-[0.8125rem] font-semibold text-[var(--text-primary)]">
        <Terminal size={14} className="text-[var(--text-secondary)]" />
        Runs of the code
      </h3>
      <ol className="mt-1.5 space-y-2">
        {attempts.map((attempt, index) => {
          const state = attempt.ok
            ? { tone: 'grounded' as const, label: 'Ran without an error' }
            : attempt.timed_out
              ? { tone: 'caution' as const, label: 'Stopped at the time limit' }
              : attempt.stopped
                ? { tone: 'neutral' as const, label: 'Stopped by you' }
                : { tone: 'danger' as const, label: `Failed, exit code ${attempt.exit_code}` };
          return (
            <li
              key={index}
              className="rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--surface-page)] p-3"
            >
              <div className="flex flex-wrap items-center gap-2 text-[0.8125rem]">
                <span className="font-semibold text-[var(--text-primary)]">Run {index + 1}</span>
                <Badge tone={state.tone}>{state.label}</Badge>
                <span className="text-[0.6875rem] text-[var(--text-muted)]">
                  {attempt.seconds} s{attempt.network ? ', network allowed' : ', no network'}
                </span>
              </div>
              <code className="mt-1 block text-[0.75rem] text-[var(--text-secondary)] [overflow-wrap:anywhere]">
                {attempt.command}
              </code>
              {attempt.note ? (
                <div className="mt-1.5 text-[0.8125rem]">
                  <GroundedAnswer markdown={attempt.note} citations={[]} />
                </div>
              ) : null}
              {attempt.corrected ? (
                <p className="mt-1 text-[0.75rem] text-[var(--text-secondary)]">
                  {attempt.corrected} file{attempt.corrected === 1 ? ' was' : 's were'} corrected
                  after this run.
                </p>
              ) : null}
              {attempt.confirmed_by && attempt.confirmed_by.length > 0 ? (
                <p className="mt-1 flex items-start gap-1.5 text-[0.75rem] text-[var(--text-secondary)]">
                  <Check size={13} className="mt-0.5 shrink-0 text-[var(--signal-grounded)]" />
                  {attempt.confirmed_by.join(' and ')} checked that the report says only what this
                  run printed.
                </p>
              ) : null}
              {(attempt.objections ?? []).map((objection, at) => (
                <p key={at} className="mt-1 text-[0.75rem] text-[var(--text-primary)]">
                  <span className="font-semibold">{objection.member} objected: </span>
                  {objection.problem}
                </p>
              ))}
              <details className="mt-2" open={!attempt.ok && index === attempts.length - 1}>
                <summary className="cursor-pointer select-none text-[0.75rem] font-medium text-[var(--text-secondary)]">
                  What it printed
                </summary>
                <pre className="mt-1 max-h-80 overflow-auto rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--surface-sunken)] p-2 text-[0.6875rem] leading-relaxed text-[var(--text-primary)]">
                  {attempt.output.trim() || 'Nothing was printed.'}
                </pre>
              </details>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

// --- what was found in the folder --------------------------------------------------------
function Dossier({ run }: { run: TeamRun }) {
  const scout = run.members[0]?.name ?? 'One model';
  return (
    <details className="rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--surface-page)]">
      <summary className="flex cursor-pointer select-none items-center gap-2 px-3 py-2 text-[0.8125rem] font-semibold text-[var(--text-primary)]">
        <FolderSearch size={14} className="text-[var(--text-secondary)]" />
        What was found in the folder
        <span className="font-normal text-[var(--text-secondary)]">
          {run.scouting.length} look{run.scouting.length === 1 ? '' : 's'}, {run.pack_files.length}{' '}
          file{run.pack_files.length === 1 ? '' : 's'} given to every model
        </span>
      </summary>
      <div className="space-y-3 border-t border-[var(--border-subtle)] px-3 py-3">
        {run.dossier ? (
          <div>
            <p className="mb-1 text-[0.75rem] font-semibold text-[var(--text-secondary)]">
              {scout}'s report, which every model read
            </p>
            <GroundedAnswer markdown={run.dossier} citations={[]} />
          </div>
        ) : null}
        {run.pack_files.length > 0 ? (
          <div>
            <p className="mb-1 text-[0.75rem] font-semibold text-[var(--text-secondary)]">
              Given to every model in full
            </p>
            <ul className="flex list-none flex-wrap gap-1.5 !pl-0">
              {run.pack_files.map((name) => (
                <li key={name}>
                  <Badge>{name}</Badge>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {run.scouting.length > 0 ? (
          <div>
            <p className="mb-1 text-[0.75rem] font-semibold text-[var(--text-secondary)]">
              What {scout} opened
            </p>
            <ol className="space-y-0.5 text-[0.75rem] text-[var(--text-secondary)]">
              {run.scouting.map((step, index) => (
                <li key={index} className="[overflow-wrap:anywhere]">
                  <code className="text-[var(--text-primary)]">{step.asked}</code>: {step.summary}
                </li>
              ))}
            </ol>
          </div>
        ) : null}
      </div>
    </details>
  );
}
