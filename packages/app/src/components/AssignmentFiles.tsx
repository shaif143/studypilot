/**
 * What comes with an assignment, and how the student writes.
 *
 * An assignment is rarely one PDF. It is a brief and a starter notebook, a
 * data file, a template, a zip of all of them. Those are added here, beside
 * the brief: as files, as a whole folder, as an archive that is unpacked, or
 * (in the Mac app) as a folder linked where it is. The models that work on
 * the assignment are given every one of them.
 *
 * They live in the brief's folder. A brief that is in no folder is given one
 * of its own the first time a file is added, named after it.
 *
 * The other card is the student's own writing: samples that show the models
 * the tone and shape a finished report should have.
 */
import type { CourseFolder, DocumentSummary, LocalFolderLink } from '@studypilot/shared';
import { Button, Callout, Card, SectionHeading, Spinner } from '@studypilot/ui';
import {
  AlertTriangle,
  FileText,
  FolderOpen,
  FolderSymlink,
  PenLine,
  RefreshCw,
  Trash2,
  Unlink,
  Upload,
  X,
} from 'lucide-react';
import { useCallback, useMemo, useRef, useState } from 'react';

import { useApp } from '../context';
import {
  describeError,
  useDeleteDocument,
  useDocuments,
  useFolderActions,
  useFolders,
  useLocalFolders,
  useRescanLocalFolder,
  useSetDocumentFolder,
  useSettings,
  useUnlinkLocalFolder,
  useUploadArchive,
  useUploadDocument,
  useWorkspaceActions,
  useWorkspaces,
  useWritingSampleActions,
  useWritingSamples,
} from '../hooks/queries';
import { ACCEPT_ATTRIBUTE, isArchive, partitionFiles, relativePathOf } from '../lib/uploads';
import { folderSummary } from './FolderChat';

/** The files that came with a brief: everything else filed in its folder. */
export function filesOfBrief(
  documents: DocumentSummary[] | undefined,
  brief: DocumentSummary,
): DocumentSummary[] {
  if (!brief.folder_id) return [];
  return (documents ?? []).filter(
    (document) =>
      document.folder_id === brief.folder_id &&
      document.id !== brief.id &&
      document.kind !== 'assignment',
  );
}

/** The files of a folder that are not briefs. */
export function filesInFolder(
  documents: DocumentSummary[] | undefined,
  folderId: string,
): DocumentSummary[] {
  return (documents ?? []).filter(
    (document) => document.folder_id === folderId && document.kind !== 'assignment',
  );
}

export interface AddProgress {
  running: boolean;
  total: number;
  done: number;
  current: string;
  /** Files that became readable documents. */
  added: number;
  /** What was left out or went wrong, a line each. */
  notes: string[];
}

const IDLE: AddProgress = { running: false, total: 0, done: 0, current: '', added: 0, notes: [] };
const MAX_NOTES = 8;
/** More files than this are not read without asking first. */
const LARGE_SELECTION = 60;

/** A large selection, held: reading it takes a long time, and there may be a faster way. */
export function HeldSelection({
  count,
  canLink,
  onRead,
  onCancel,
}: {
  count: number;
  /** In the Mac app a folder can be linked where it is, which takes no time. */
  canLink: boolean;
  onRead: () => void;
  onCancel: () => void;
}) {
  return (
    <Callout tone="caution" className="mt-3" icon={<AlertTriangle size={14} />}>
      <p>
        That is {count.toLocaleString()} files. Adding them reads and indexes every one, which takes
        several minutes for a folder this size.{' '}
        {canLink
          ? 'To work in the folder straight away, cancel and use “Link a folder on this Mac”: it reads nothing until it is needed.'
          : 'A data set is rarely worth adding: add the brief, the code and the documents.'}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button size="sm" onClick={onRead}>
          Read all {count.toLocaleString()}
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </Callout>
  );
}

