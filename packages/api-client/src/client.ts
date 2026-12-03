import type {
  Account,
  AnswerResponse,
  ArchiveUploadResult,
  AskRequest,
  Assessment,
  Assignment,
  AssignmentPlan,
  AssistantConnectorTest,
  AssistantEvent,
  AssistantExtensions,
  AssistantFile,
  AssistantMessageRequest,
  AssistantProject,
  AssistantProjectDetail,
  AssistantStatus,
  AssistantThread,
  AssistantThreadSummary,
  AttemptResult,
  AttemptReview,
  AttentionReport,
  AuthStatus,
  ConceptMap,
  CouncilStartRequest,
  CouncilState,
  Course,
  CourseFolder,
  CourseInput,
  Dashboard,
  DocumentSummary,
  DriveConnectResult,
  DriveImportRequest,
  DriveImportResult,
  DriveListing,
  ExamProfile,
  ExplainAllRequest,
  Flashcard,
  GitHubIssue,
  GoogleDriveStatus,
  GuidedPages,
  HealthResponse,
  LearningSession,
  LocalFolderLink,
  LocalFolderLinkInput,
  LocalFolders,
  MasteryEstimate,
  Message,
  Note,
  NoteMode,
  NoteSaved,
  NoteSaveRequest,
  PageDetail,
  PageSummary,
  Platform,
  ProviderKeys,
  ProvidersResponse,
  QuizGenerateRequest,
  Recommendation,
  ResponseInput,
  SlideGuide,
  SlideGuideRequest,
  SlideGuideStatus,
  SlideNote,
  SlideNoteListItem,
  Topic,
  TranscriptStatus,
  UserSettings,
  TeamRunDecision,
  TeamStartRequest,
  TeamState,
  Workspace,
  Workspaces,
  WritingSamples,
} from '@studypilot/shared';

import { ApiError, NetworkError } from './errors';

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  signal?: AbortSignal;
  /** Multipart payload; `body` is ignored when this is set. */
  form?: FormData;
}

/**
 * The single HTTP boundary for the whole application.
 *
 * Both hosts construct one of these with their own {@link Platform}. The token
 * is fetched lazily and cached, so the web host (which has none) pays nothing
 * and the desktop host asks the Rust shell once.
 */
export class StudyPilotClient {
  #tokenPromise: Promise<string | null> | null = null;

  constructor(readonly platform: Platform) {}

  get baseUrl(): string {
    return this.platform.apiBaseUrl;
  }

  /** Absolute URL for a binary resource rendered directly by the browser. */
  url(path: string): string {
    return `${this.platform.apiBaseUrl}${path}`;
  }

