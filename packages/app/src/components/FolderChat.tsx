/**
 * A folder on this Mac, and the two ways of having work done in it.
 *
 * This is where the student says what they want. The folder was linked
 * without reading anything in it. **All models** has every model the student
 * set up do the assignment together, checking each other, and can run the
 * finished code once the student allows it (see ``TeamPanel``). **Chat with
 * Claude** is one model with tools: quick questions, a single file, a change
 * to what was written. Each conversation is kept with the folder.
 */
import type { Workspace } from '@studypilot/shared';
import { Button, Callout, Card, Spinner, Tabs } from '@studypilot/ui';
import { AlertTriangle, FolderSymlink, MessageSquarePlus, Unlink } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { describeError, useAssistantStatus, useWorkspaceActions } from '../hooks/queries';
import { formatBytes } from '../lib/assistant';
import { ChatView } from './assistant/ChatView';
import { TeamPanel } from './TeamPanel';

type Mode = 'team' | 'chat';

/** "478 files, 1.2 GB: 400 .wav, 30 .py, 12 .pdf" */
export function folderSummary(workspace: Workspace): string {
  if (!workspace.exists) return 'This folder cannot be found where it was.';
  const count = `${workspace.truncated ? 'more than ' : ''}${workspace.file_count.toLocaleString()} file${workspace.file_count === 1 ? '' : 's'}`;
  const kinds = Object.entries(workspace.kinds)
    .slice(0, 4)
    .map(([suffix, total]) => `${total.toLocaleString()} ${suffix}`)
    .join(', ');
  return `${count}, ${formatBytes(workspace.total_bytes)}${kinds ? `: ${kinds}` : ''}`;
}

export function FolderChat({
  courseId,
  workspace,
  onUnlinked,
}: {
  courseId: string;
  workspace: Workspace;
  onUnlinked: () => void;
}) {
  const status = useAssistantStatus();
  const { unlink, refresh } = useWorkspaceActions(courseId);
  const latest = workspace.threads[0]?.id ?? null;
  // The conversation on screen: the latest one, until another is chosen or a new one started.
  const [chosen, setChosen] = useState<{ id: string | null } | null>(null);
  const [fresh, setFresh] = useState(0);
  const threadId = chosen ? chosen.id : latest;
  const [mode, setMode] = useState<Mode>('team');

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start gap-3">
          <FolderSymlink size={18} className="mt-0.5 shrink-0 text-[var(--text-accent)]" />
          <div className="min-w-0 flex-1 basis-[14rem]">
            <h2 className="truncate text-base font-semibold text-[var(--text-primary)]">
              {workspace.name}
            </h2>
            <p className="truncate text-[0.75rem] text-[var(--text-muted)]" title={workspace.path}>
              {workspace.path}
            </p>
            <p className="mt-1 text-[0.8125rem] text-[var(--text-secondary)] [overflow-wrap:anywhere]">
              {folderSummary(workspace)}
            </p>
          </div>
          <Button
            size="sm"
            variant="ghost"
            icon={<Unlink size={13} />}
            title="Stop working in this folder. Nothing on your Mac is deleted."
            loading={unlink.isPending}
            onClick={() => unlink.mutate(workspace.id, { onSuccess: onUnlinked })}
          >
            Unlink
          </Button>
        </div>
        <p className="mt-2 text-[0.75rem] leading-relaxed text-[var(--text-muted)]">
          Linked where it is: nothing was copied or indexed. The models open the files a request
          needs, can unpack a zip, and write new files into “{workspace.output_folder}” inside this
          folder. Your own files are never replaced or deleted, and code is run only when you allow
          it.
        </p>
        {!workspace.exists ? (
          <Callout tone="caution" className="mt-3" icon={<AlertTriangle size={14} />}>
            The folder is not where it was. It may have been moved or renamed, or it is on a drive
            that is not connected. Unlink it and link it again from its new place.
          </Callout>
        ) : null}
        {unlink.error ? (
          <Callout tone="danger" className="mt-3" icon={<AlertTriangle size={14} />}>
            {describeError(unlink.error)}
          </Callout>
        ) : null}

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Tabs
            size="sm"
            value={mode}
            onChange={setMode}
            options={[
              { value: 'team', label: 'All models' },
              { value: 'chat', label: 'Chat with Claude' },
            ]}
          />
          {mode === 'chat' ? (
            <>
              <Button
                size="sm"
                variant="secondary"
                icon={<MessageSquarePlus size={14} />}
                onClick={() => {
                  setChosen({ id: null });
                  setFresh((count) => count + 1);
                }}
              >
                New conversation
              </Button>
              {workspace.threads.length > 0 ? (
                <label className="flex min-w-0 items-center gap-2 text-[0.75rem] text-[var(--text-secondary)]">
                  Earlier
                  <select
                    aria-label="Conversations in this folder"
                    className="h-7 max-w-[16rem] rounded-[var(--radius-control)] border border-[var(--border-strong)] bg-[var(--surface-raised)] px-2 text-[0.75rem] text-[var(--text-primary)]"
                    value={threadId ?? ''}
                    onChange={(event) => setChosen({ id: event.target.value || null })}
                  >
                    {threadId === null ? <option value="">New conversation</option> : null}
                    {workspace.threads.map((thread) => (
                      <option key={thread.id} value={thread.id}>
                        {thread.title}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
            </>
          ) : null}
        </div>
      </Card>

      {mode === 'team' ? <TeamPanel key={workspace.id} workspace={workspace} /> : null}
      <div
        hidden={mode !== 'chat'}
        className="h-[min(76vh,52rem)] min-h-[26rem] overflow-hidden rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--surface-page)]"
      >
        {status.isPending ? (
          <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
            <Spinner size={16} />
          </div>
        ) : status.isError ? (
          <p className="p-6 text-center text-[0.8125rem] text-[var(--signal-danger)]">
            {describeError(status.error)}
          </p>
        ) : (
          <ChatView
            key={`${workspace.id}:${threadId ?? `new-${fresh}`}`}
            routeThreadId={threadId}
            projectId={null}
            workspaceId={workspace.id}
            status={status.data}
            setup={<NeedsClaude ready={status.data.ready} />}
            onCreated={(id) => {
              setChosen({ id });
              refresh();
            }}
            opening={{
              title: `What should be done in “${workspace.name}”?`,
              hint: 'Say what you want in your own words. Claude looks through the folder, opens what it needs and writes what it makes into it.',
              placeholder: 'Describe what you want done…',
              suggestions: [
                'Read the brief and tell me exactly what is being asked',
                'Make a step-by-step plan for this assignment',
                'Complete the assignment and write the report as report.docx',
                'Explain the starter code to me',
              ],
            }}
          />
        )}
      </div>
    </div>
  );
}

/** What stands in for the message box until Claude can be used. */
function NeedsClaude({ ready }: { ready: boolean }) {
  if (ready) return null;
  return (
    <Callout tone="caution" icon={<AlertTriangle size={14} />} title="Claude is not set up yet">
      Working in a folder runs on Claude. In{' '}
      <Link to="/settings" className="underline">
        Settings
      </Link>
      , add your Anthropic key and allow cloud AI processing. What Claude reads from this folder is
      sent to Anthropic to be answered.
    </Callout>
  );
}