/**
 * Add files to an assignment's folder, one after another. An archive is sent
 * whole and unpacked on the backend, each member becoming a file of its own.
 */
export function useAddAssignmentFiles(courseId: string) {
  const upload = useUploadDocument();
  const uploadArchive = useUploadArchive();
  const settings = useSettings();
  const allowCloud = Boolean(settings.data?.allow_cloud_processing);
  const [progress, setProgress] = useState<AddProgress>(IDLE);
  /** A selection too large to start without asking: every file is read one by one. */
  const [held, setHeld] = useState<{ files: File[]; folderId: string; count: number } | null>(null);
  const stop = useRef(false);

  const add = useCallback(
    async (candidates: File[], folderId: string, confirmed = false) => {
      const { accepted, rejected } = partitionFiles(candidates);
      if (!confirmed && accepted.length > LARGE_SELECTION) {
        setHeld({ files: candidates, folderId, count: accepted.length });
        return 0;
      }
      setHeld(null);
      const notes = rejected.map((item) => `${item.file.name}: ${item.reason}`);
      let added = 0;
      stop.current = false;
      setProgress({ running: true, total: accepted.length, done: 0, current: '', added, notes });
      for (const [index, file] of accepted.entries()) {
        if (stop.current) break;
        const name = relativePathOf(file);
        setProgress({
          running: true,
          total: accepted.length,
          done: index,
          current: name,
          added,
          notes: [...notes],
        });
        try {
          if (isArchive(file)) {
            const result = await uploadArchive.mutateAsync({
              courseId,
              file,
              kind: 'assignment_file',
              allowCloud,
              folderId,
            });
            for (const member of result.members) {
              if (member.status === 'indexed' || member.status === 'partial') added += 1;
              else if (member.detail) notes.push(`${member.path || file.name}: ${member.detail}`);
            }
          } else {
            const result = await upload.mutateAsync({
              courseId,
              file,
              kind: 'assignment_file',
              allowCloud,
              folderId,
            });
            if (result.status === 'indexed' || result.status === 'partial') added += 1;
            else notes.push(`${name}: ${result.document.status_detail || 'could not be read.'}`);
          }
        } catch (error) {
          notes.push(`${name}: ${describeError(error)}`);
        }
      }
      setProgress({
        running: false,
        total: accepted.length,
        done: accepted.length,
        current: '',
        added,
        notes,
      });
      return added;
    },
    [allowCloud, courseId, upload, uploadArchive],
  );

  return {
    progress,
    add,
    held,
    /** Read the held selection after all, or let it go. */
    confirmHeld: () => (held ? add(held.files, held.folderId, true) : Promise.resolve(0)),
    dropHeld: () => setHeld(null),
    stop: () => {
      stop.current = true;
    },
    clear: () => setProgress(IDLE),
  };
}

/** What an add is doing, and afterwards what it did. */
export function AddOutcome({
  progress,
  onStop,
  onDismiss,
}: {
  progress: AddProgress;
  onStop: () => void;
  onDismiss: () => void;
}) {
  if (progress.running) {
    return (
      <div
        role="status"
        className="mt-3 flex items-start gap-2 text-[0.75rem] text-[var(--text-secondary)]"
      >
        <span className="mt-0.5 shrink-0">
          <Spinner size={12} />
        </span>
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
          Reading {Math.min(progress.done + 1, progress.total)} of {progress.total}
          {progress.current ? `: ${progress.current}` : ''}
        </span>
        <button
          type="button"
          onClick={onStop}
          className="shrink-0 font-medium text-[var(--text-accent)] hover:underline"
        >
          Stop
        </button>
      </div>
    );
  }
  if (progress.total === 0 && progress.notes.length === 0) return null;
  return (
    <Callout
      tone={progress.notes.length > 0 ? 'caution' : 'neutral'}
      className="mt-3"
      icon={progress.notes.length > 0 ? <AlertTriangle size={14} /> : undefined}
    >
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p>
            {progress.added === 0
              ? 'No file was added.'
              : `${progress.added} file${progress.added === 1 ? '' : 's'} added and read.`}
          </p>
          {progress.notes.length > 0 ? (
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {progress.notes.slice(0, MAX_NOTES).map((note) => (
                <li key={note} className="[overflow-wrap:anywhere]">
                  {note}
                </li>
              ))}
              {progress.notes.length > MAX_NOTES ? (
                <li>and {progress.notes.length - MAX_NOTES} more left out.</li>
              ) : null}
            </ul>
          ) : null}
        </div>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss"
          className="shrink-0 rounded p-0.5 hover:bg-[var(--surface-hover)]"
        >
          <X size={12} />
        </button>
      </div>
    </Callout>
  );
}