  async #token(): Promise<string | null> {
    this.#tokenPromise ??= this.platform.getApiToken().catch(() => null);
    return this.#tokenPromise;
  }

  /** Drop the cached token, e.g. after a 401 when the sidecar restarted. */
  resetToken(): void {
    this.#tokenPromise = null;
  }

  /**
   * Credentials for one request, whichever host this is.
   *
   * Built in one place because there are two kinds and two call sites: the
   * JSON requests below, and the binary fetches behind `fetchBlobUrl`. When
   * those drifted apart, the reader's PDF and page previews were the only
   * thing in the application still sending the desktop token alone — they
   * 401'd on a hosted deployment while every other screen worked.
   */
  async #authHeaders(): Promise<Record<string, string>> {
    const headers: Record<string, string> = {};

    const token = await this.#token();
    if (token) headers['x-studypilot-token'] = token;

    // A delegated identity (Neon Auth) supplies a short-lived bearer token.
    // Resolved per request, never cached here: these expire in 15 minutes and
    // the auth client refreshes them behind this call.
    if (this.platform.getBearerToken) {
      try {
        const bearer = await this.platform.getBearerToken();
        if (bearer) headers.authorization = `Bearer ${bearer}`;
      } catch {
        // No token means not signed in; the backend answers 401 and the app
        // shows its sign-in screen, which is the right outcome either way.
      }
    }

    return headers;
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const { method = 'GET', body, query, signal, form } = options;

    let url = `${this.platform.apiBaseUrl}${path}`;
    if (query) {
      const params = new URLSearchParams();
      for (const [key, value] of Object.entries(query)) {
        if (value !== undefined && value !== null) params.set(key, String(value));
      }
      const encoded = params.toString();
      if (encoded) url += `?${encoded}`;
    }

    const headers = await this.#authHeaders();
    if (body !== undefined && !form) headers['content-type'] = 'application/json';

    let response: Response;
    try {
      response = await fetch(url, {
        method,
        headers,
        body: form ?? (body === undefined ? undefined : JSON.stringify(body)),
        signal,
        // Hosted deployments authenticate with a session cookie and are served
        // same-origin (the frontend host rewrites /api/* to the backend), so
        // same-origin is both sufficient and the tighter of the two options.
        credentials: 'same-origin',
      });
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
      throw new NetworkError('Could not reach the StudyPilot backend. Check that it is running.');
    }

    if (response.status === 204) return undefined as T;

    if (!response.ok) {
      let detail = `Request failed with status ${response.status}`;
      let code: string | undefined;
      try {
        const payload = (await response.json()) as { detail?: unknown; code?: string };
        if (typeof payload.detail === 'string') {
          detail = payload.detail;
        } else if (Array.isArray(payload.detail)) {
          // FastAPI validation errors arrive as a list of per-field problems.
          detail = payload.detail
            .map((item) => {
              const entry = item as { loc?: unknown[]; msg?: string };
              const field = Array.isArray(entry.loc) ? entry.loc.slice(1).join('.') : '';
              return field ? `${field}: ${entry.msg ?? ''}` : (entry.msg ?? '');
            })
            .filter(Boolean)
            .join('; ');
        }
        code = payload.code;
      } catch {
        // Non-JSON error body; keep the status-based message.
      }
      if (response.status === 401) this.resetToken();
      throw new ApiError(detail, response.status, code);
    }

    const text = await response.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  // --- health and providers -------------------------------------------
  health = () => this.request<HealthResponse>('/api/health');
  /** Unauthenticated liveness probe; used while the sidecar is starting. */
  liveness = () => this.request<{ status: string; version: string }>('/healthz');
  providers = () => this.request<ProvidersResponse>('/api/providers');

  // --- accounts (hosted deployments only) ------------------------------
  /**
   * Ask whether this deployment needs a sign-in, and whether we have one.
   *
   * The desktop backend does not mount these routes at all, so a 404 is the
   * correct, expected answer there and means "no accounts, carry on".
   */
  /**
   * Whether this deployment needs a sign-in, and who handles it.
   *
   * The desktop backend does not mount the account routes at all, so a 404
   * there genuinely means "this installation has no accounts" and the local
   * profile is the only user. That shortcut is restricted to the desktop
   * host on purpose: on a website a 404 means the API is missing or
   * misrouted, and answering "nobody needs to sign in" would open the whole
   * interface as though it were an authenticated session. A hosted
   * deployment fails closed — the error reaches the gate, which says the
   * backend is unreachable.
   */
  authStatus = async (): Promise<AuthStatus> => {
    try {
      return await this.request<AuthStatus>('/api/auth/status');
    } catch (error) {
      if (this.platform.kind === 'desktop' && error instanceof ApiError && error.isNotFound) {
        return {
          authenticated: true,
          requires_authentication: false,
          registration_open: false,
          provider: 'builtin',
          account: null,
        };
      }
      throw error;
    }
  };

  register = (email: string, password: string, displayName = '') =>
    this.request<Account>('/api/auth/register', {
      method: 'POST',
      body: { email, password, display_name: displayName },
    });

  login = (email: string, password: string) =>
    this.request<Account>('/api/auth/login', {
      method: 'POST',
      body: { email, password },
    });

  logout = () => this.request<void>('/api/auth/logout', { method: 'POST' });

  logoutEverywhere = () => this.request<void>('/api/auth/logout-everywhere', { method: 'POST' });

  changePassword = (currentPassword: string, newPassword: string) =>
    this.request<void>('/api/auth/change-password', {
      method: 'POST',
      body: { current_password: currentPassword, new_password: newPassword },
    });

  // --- settings --------------------------------------------------------
  settings = () => this.request<UserSettings>('/api/settings');
  updateSettings = (patch: Partial<UserSettings>) =>
    this.request<UserSettings>('/api/settings', { method: 'PATCH', body: patch });

  // --- courses ---------------------------------------------------------
  courses = () => this.request<Course[]>('/api/courses');
  course = (id: string) => this.request<Course>(`/api/courses/${id}`);
  createCourse = (input: CourseInput) =>
    this.request<Course>('/api/courses', { method: 'POST', body: input });
  updateCourse = (id: string, patch: Partial<CourseInput> & { archived?: boolean }) =>
    this.request<Course>(`/api/courses/${id}`, { method: 'PATCH', body: patch });
  deleteCourse = (id: string) => this.request<void>(`/api/courses/${id}`, { method: 'DELETE' });
  courseTopics = (id: string) => this.request<Topic[]>(`/api/courses/${id}/topics`);
  conceptMap = (courseId: string) =>
    this.request<ConceptMap>(`/api/courses/${courseId}/concept-map`);

  // --- documents -------------------------------------------------------
  documents = (courseId?: string) =>
    this.request<DocumentSummary[]>('/api/documents', { query: { course_id: courseId } });
  document = (id: string) => this.request<DocumentSummary>(`/api/documents/${id}`);

  uploadDocument = (
    courseId: string,
    file: File,
    options: {
      title?: string;
      kind?: string;
      allowCloud?: boolean;
      signal?: AbortSignal;
      folderId?: string;
    } = {},
  ) => {
    const form = new FormData();
    form.append('file', file);
    if (options.title) form.append('title', options.title);
    if (options.folderId) form.append('folder_id', options.folderId);
    if (options.kind) form.append('kind', options.kind);
    // Image and audio briefs are read by a model; this is the per-request
    // consent for a cloud one. PDFs ignore it.
    if (options.allowCloud) form.append('allow_cloud', 'true');
    return this.request<import('@studypilot/shared').UploadResult>(
      `/api/courses/${courseId}/documents`,
      // Aborting closes the connection, and the backend does not keep a file
      // whose sender hung up.
      { method: 'POST', form, signal: options.signal },
    );
  };

  /** A .zip or .rar: every readable member becomes its own document. */
  uploadArchive = (
    courseId: string,
    file: File,
    options: { kind?: string; allowCloud?: boolean; signal?: AbortSignal; folderId?: string } = {},
  ) => {
    const form = new FormData();
    form.append('file', file);
    if (options.kind) form.append('kind', options.kind);
    if (options.folderId) form.append('folder_id', options.folderId);
    if (options.allowCloud) form.append('allow_cloud', 'true');
    return this.request<ArchiveUploadResult>(`/api/courses/${courseId}/documents/archive`, {
      method: 'POST',
      form,
      signal: options.signal,
    });
  };

  /** Say what a document is: a lecture, a past exam paper, an assignment, a textbook. */
  setDocumentKind = (id: string, kind: string) =>
    this.request<DocumentSummary>(`/api/documents/${id}`, { method: 'PATCH', body: { kind } });
  deleteDocument = (id: string) => this.request<void>(`/api/documents/${id}`, { method: 'DELETE' });
  pages = (documentId: string) => this.request<PageSummary[]>(`/api/documents/${documentId}/pages`);
  page = (documentId: string, pageNumber: number) =>
    this.request<PageDetail>(`/api/documents/${documentId}/pages/${pageNumber}`);
  documentTopics = (documentId: string) =>
    this.request<Topic[]>(`/api/documents/${documentId}/topics`);

  /** URL of the original PDF, for client-side rendering. */
  documentFileUrl = (documentId: string) => this.url(`/api/documents/${documentId}/file`);
  /** URL of a server-rendered page image, used as the reader's fallback. */
  pagePreviewUrl = (documentId: string, pageNumber: number) =>
    this.url(`/api/documents/${documentId}/pages/${pageNumber}/preview`);

  /**
   * Fetch a protected binary as a blob URL.
   *
   * `<img src>` and pdf.js cannot attach the token header, so authenticated
   * binaries are fetched here and handed to them as object URLs.
   */
  async fetchBlobUrl(path: string, signal?: AbortSignal): Promise<string> {
    const headers = await this.#authHeaders();
    const response = await fetch(this.url(path), {
      headers,
      signal,
      credentials: 'same-origin',
    });
    if (!response.ok) throw new ApiError(`Could not load ${path}`, response.status);
    return URL.createObjectURL(await response.blob());
  }

  // --- provider keys (desktop) ------------------------------------------
  providerKeys = () => this.request<ProviderKeys>('/api/keys');
  setProviderKey = (provider: string, key: string) =>
    this.request<ProviderKeys>(`/api/keys/${provider}`, { method: 'POST', body: { key } });
  deleteProviderKey = (provider: string) =>
    this.request<ProviderKeys>(`/api/keys/${provider}`, { method: 'DELETE' });

  // --- Google Drive -----------------------------------------------------
  googleDrive = () => this.request<GoogleDriveStatus>('/api/integrations/google');
  connectGoogleDrive = (openBrowser: boolean) =>
    this.request<DriveConnectResult>('/api/integrations/google/connect', {
      method: 'POST',
      body: { open_browser: openBrowser },
    });
  disconnectGoogleDrive = () =>
    this.request<GoogleDriveStatus>('/api/integrations/google', { method: 'DELETE' });
  driveFiles = (folder: string, signal?: AbortSignal) =>
    this.request<DriveListing>('/api/integrations/google/files', {
      query: { folder },
      signal,
    });
  importFromDrive = (body: DriveImportRequest) =>
    this.request<DriveImportResult>('/api/integrations/google/import', {
      method: 'POST',
      body,
    });
  syncDriveLink = (linkId: string) =>
    this.request<DriveImportResult>(`/api/integrations/google/links/${linkId}/sync`, {
      method: 'POST',
    });
  unlinkDriveFolder = (linkId: string) =>
    this.request<GoogleDriveStatus>(`/api/integrations/google/links/${linkId}`, {
      method: 'DELETE',
    });

  // --- folders on this Mac ---------------------------------------------
  localFolders = () => this.request<LocalFolders>('/api/local-folders');
  linkLocalFolder = (body: LocalFolderLinkInput) =>
    this.request<LocalFolderLink>('/api/local-folders', { method: 'POST', body });
  rescanLocalFolder = (linkId: string) =>
    this.request<LocalFolderLink>(`/api/local-folders/${linkId}/scan`, { method: 'POST' });
  cancelLocalFolderScan = (linkId: string) =>
    this.request<LocalFolderLink>(`/api/local-folders/${linkId}/cancel`, { method: 'POST' });
  unlinkLocalFolder = (linkId: string) =>
    this.request<LocalFolders>(`/api/local-folders/${linkId}`, { method: 'DELETE' });

  // --- assignment guides ----------------------------------------------
  assignments = (courseId: string) =>
    this.request<Assignment[]>(`/api/courses/${courseId}/assignments`);
  assignmentPlan = (documentId: string) =>
    this.request<AssignmentPlan>(`/api/assignments/${documentId}/plan`);
  draftAssignmentPlan = (
    documentId: string,
    options: { allowCloud?: boolean; provider?: string | null } = {},
    signal?: AbortSignal,
  ) =>
    this.request<AssignmentPlan>(`/api/assignments/${documentId}/plan`, {
      method: 'POST',
      body: { allow_cloud: options.allowCloud ?? false, provider: options.provider ?? null },
      signal,
    });
  setStepApproval = (planId: string, stepIndex: number, approval: 'approved' | 'declined') =>
    this.request<AssignmentPlan>(`/api/assignments/plans/${planId}/steps/${stepIndex}/approval`, {
      method: 'POST',
      body: { approval },
    });
  attemptReviews = (planId: string) =>
    this.request<AttemptReview[]>(`/api/assignments/plans/${planId}/attempts`);
  checkAttempt = (
    planId: string,
    stepIndex: number,
    body: { text: string; allowCloud: boolean; provider?: string | null },
  ) =>
    this.request<AttemptReview>(`/api/assignments/plans/${planId}/steps/${stepIndex}/attempts`, {
      method: 'POST',
      body: { text: body.text, allow_cloud: body.allowCloud, provider: body.provider ?? null },
    });

  // --- tutor -----------------------------------------------------------
  ask = (request: AskRequest, signal?: AbortSignal) =>
    this.request<AnswerResponse>('/api/tutor/ask', {
      method: 'POST',
      body: request,
      signal,
    });

  /** A GitHub issue or pull request with its comments, as text to attach to a question. */
  importGitHubIssue = (reference: string) =>
    this.request<GitHubIssue>('/api/tutor/github-issue', {
      method: 'POST',
      body: { reference },
    });

  sessions = (limit = 20) => this.request<LearningSession[]>('/api/sessions', { query: { limit } });
  session = (id: string) => this.request<LearningSession>(`/api/sessions/${id}`);
  resumeSession = (documentId: string) =>
    this.request<LearningSession>('/api/sessions/resume', {
      method: 'POST',
      query: { document_id: documentId },
    });
  updateSession = (
    id: string,
    patch: {
      current_page?: number;
      current_topic?: string;
      learning_mode?: string;
      slides_since_checkpoint?: number;
    },
  ) => this.request<LearningSession>(`/api/sessions/${id}`, { method: 'PATCH', body: patch });
  messages = (sessionId: string) => this.request<Message[]>(`/api/sessions/${sessionId}/messages`);
  deleteSession = (id: string) => this.request<void>(`/api/sessions/${id}`, { method: 'DELETE' });

  // --- assessment ------------------------------------------------------
  generateAssessment = (request: QuizGenerateRequest) =>
    this.request<Assessment>('/api/assessments/generate', { method: 'POST', body: request });
  assessments = (query: { course_id?: string; kind?: string } = {}) =>
    this.request<Assessment[]>('/api/assessments', { query });
  assessment = (id: string) => this.request<Assessment>(`/api/assessments/${id}`);
  submitAssessment = (id: string, responses: ResponseInput[], allowCloud = false) =>
    this.request<AttemptResult>(`/api/assessments/${id}/submit`, {
      method: 'POST',
      body: { responses, allow_cloud: allowCloud },
    });
  attempt = (assessmentId: string, attemptId: string) =>
    this.request<AttemptResult>(`/api/assessments/${assessmentId}/attempts/${attemptId}`);

  // --- flashcards ------------------------------------------------------
  generateFlashcards = (request: {
    course_id: string;
    document_id?: string | null;
    topic_slug?: string | null;
    count?: number;
    allow_cloud?: boolean;
    exam_style?: boolean | null;
  }) => this.request<Flashcard[]>('/api/flashcards/generate', { method: 'POST', body: request });
  flashcards = (
    query: {
      course_id?: string;
      document_id?: string;
      due_only?: boolean;
      limit?: number;
    } = {},
  ) => this.request<Flashcard[]>('/api/flashcards', { query });
  reviewFlashcard = (id: string, rating: number) =>
    this.request<Flashcard>(`/api/flashcards/${id}/review`, {
      method: 'POST',
      body: { rating },
    });
  suspendFlashcard = (id: string) =>
    this.request<Flashcard>(`/api/flashcards/${id}/suspend`, { method: 'POST' });

  // --- notes -----------------------------------------------------------
  generateNote = (request: {
    course_id: string;
    document_id?: string | null;
    mode: NoteMode;
    topic_slug?: string | null;
    title?: string | null;
    allow_cloud?: boolean;
  }) => this.request<Note>('/api/notes/generate', { method: 'POST', body: request });
  notes = (courseId?: string) =>
    this.request<Note[]>('/api/notes', { query: { course_id: courseId } });
  note = (id: string) => this.request<Note>(`/api/notes/${id}`);
  saveNote = (id: string, body: NoteSaveRequest) =>
    this.request<NoteSaved>(`/api/notes/${id}/save`, { method: 'POST', body });
  updateNote = (id: string, patch: { title?: string; body_markdown?: string }) =>
    this.request<Note>(`/api/notes/${id}`, { method: 'PATCH', body: patch });
  deleteNote = (id: string) => this.request<void>(`/api/notes/${id}`, { method: 'DELETE' });

  // --- slide guides ----------------------------------------------------
  slideGuide = (documentId: string, page: number) =>
    this.request<SlideGuideStatus>(`/api/documents/${documentId}/pages/${page}/guide`);
  writeSlideGuide = (documentId: string, page: number, body: SlideGuideRequest) =>
    this.request<SlideGuide>(`/api/documents/${documentId}/pages/${page}/guide`, {
      method: 'POST',
      body,
    });
  guidedPages = (documentId: string) =>
    this.request<GuidedPages>(`/api/documents/${documentId}/guides`);
  explainAll = (documentId: string, body: ExplainAllRequest) =>
    this.request<GuidedPages>(`/api/documents/${documentId}/guides/explain-all`, {
      method: 'POST',
      body,
    });
  stopExplaining = (documentId: string) =>
    this.request<GuidedPages>(`/api/documents/${documentId}/guides/explain-all`, {
      method: 'DELETE',
    });

  // --- class transcripts and slide notes ---------------------------------
  transcript = (documentId: string) =>
    this.request<TranscriptStatus>(`/api/documents/${documentId}/transcript`);
  uploadTranscript = (documentId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return this.request<TranscriptStatus>(`/api/documents/${documentId}/transcript`, {
      method: 'PUT',
      form,
    });
  };
  deleteTranscript = (documentId: string) =>
    this.request<TranscriptStatus>(`/api/documents/${documentId}/transcript`, {
      method: 'DELETE',
    });
  // --- folders on this Mac that Claude works in ----------------------------
  workspaces = (courseId?: string) =>
    this.request<Workspaces>('/api/workspaces', { query: { course_id: courseId } });
  /** Link a folder. Returns at once: nothing in it is read. */
  linkWorkspace = (body: { course_id: string; path: string; folder_id?: string }) =>
    this.request<Workspace>('/api/workspaces', { method: 'POST', body });
  unlinkWorkspace = (id: string) =>
    this.request<Workspaces>(`/api/workspaces/${id}`, { method: 'DELETE' });

  // --- several models working in a linked folder --------------------------
  teamState = (workspaceId: string, allowCloud: boolean) =>
    this.request<TeamState>(`/api/workspaces/${workspaceId}/team`, {
      query: { allow_cloud: allowCloud },
    });
  startTeam = (workspaceId: string, body: TeamStartRequest) =>
    this.request<TeamState>(`/api/workspaces/${workspaceId}/team`, { method: 'POST', body });
  answerTeam = (workspaceId: string, answers: Record<string, string>) =>
    this.request<TeamState>(`/api/workspaces/${workspaceId}/team/answers`, {
      method: 'POST',
      body: { answers },
    });
  decideTeamRun = (workspaceId: string, body: TeamRunDecision) =>
    this.request<TeamState>(`/api/workspaces/${workspaceId}/team/run`, { method: 'POST', body });
  stopTeam = (workspaceId: string) =>
    this.request<TeamState>(`/api/workspaces/${workspaceId}/team`, { method: 'DELETE' });

  // --- the student's own writing ------------------------------------------
  writingSamples = () => this.request<WritingSamples>('/api/writing-samples');
  addWritingSample = (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return this.request<WritingSamples>('/api/writing-samples', { method: 'POST', form });
  };
  removeWritingSample = (id: string) =>
    this.request<WritingSamples>(`/api/writing-samples/${id}`, { method: 'DELETE' });

  slideNote = (documentId: string, page: number) =>
    this.request<SlideNote>(`/api/documents/${documentId}/pages/${page}/note`);
  slideNotes = (query: { course_id?: string; document_id?: string } = {}) =>
    this.request<SlideNoteListItem[]>('/api/slide-notes', { query });
  saveSlideNote = (documentId: string, page: number, text: string) =>
    this.request<SlideNote>(`/api/documents/${documentId}/pages/${page}/note`, {
      method: 'PUT',
      body: { text },
    });

  // --- folders -------------------------------------------------------------
  folders = (courseId: string) => this.request<CourseFolder[]>(`/api/courses/${courseId}/folders`);
  createFolder = (courseId: string, name: string, section: CourseFolder['section']) =>
    this.request<CourseFolder[]>(`/api/courses/${courseId}/folders`, {
      method: 'POST',
      body: { name, section },
    });
  renameFolder = (folderId: string, name: string) =>
    this.request<CourseFolder[]>(`/api/folders/${folderId}`, { method: 'PATCH', body: { name } });
  /**
   * Delete a folder. A folder of lectures leaves them in the course; a folder
   * of an assignment takes the assignment's files with it, and its briefs too
   * unless `keepBriefs`.
   */
  deleteFolder = (folderId: string, options: { keepBriefs?: boolean } = {}) =>
    this.request<CourseFolder[]>(`/api/folders/${folderId}`, {
      method: 'DELETE',
      query: options.keepBriefs ? { keep_briefs: true } : undefined,
    });
  /** Delete an assignment's files that are in no folder any more. */
  deleteUnfiledAssignmentFiles = (courseId: string) =>
    this.request<{ removed: number }>(`/api/courses/${courseId}/assignment-files/unfiled`, {
      method: 'DELETE',
    });
  /** File a document in a folder of its course; an empty id takes it out. */
  setDocumentFolder = (id: string, folderId: string) =>
    this.request<DocumentSummary>(`/api/documents/${id}`, {
      method: 'PATCH',
      body: { folder_id: folderId },
    });

  // --- models working an assignment out together ---------------------------
  councilState = (documentId: string, allowCloud: boolean) =>
    this.request<CouncilState>(`/api/assignments/${documentId}/council`, {
      query: { allow_cloud: allowCloud },
    });
  startCouncil = (documentId: string, kind: 'guide' | 'solution', body: CouncilStartRequest) =>
    this.request<CouncilState>(`/api/assignments/${documentId}/council/${kind}`, {
      method: 'POST',
      body,
    });
  stopCouncil = (documentId: string, kind: 'guide' | 'solution') =>
    this.request<CouncilState>(`/api/assignments/${documentId}/council/${kind}`, {
      method: 'DELETE',
    });

  // --- past papers --------------------------------------------------------
  examProfile = (courseId: string) =>
    this.request<ExamProfile>(`/api/courses/${courseId}/exam-profile`);
  analysePastPapers = (courseId: string, allowCloud: boolean) =>
    this.request<ExamProfile>(`/api/courses/${courseId}/exam-profile`, {
      method: 'POST',
      body: { allow_cloud: allowCloud },
    });
  forgetExamProfile = (courseId: string) =>
    this.request<ExamProfile>(`/api/courses/${courseId}/exam-profile`, { method: 'DELETE' });

  // --- analytics -------------------------------------------------------
  dashboard = () => this.request<Dashboard>('/api/dashboard');
  mastery = (courseId?: string) =>
    this.request<MasteryEstimate[]>('/api/analytics/mastery', {
      query: { course_id: courseId },
    });
  recommendations = (courseId?: string) =>
    this.request<Recommendation[]>('/api/analytics/recommendations', {
      query: { course_id: courseId },
    });

  // --- attention (experimental) ----------------------------------------
  attentionReport = (documentId: string) =>
    this.request<AttentionReport>(`/api/attention/${documentId}`);
  recordAttention = (
    documentId: string,
    samples: Array<{
      page_number: number;
      element_index: number;
      dwell_ms: number;
      source?: 'simulated' | 'webcam';
    }>,
  ) =>
    this.request<AttentionReport>('/api/attention/samples', {
      method: 'POST',
      body: { document_id: documentId, samples },
    });
  deleteAttention = (documentId: string) =>
    this.request<{ deleted: boolean; detail: string }>(`/api/attention/${documentId}`, {
      method: 'DELETE',
    });

  // --- the Claude chat -------------------------------------------------
  assistantStatus = () => this.request<AssistantStatus>('/api/assistant');
  saveAssistantKey = (key: string) =>
    this.request<AssistantStatus>('/api/assistant/key', { method: 'PUT', body: { key } });
  deleteAssistantKey = () =>
    this.request<AssistantStatus>('/api/assistant/key', { method: 'DELETE' });

  assistantProjects = () => this.request<AssistantProject[]>('/api/assistant/projects');
  assistantProject = (projectId: string) =>
    this.request<AssistantProjectDetail>(`/api/assistant/projects/${projectId}`);
  createAssistantProject = (body: { name: string; description?: string; instructions?: string }) =>
    this.request<AssistantProjectDetail>('/api/assistant/projects', { method: 'POST', body });
  updateAssistantProject = (
    projectId: string,
    body: { name?: string; description?: string; instructions?: string },
  ) =>
    this.request<AssistantProjectDetail>(`/api/assistant/projects/${projectId}`, {
      method: 'PATCH',
      body,
    });
  deleteAssistantProject = (projectId: string) =>
    this.request<void>(`/api/assistant/projects/${projectId}`, { method: 'DELETE' });
  addAssistantProjectFile = (projectId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return this.request<AssistantFile>(`/api/assistant/projects/${projectId}/files`, {
      method: 'POST',
      form,
    });
  };

  assistantThreads = (projectId?: string) =>
    this.request<AssistantThreadSummary[]>('/api/assistant/threads', {
      query: { project_id: projectId },
    });
  assistantThread = (threadId: string) =>
    this.request<AssistantThread>(`/api/assistant/threads/${threadId}`);
  createAssistantThread = (body: {
    project_id?: string | null;
    workspace_id?: string | null;
    model?: string;
  }) => this.request<AssistantThread>('/api/assistant/threads', { method: 'POST', body });
  updateAssistantThread = (threadId: string, body: { title?: string; project_id?: string }) =>
    this.request<AssistantThread>(`/api/assistant/threads/${threadId}`, {
      method: 'PATCH',
      body,
    });
  deleteAssistantThread = (threadId: string) =>
    this.request<void>(`/api/assistant/threads/${threadId}`, { method: 'DELETE' });
  addAssistantAttachment = (threadId: string, file: File, signal?: AbortSignal) => {
    const form = new FormData();
    form.append('file', file);
    return this.request<AssistantFile>(`/api/assistant/threads/${threadId}/attachments`, {
      method: 'POST',
      form,
      signal,
    });
  };
  deleteAssistantAttachment = (attachmentId: string) =>
    this.request<void>(`/api/assistant/attachments/${attachmentId}`, { method: 'DELETE' });
  assistantAttachmentPath = (attachmentId: string) =>
    `/api/assistant/attachments/${attachmentId}/content`;
  stopAssistant = (threadId: string) =>
    this.request<void>(`/api/assistant/threads/${threadId}/stop`, { method: 'POST' });

  // Connectors and plugins: every change answers with the whole list.
  assistantExtensions = () => this.request<AssistantExtensions>('/api/assistant/extensions');
  addAssistantConnector = (body: { label: string; url: string; token?: string }) =>
    this.request<AssistantExtensions>('/api/assistant/connectors', { method: 'POST', body });
  updateAssistantConnector = (
    connectorId: string,
    body: { label?: string; url?: string; token?: string; enabled?: boolean },
  ) =>
    this.request<AssistantExtensions>(`/api/assistant/connectors/${connectorId}`, {
      method: 'PATCH',
      body,
    });
  deleteAssistantConnector = (connectorId: string) =>
    this.request<AssistantExtensions>(`/api/assistant/connectors/${connectorId}`, {
      method: 'DELETE',
    });
  testAssistantConnector = (connectorId: string) =>
    this.request<AssistantConnectorTest>(`/api/assistant/connectors/${connectorId}/test`, {
      method: 'POST',
    });
  /** Begin a sign-in to a connector; answers with the page to send the browser to. */
  connectAssistantConnector = (connectorId: string) =>
    this.request<{ authorization_url: string }>(
      `/api/assistant/connectors/${connectorId}/connect`,
      { method: 'POST' },
    );
  disconnectAssistantConnector = (connectorId: string) =>
    this.request<AssistantExtensions>(`/api/assistant/connectors/${connectorId}/disconnect`, {
      method: 'POST',
    });
  addAssistantPlugin = (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return this.request<AssistantExtensions>('/api/assistant/plugins', { method: 'POST', form });
  };
  updateAssistantPlugin = (pluginId: string, enabled: boolean) =>
    this.request<AssistantExtensions>(`/api/assistant/plugins/${pluginId}`, {
      method: 'PATCH',
      body: { enabled },
    });
  deleteAssistantPlugin = (pluginId: string) =>
    this.request<AssistantExtensions>(`/api/assistant/plugins/${pluginId}`, { method: 'DELETE' });

  /**
   * Send a message and hand each event of the reply to `onEvent` as it arrives.
   *
   * The reply is a stream of JSON lines rather than one JSON body, so it does
   * not go through `request`: the body is read a chunk at a time, and a line
   * split across two chunks is held until its end arrives. Resolves when the
   * stream closes; a refusal before the stream starts rejects like any other
   * request.
   */
  async sendAssistantMessage(
    threadId: string,
    body: AssistantMessageRequest,
    onEvent: (event: AssistantEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    const headers = await this.#authHeaders();
    headers['content-type'] = 'application/json';
    let response: Response;
    try {
      response = await fetch(this.url(`/api/assistant/threads/${threadId}/messages`), {
        method: 'POST',
        headers,
        body: JSON.stringify(body),
        signal,
        credentials: 'same-origin',
      });
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
      throw new NetworkError('Could not reach the StudyPilot backend. Check that it is running.');
    }
    if (!response.ok) {
      let detail = `Request failed with status ${response.status}`;
      try {
        const payload = (await response.json()) as { detail?: unknown };
        if (typeof payload.detail === 'string') detail = payload.detail;
      } catch {
        // Not JSON; the status says enough.
      }
      if (response.status === 401) this.resetToken();
      throw new ApiError(detail, response.status);
    }
    if (!response.body) throw new NetworkError('The reply could not be read.');

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = '';
    const emit = (line: string) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      try {
        onEvent(JSON.parse(trimmed) as AssistantEvent);
      } catch {
        // A line that is not JSON is not an event; skip it rather than end the reply.
      }
    };
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      const lines = pending.split('\n');
      pending = lines.pop() ?? '';
      lines.forEach(emit);
    }
    emit(pending + decoder.decode());
  }

  // --- privacy ---------------------------------------------------------
  exportData = () => this.request<Record<string, unknown>>('/api/privacy/export');
  deleteAllData = () =>
    this.request<{ deleted: boolean; detail: string }>('/api/privacy/data', {
      method: 'DELETE',
    });
}