/** Two hidden pickers, for files and for a whole folder, and what opens them. */
function usePickers(onPicked: (files: File[]) => void, what = 'this assignment') {
  const filesRef = useRef<HTMLInputElement>(null);
  const folderRef = useRef<HTMLInputElement>(null);
  const inputs = (
    <>
      <input
        ref={filesRef}
        type="file"
        multiple
        hidden
        aria-label={`Files for ${what}`}
        accept={ACCEPT_ATTRIBUTE}
        onChange={(event) => {
          onPicked(Array.from(event.target.files ?? []));
          event.target.value = '';
        }}
      />
      <input
        ref={folderRef}
        type="file"
        multiple
        hidden
        aria-label={`Folder for ${what}`}
        // A folder picker: not in React's typings, understood by every
        // browser the app runs in.
        {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
        onChange={(event) => {
          onPicked(Array.from(event.target.files ?? []));
          event.target.value = '';
        }}
      />
    </>
  );
  return {
    inputs,
    pickFiles: () => filesRef.current?.click(),
    pickFolder: () => folderRef.current?.click(),
  };
}

function linkSentence(link: LocalFolderLink): string {
  const scan = link.scan;
  if (scan && (scan.state === 'queued' || scan.state === 'running')) {
    if (!scan.total) return 'Reading the folder…';
    return `Reading ${Math.min(scan.done + 1, scan.total)} of ${scan.total}${scan.current ? `: ${scan.current}` : ''}`;
  }
  if (scan?.state === 'failed') return `The last read failed: ${scan.error}`;
  const counts = link.last_summary ?? {};
  const read = (counts.indexed ?? 0) + (counts.partial ?? 0) + (counts.unchanged ?? 0);
  return link.last_scanned_at ? `${read} file${read === 1 ? '' : 's'} read` : 'not read yet';
}

/**
 * The files of one assignment, on the brief's own page.
 */
export function AssignmentFiles({
  courseId,
  brief,
  onOpenFolder,
}: {
  courseId: string;
  brief: DocumentSummary;
  /** Open the chat that works in a linked folder. */
  onOpenFolder: (workspaceId: string) => void;
}) {
  const { platform } = useApp();
  const documents = useDocuments(courseId);
  const folders = useFolders(courseId);
  const folderActions = useFolderActions(courseId);
  const moveBrief = useSetDocumentFolder(courseId);
  const remove = useDeleteDocument();
  const localFolders = useLocalFolders();
  const rescan = useRescanLocalFolder();
  const unlink = useUnlinkLocalFolder();
  const { progress, add, stop, clear, held, confirmHeld, dropHeld } =
    useAddAssignmentFiles(courseId);
  const workspaces = useWorkspaces(courseId);
  const workspaceActions = useWorkspaceActions(courseId);
  const [problem, setProblem] = useState('');
  const linked = (workspaces.data?.workspaces ?? []).filter(
    (item) => Boolean(brief.folder_id) && item.folder_id === brief.folder_id,
  );
  const canLink = Boolean(platform.pickFolder) && Boolean(workspaces.data?.available);

  const files = useMemo(() => filesOfBrief(documents.data, brief), [brief, documents.data]);
  const links = (localFolders.data?.links ?? []).filter(
    (item) => Boolean(brief.folder_id) && item.folder_id === brief.folder_id,
  );
  const folderName = (folders.data ?? []).find((folder) => folder.id === brief.folder_id)?.name;

  /** The brief's folder, made now if it has none: its files have to live somewhere. */
  const ensureFolder = async (): Promise<string> => {
    if (brief.folder_id) return brief.folder_id;
    const before = new Set((folders.data ?? []).map((folder) => folder.id));
    const after: CourseFolder[] = await folderActions.create.mutateAsync({
      name: brief.title.slice(0, 200),
      section: 'assignments',
    });
    const made = after.find((folder) => !before.has(folder.id) && folder.section === 'assignments');
    if (!made) throw new Error('The folder for this assignment could not be made.');
    await moveBrief.mutateAsync({ id: brief.id, folderId: made.id });
    return made.id;
  };

  const addFiles = async (picked: File[]) => {
    if (picked.length === 0) return;
    setProblem('');
    try {
      await add(picked, await ensureFolder());
    } catch (error) {
      setProblem(describeError(error));
    }
  };
  const { inputs, pickFiles, pickFolder } = usePickers((picked) => void addFiles(picked));

  /** Link a folder where it is. Nothing in it is read, so this takes no time. */
  const linkFolder = async () => {
    if (!platform.pickFolder) return;
    setProblem('');
    try {
      const path = await platform.pickFolder();
      if (!path) return;
      const folderId = await ensureFolder();
      const made = await workspaceActions.link.mutateAsync({ path, folderId });
      onOpenFolder(made.id);
    } catch (error) {
      setProblem(describeError(error));
    }
  };

  const busy = progress.running || folderActions.create.isPending || moveBrief.isPending;

  return (
    <Card>
      <SectionHeading
        title="Files for this assignment"
        description="Whatever came with the brief: starter code, notebooks, data, a report template, the marking scheme, or a zip of all of it. The models read every file here when they work on the assignment."
      />
      {inputs}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" icon={<Upload size={14} />} disabled={busy} onClick={pickFiles}>
          Add files or a zip
        </Button>
        <Button size="sm" icon={<FolderOpen size={14} />} disabled={busy} onClick={pickFolder}>
          Add a folder
        </Button>
        {canLink ? (
          <Button
            size="sm"
            variant="primary"
            icon={<FolderSymlink size={14} />}
            loading={workspaceActions.link.isPending}
            disabled={busy}
            title="Instant: the folder is used where it is. Nothing is copied or indexed, and Claude opens what it needs."
            onClick={() => void linkFolder()}
          >
            Link a folder on this Mac
          </Button>
        ) : null}
      </div>

      {problem ? (
        <Callout tone="danger" className="mt-3" icon={<AlertTriangle size={14} />}>
          {problem}
        </Callout>
      ) : null}
      {held ? (
        <HeldSelection
          count={held.count}
          canLink={canLink}
          onRead={() => void confirmHeld()}
          onCancel={dropHeld}
        />
      ) : null}
      <AddOutcome progress={progress} onStop={stop} onDismiss={clear} />

      {linked.length > 0 ? (
        <ul aria-label="Folders on this Mac" className="mt-3 list-none space-y-1.5 !pl-0">
          {linked.map((item) => (
            <li
              key={item.id}
              className="flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-[var(--border-subtle)] px-2.5 py-1.5 text-[0.75rem]"
            >
              <FolderSymlink size={13} className="shrink-0 text-[var(--text-accent)]" />
              <span className="min-w-0 flex-1 basis-[10rem]">
                <span className="block truncate font-medium text-[var(--text-primary)]">
                  {item.name}
                </span>
                <span className="block text-[var(--text-secondary)] [overflow-wrap:anywhere]">
                  {folderSummary(item)}
                </span>
              </span>
              <Button size="sm" onClick={() => onOpenFolder(item.id)}>
                Work in it with Claude
              </Button>
            </li>
          ))}
        </ul>
      ) : null}

      {links.length > 0 ? (
        <ul aria-label="Linked folders" className="mt-3 space-y-1.5">
          {links.map((item) => {
            const scanning =
              item.scan !== null && (item.scan.state === 'queued' || item.scan.state === 'running');
            return (
              <li
                key={item.id}
                className="flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-[var(--border-subtle)] px-2.5 py-1.5 text-[0.75rem]"
              >
                <FolderSymlink size={13} className="shrink-0 text-[var(--text-accent)]" />
                <span className="min-w-0 flex-1 basis-[10rem]">
                  <span className="block truncate font-medium text-[var(--text-primary)]">
                    {item.path}
                  </span>
                  <span className="block text-[var(--text-secondary)] [overflow-wrap:anywhere]">
                    {linkSentence(item)}
                  </span>
                </span>
                {scanning ? <Spinner size={12} /> : null}
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<RefreshCw size={12} />}
                  disabled={scanning}
                  loading={rescan.isPending && rescan.variables === item.id}
                  onClick={() => rescan.mutate(item.id)}
                >
                  Read again
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Unlink size={12} />}
                  title="Stop following this folder. Its files leave the assignment; nothing on your Mac is deleted."
                  loading={unlink.isPending && unlink.variables === item.id}
                  onClick={() => unlink.mutate(item.id)}
                >
                  Unlink
                </Button>
              </li>
            );
          })}
        </ul>
      ) : null}

      {files.length > 0 ? (
        <ul aria-label="Files of this assignment" className="mt-3 space-y-0.5">
          {files.map((file) => {
            const readable = file.status === 'indexed' || file.status === 'partial';
            return (
              <li
                key={file.id}
                className="flex items-center gap-2 rounded-[var(--radius-control)] px-2 py-1 text-[0.8125rem] hover:bg-[var(--surface-hover)]"
              >
                <FileText size={13} className="shrink-0 text-[var(--text-secondary)]" />
                <span
                  className="min-w-0 flex-1 truncate text-[var(--text-primary)]"
                  title={file.original_filename}
                >
                  {file.original_filename || file.title}
                </span>
                <span
                  className={[
                    'shrink-0 text-[0.6875rem] tabular-nums',
                    readable ? 'text-[var(--text-muted)]' : 'text-[var(--signal-caution)]',
                  ].join(' ')}
                  title={readable ? undefined : file.status_detail}
                >
                  {readable
                    ? `${file.page_count} page${file.page_count === 1 ? '' : 's'}`
                    : file.status === 'pending'
                      ? 'reading…'
                      : 'not read'}
                </span>
                {file.source === 'local_folder' ? null : (
                  <button
                    type="button"
                    aria-label={`Remove ${file.original_filename || file.title}`}
                    title="Remove this file from the assignment"
                    disabled={remove.isPending && remove.variables === file.id}
                    onClick={() => remove.mutate(file.id)}
                    className="shrink-0 rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-sunken)] hover:text-[var(--signal-danger)] disabled:opacity-40"
                  >
                    <Trash2 size={12} />
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      ) : !progress.running && links.length === 0 ? (
        <p className="mt-3 text-[0.75rem] text-[var(--text-muted)]">
          No files yet. With none, the models work from the brief and your lectures alone.
        </p>
      ) : null}
      {folderName ? (
        <p className="mt-2 text-[0.6875rem] text-[var(--text-muted)]">
          Kept in the folder “{folderName}”. Text, code, notebooks, HTML, Word, PowerPoint and PDF
          files are read as they are; a zip is unpacked first.
        </p>
      ) : null}
    </Card>
  );
}

/**
 * "Add files" on a folder of the assignments list, for a folder that has no
 * brief chosen yet: the whole assignment can be dropped in first.
 */
export function useFolderAddFiles(courseId: string, folder: CourseFolder, canLink = false) {
  const { progress, add, stop, clear, held, confirmHeld, dropHeld } =
    useAddAssignmentFiles(courseId);
  const { inputs, pickFiles, pickFolder } = usePickers((picked) => {
    if (picked.length > 0) void add(picked, folder.id);
  }, folder.name);
  return {
    buttons: (
      <>
        {inputs}
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Add files to ${folder.name}`}
          title="Add files or a zip to this folder"
          disabled={progress.running}
          onClick={pickFiles}
        >
          <Upload size={13} />
        </Button>
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Add a folder to ${folder.name}`}
          title="Add a whole folder from your computer"
          disabled={progress.running}
          onClick={pickFolder}
        >
          <FolderOpen size={13} />
        </Button>
      </>
    ),
    outcome: (
      <>
        {held ? (
          <HeldSelection
            count={held.count}
            canLink={canLink}
            onRead={() => void confirmHeld()}
            onCancel={dropHeld}
          />
        ) : null}
        <AddOutcome progress={progress} onStop={stop} onDismiss={clear} />
      </>
    ),
  };
}

const SAMPLE_ACCEPT =
  '.docx,.pdf,.txt,.md,.markdown,.tex,.rtf,application/pdf,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document';

/** The student's own writing: what a finished report should sound like. */
export function WritingStyleCard() {
  const samples = useWritingSamples();
  const { add, remove } = useWritingSampleActions();
  const input = useRef<HTMLInputElement>(null);
  const list = samples.data?.samples ?? [];
  const full = list.length >= (samples.data?.max_samples ?? 5);

  return (
    <Card>
      <SectionHeading
        title="Your writing style"
        description="Add something you wrote yourself: an old report or an essay. When your models complete an assignment, they write it in your tone and layout. Only the manner is used, never what the sample says."
      />
      <input
        ref={input}
        type="file"
        hidden
        aria-label="A sample of your writing"
        accept={SAMPLE_ACCEPT}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) add.mutate(file);
          event.target.value = '';
        }}
      />
      {list.length > 0 ? (
        <ul aria-label="Your writing samples" className="mt-3 space-y-1">
          {list.map((sample) => (
            <li
              key={sample.id}
              className="flex items-start gap-2 rounded-[var(--radius-control)] border border-[var(--border-subtle)] px-2.5 py-1.5"
            >
              <PenLine size={13} className="mt-0.5 shrink-0 text-[var(--text-accent)]" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[0.8125rem] font-medium text-[var(--text-primary)]">
                  {sample.filename}
                </span>
                <span className="block text-[0.6875rem] text-[var(--text-muted)]">
                  {sample.word_count.toLocaleString()} words
                </span>
              </span>
              <button
                type="button"
                aria-label={`Remove ${sample.filename}`}
                disabled={remove.isPending && remove.variables === sample.id}
                onClick={() => remove.mutate(sample.id)}
                className="shrink-0 rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-sunken)] hover:text-[var(--signal-danger)] disabled:opacity-40"
              >
                <Trash2 size={12} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {add.error ? (
        <Callout tone="danger" className="mt-3" icon={<AlertTriangle size={14} />}>
          {describeError(add.error)}
        </Callout>
      ) : null}
      <Button
        size="sm"
        className="mt-3 w-full"
        icon={<Upload size={14} />}
        loading={add.isPending}
        disabled={full}
        onClick={() => input.current?.click()}
      >
        {list.length === 0 ? 'Add a sample of your writing' : 'Add another sample'}
      </Button>
      <p className="mt-2 text-[0.6875rem] text-[var(--text-muted)]">
        {full
          ? 'Five samples are kept. Remove one to add another.'
          : 'Word, PDF, text, Markdown or LaTeX. Used for every assignment, in every course.'}
      </p>
    </Card>
  );
}
