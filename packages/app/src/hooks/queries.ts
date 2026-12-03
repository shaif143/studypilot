/**
 * Data hooks.
 *
 * Every server interaction in the application goes through one of these, so
 * cache invalidation is defined once per concept rather than per screen. The
 * key factory keeps keys consistent and makes targeted invalidation possible
 * (uploading a document invalidates that course, not the whole cache).
 */
import { ApiError } from '@studypilot/api-client';
import type {
  AnswerResponse,
  ArchiveUploadResult,
  AskRequest,
  Assessment,
  Assignment,
  AssignmentPlan,
  AssistantConnectorTest,
  AssistantExtensions,
  AssistantFile,
  AssistantProject,
  AssistantProjectDetail,
  AssistantStatus,
  AssistantThread,
  AssistantThreadSummary,
  AttemptReview,
  AuthStatus,
  ConceptMap,
  CouncilStartRequest,
  CouncilState,
  Course,
  CourseFolder,
  CourseInput,
  Dashboard,
  DocumentSummary,
  DriveImportRequest,
  DriveImportResult,
  DriveListing,
  ExamProfile,
  ExplainAllRequest,
  Flashcard,
  GitHubIssue,
  GoogleDriveStatus,
  GuidedPages,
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
  UploadResult,
  UserSettings,
  TeamRunDecision,
  TeamStartRequest,
  TeamState,
  Workspace,
  Workspaces,
  WritingSamples,
} from '@studypilot/shared';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
  type UseQueryOptions,
} from '@tanstack/react-query';

import { useClient } from '../context';

export const keys = {
  auth: ['auth'] as const,
  health: ['health'] as const,
  providers: ['providers'] as const,
  settings: ['settings'] as const,
  dashboard: ['dashboard'] as const,
  courses: ['courses'] as const,
  course: (id: string) => ['courses', id] as const,
  courseTopics: (id: string) => ['courses', id, 'topics'] as const,
  conceptMap: (id: string) => ['courses', id, 'concept-map'] as const,
  attemptReviews: (planId: string) => ['assignments', 'plans', planId, 'attempts'] as const,
  documents: (courseId?: string) => ['documents', courseId ?? 'all'] as const,
  document: (id: string) => ['documents', id] as const,
  pages: (id: string) => ['documents', id, 'pages'] as const,
  page: (id: string, page: number) => ['documents', id, 'pages', page] as const,
  documentTopics: (id: string) => ['documents', id, 'topics'] as const,
  slideGuide: (id: string, page: number) => ['documents', id, 'pages', page, 'guide'] as const,
  guidedPages: (id: string) => ['documents', id, 'guides'] as const,
  transcript: (id: string) => ['documents', id, 'transcript'] as const,
  slideNote: (id: string, page: number) => ['documents', id, 'pages', page, 'note'] as const,
  examProfile: (courseId: string) => ['courses', courseId, 'exam-profile'] as const,
  folders: (courseId: string) => ['courses', courseId, 'folders'] as const,
  council: (documentId: string) => ['assignments', documentId, 'council'] as const,
  assistant: ['assistant', 'status'] as const,
  assistantThreads: ['assistant', 'threads'] as const,
  assistantThread: (id: string) => ['assistant', 'threads', id] as const,
  assistantProjects: ['assistant', 'projects'] as const,
  assistantExtensions: ['assistant', 'extensions'] as const,
  assistantProject: (id: string) => ['assistant', 'projects', id] as const,
  sessions: ['sessions'] as const,
  session: (id: string) => ['sessions', id] as const,
  messages: (id: string) => ['sessions', id, 'messages'] as const,
  assessments: (courseId?: string, kind?: string) =>
    ['assessments', courseId ?? 'all', kind ?? 'all'] as const,
  assessment: (id: string) => ['assessments', id] as const,
  flashcards: (courseId?: string, dueOnly?: boolean) =>
    ['flashcards', courseId ?? 'all', dueOnly ? 'due' : 'all'] as const,
  notes: (courseId?: string) => ['notes', courseId ?? 'all'] as const,
  note: (id: string) => ['notes', id] as const,
  mastery: (courseId?: string) => ['mastery', courseId ?? 'all'] as const,
  recommendations: (courseId?: string) => ['recommendations', courseId ?? 'all'] as const,
  attention: (documentId: string) => ['attention', documentId] as const,
  providerKeys: ['providerKeys'] as const,
  googleDrive: ['googleDrive'] as const,
  localFolders: ['localFolders'] as const,
  driveFiles: (folder: string) => ['googleDrive', 'files', folder] as const,
  assignments: (courseId: string) => ['assignments', courseId] as const,
  assignmentPlan: (documentId: string) => ['assignments', 'plan', documentId] as const,
};

/** Anything that changes as a side effect of studying. */
const PROGRESS_KEYS = [keys.dashboard, ['mastery'], ['recommendations'], ['flashcards']] as const;

/**
 * Drop everything the previous session cached and re-read the auth status.
 *
 * Called after every sign-in, sign-up and sign-out, by both providers.
 *
 * `queryClient.clear()` cannot be used here, and using it was a real bug: it
 * removes the auth query as well, and the gate's observer is then left holding
 * the removed query's last value with nothing to re-subscribe to. Nothing
 * re-renders, `refetchQueries` finds no matching query, and the cache empties
 * while the screen stays exactly as it was — a sign-out that appeared to fail,
 * and a sign-in that never arrived.
 *
 * So the auth query is *reset* (kept, re-fetched, observers notified) while
 * everything else is removed outright — removed rather than refetched, so no
 * request goes out for a session that may no longer exist.
 */
export async function resetSessionCache(queryClient: QueryClient): Promise<void> {
  queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== keys.auth[0] });
  await queryClient.resetQueries({ queryKey: keys.auth });
}

export function useAuthStatus() {
  const client = useClient();
  return useQuery<AuthStatus>({
    queryKey: keys.auth,
    queryFn: () => client.authStatus(),
    // The gate renders off this; never serve it stale after a sign-in or out.
    staleTime: 0,
    retry: 1,
  });
}

export function useLogin() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) =>
      client.login(email, password),
    // Everything cached belonged to the previous (signed-out) state, and the
    // gate must see the new status before this resolves.
    onSuccess: () => resetSessionCache(queryClient),
  });
}

export function useRegister() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      email,
      password,
      displayName,
    }: {
      email: string;
      password: string;
      displayName?: string;
    }) => client.register(email, password, displayName ?? ''),
    onSuccess: () => resetSessionCache(queryClient),
  });
}

export function useLogout() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => client.logout(),
    // On settle, not just success: if the call fails the local cache must
    // still be dropped rather than left showing another account's data.
    onSettled: () => resetSessionCache(queryClient),
  });
}

export function useHealth() {
  const client = useClient();
  return useQuery({
    queryKey: keys.health,
    queryFn: () => client.health(),
    // The backend may still be starting when the window opens.
    retry: 6,
    retryDelay: (attempt) => Math.min(1500, 250 * 2 ** attempt),
    staleTime: 30_000,
  });
}

export function useProviders() {
  const client = useClient();
  return useQuery<ProvidersResponse>({
    queryKey: keys.providers,
    queryFn: () => client.providers(),
    staleTime: 60_000,
  });
}

export function useSettings() {
  const client = useClient();
  return useQuery<UserSettings>({
    queryKey: keys.settings,
    queryFn: () => client.settings(),
    staleTime: 30_000,
  });
}

export function useUpdateSettings() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (patch: Partial<UserSettings>) => client.updateSettings(patch),
    onSuccess: (settings) => {
      queryClient.setQueryData(keys.settings, settings);
      // Provider availability depends on the cloud-processing consent flag.
      void queryClient.invalidateQueries({ queryKey: keys.providers });
    },
  });
}

export function useDashboard() {
  const client = useClient();
  return useQuery<Dashboard>({ queryKey: keys.dashboard, queryFn: () => client.dashboard() });
}

export function useCourses() {
  const client = useClient();
  return useQuery<Course[]>({ queryKey: keys.courses, queryFn: () => client.courses() });
}

export function useCourse(id: string | undefined) {
  const client = useClient();
  return useQuery<Course>({
    queryKey: keys.course(id ?? ''),
    queryFn: () => client.course(id as string),
    enabled: Boolean(id),
  });
}

export function useCreateCourse() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: CourseInput) => client.createCourse(input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.courses });
      void queryClient.invalidateQueries({ queryKey: keys.dashboard });
    },
  });
}

export function useUpdateCourse() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      patch,
    }: {
      id: string;
      patch: Partial<CourseInput> & { archived?: boolean };
    }) => client.updateCourse(id, patch),
    onSuccess: (course) => {
      queryClient.setQueryData(keys.course(course.id), course);
      void queryClient.invalidateQueries({ queryKey: keys.courses });
    },
  });
}

export function useDeleteCourse() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => client.deleteCourse(id),
    onSuccess: () => {
      void queryClient.invalidateQueries();
    },
  });
}

export function useDocuments(courseId?: string) {
  const client = useClient();
  return useQuery<DocumentSummary[]>({
    queryKey: keys.documents(courseId),
    queryFn: () => client.documents(courseId),
  });
}

export function useDocument(id: string | undefined) {
  const client = useClient();
  return useQuery<DocumentSummary>({
    queryKey: keys.document(id ?? ''),
    queryFn: () => client.document(id as string),
    enabled: Boolean(id),
  });
}

export function useUploadDocument() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<
    UploadResult,
    Error,
    {
      courseId: string;
      file: File;
      title?: string;
      kind?: string;
      allowCloud?: boolean;
      signal?: AbortSignal;
      folderId?: string;
    }
  >({
    mutationFn: ({ courseId, file, title, kind, allowCloud, signal, folderId }) =>
      client.uploadDocument(courseId, file, { title, kind, allowCloud, signal, folderId }),
    onSuccess: (_result, variables) => {
      void queryClient.invalidateQueries({ queryKey: keys.documents(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.documents(undefined) });
      // A brief appears in the assignments list and a lecture in the concept
      // map; both read from their own queries. Found by the end-to-end test.
      void queryClient.invalidateQueries({ queryKey: keys.assignments(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.conceptMap(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.courseTopics(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.courses });
      void queryClient.invalidateQueries({ queryKey: keys.dashboard });
    },
  });
}

export function useUploadArchive() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<
    ArchiveUploadResult,
    Error,
    {
      courseId: string;
      file: File;
      kind?: string;
      allowCloud?: boolean;
      signal?: AbortSignal;
      folderId?: string;
    }
  >({
    mutationFn: ({ courseId, file, kind, allowCloud, signal, folderId }) =>
      client.uploadArchive(courseId, file, { kind, allowCloud, signal, folderId }),
    onSuccess: (_result, variables) => {
      void queryClient.invalidateQueries({ queryKey: keys.documents(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.documents(undefined) });
      void queryClient.invalidateQueries({ queryKey: keys.assignments(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.conceptMap(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.courseTopics(variables.courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.courses });
      void queryClient.invalidateQueries({ queryKey: keys.dashboard });
    },
  });
}

export function useDeleteDocument() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => client.deleteDocument(id),
    onSuccess: () => {
      void queryClient.invalidateQueries();
    },
  });
}

export function usePages(documentId: string | undefined) {
  const client = useClient();
  return useQuery<PageSummary[]>({
    queryKey: keys.pages(documentId ?? ''),
    queryFn: () => client.pages(documentId as string),
    enabled: Boolean(documentId),
    staleTime: 5 * 60_000,
  });
}

export function usePage(documentId: string | undefined, pageNumber: number | undefined) {
  const client = useClient();
  return useQuery<PageDetail>({
    queryKey: keys.page(documentId ?? '', pageNumber ?? 0),
    queryFn: () => client.page(documentId as string, pageNumber as number),
    enabled: Boolean(documentId && pageNumber),
    staleTime: 5 * 60_000,
  });
}

export function useDocumentTopics(documentId: string | undefined) {
  const client = useClient();
  return useQuery<Topic[]>({
    queryKey: keys.documentTopics(documentId ?? ''),
    queryFn: () => client.documentTopics(documentId as string),
    enabled: Boolean(documentId),
    staleTime: 5 * 60_000,
  });
}

export function useConceptMap(courseId: string | undefined) {
  const client = useClient();
  return useQuery<ConceptMap>({
    queryKey: keys.conceptMap(courseId ?? ''),
    queryFn: () => client.conceptMap(courseId as string),
    enabled: Boolean(courseId),
  });
}

export function useCourseTopics(courseId: string | undefined) {
  const client = useClient();
  return useQuery<Topic[]>({
    queryKey: keys.courseTopics(courseId ?? ''),
    queryFn: () => client.courseTopics(courseId as string),
    enabled: Boolean(courseId),
  });
}

export function useSessions(limit = 20) {
  const client = useClient();
  return useQuery<LearningSession[]>({
    queryKey: keys.sessions,
    queryFn: () => client.sessions(limit),
  });
}

export function useResumeSession(documentId: string | undefined) {
  const client = useClient();
  return useQuery<LearningSession>({
    queryKey: ['sessions', 'resume', documentId ?? ''],
    queryFn: () => client.resumeSession(documentId as string),
    enabled: Boolean(documentId),
    // Resuming is a write; never serve it from a stale cache.
    gcTime: 0,
    staleTime: 0,
  });
}

export function useMessages(sessionId: string | undefined) {
  const client = useClient();
  return useQuery<Message[]>({
    queryKey: keys.messages(sessionId ?? ''),
    queryFn: () => client.messages(sessionId as string),
    enabled: Boolean(sessionId),
  });
}

export function useUpdateSession() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      patch,
    }: {
      id: string;
      patch: Parameters<typeof client.updateSession>[1];
    }) => client.updateSession(id, patch),
    onSuccess: (session) => {
      queryClient.setQueryData(keys.session(session.id), session);
      void queryClient.invalidateQueries({ queryKey: keys.sessions });
    },
  });
}

export function useAsk() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<AnswerResponse, Error, AskRequest>({
    mutationFn: (request) => client.ask(request),
    onSuccess: (answer) => {
      void queryClient.invalidateQueries({ queryKey: keys.messages(answer.session_id) });
      void queryClient.invalidateQueries({ queryKey: keys.sessions });
    },
  });
}

/** Fetch a GitHub issue to attach to a question. Nothing is cached: issues change. */
export function useImportGitHubIssue() {
  const client = useClient();
  return useMutation<GitHubIssue, Error, string>({
    mutationFn: (reference) => client.importGitHubIssue(reference),
  });
}

export function useAssessments(courseId?: string, kind?: string) {
  const client = useClient();
  return useQuery<Assessment[]>({
    queryKey: keys.assessments(courseId, kind),
    queryFn: () => client.assessments({ course_id: courseId, kind }),
  });
}

export function useAssessment(id: string | undefined) {
  const client = useClient();
  return useQuery<Assessment>({
    queryKey: keys.assessment(id ?? ''),
    queryFn: () => client.assessment(id as string),
    enabled: Boolean(id),
  });
}

export function useGenerateAssessment() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<Assessment, Error, QuizGenerateRequest>({
    mutationFn: (request) => client.generateAssessment(request),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['assessments'] });
    },
  });
}

export function useSubmitAssessment() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      responses,
      allowCloud,
    }: {
      id: string;
      responses: ResponseInput[];
      allowCloud?: boolean;
    }) => client.submitAssessment(id, responses, allowCloud ?? false),
    onSuccess: () => {
      for (const key of PROGRESS_KEYS) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    },
  });
}

export function useFlashcards(courseId?: string, dueOnly?: boolean) {
  const client = useClient();
  return useQuery<Flashcard[]>({
    queryKey: keys.flashcards(courseId, dueOnly),
    queryFn: () => client.flashcards({ course_id: courseId, due_only: dueOnly }),
  });
}

export function useGenerateFlashcards() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: Parameters<typeof client.generateFlashcards>[0]) =>
      client.generateFlashcards(request),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['flashcards'] });
      void queryClient.invalidateQueries({ queryKey: keys.dashboard });
    },
  });
}

export function useReviewFlashcard() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, rating }: { id: string; rating: number }) =>
      client.reviewFlashcard(id, rating),
    onSuccess: () => {
      for (const key of PROGRESS_KEYS) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    },
  });
}

export function useNotes(courseId?: string) {
  const client = useClient();
  return useQuery<Note[]>({
    queryKey: keys.notes(courseId),
    queryFn: () => client.notes(courseId),
  });
}

export function useGenerateNote() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<
    Note,
    Error,
    {
      course_id: string;
      document_id?: string | null;
      mode: NoteMode;
      topic_slug?: string | null;
      allow_cloud?: boolean;
    }
  >({
    mutationFn: (request) => client.generateNote(request),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['notes'] });
    },
  });
}

export function useUpdateNote() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      patch,
    }: {
      id: string;
      patch: { title?: string; body_markdown?: string };
    }) => client.updateNote(id, patch),
    onSuccess: (note) => {
      queryClient.setQueryData(keys.note(note.id), note);
      void queryClient.invalidateQueries({ queryKey: ['notes'] });
    },
  });
}

export function useDeleteNote() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => client.deleteNote(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['notes'] });
    },
  });
}

export function useMastery(courseId?: string) {
  const client = useClient();
  return useQuery<MasteryEstimate[]>({
    queryKey: keys.mastery(courseId),
    queryFn: () => client.mastery(courseId),
  });
}

export function useRecommendations(courseId?: string) {
  const client = useClient();
  return useQuery<Recommendation[]>({
    queryKey: keys.recommendations(courseId),
    queryFn: () => client.recommendations(courseId),
  });
}

export function useDeleteAllData() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => client.deleteAllData(),
    onSuccess: () => {
      queryClient.clear();
    },
  });
}

/** Turn any thrown value into a sentence worth showing a student. */
// --- the Claude chat -----------------------------------------------------------

export function useAssistantStatus() {
  const client = useClient();
  return useQuery<AssistantStatus>({
    queryKey: keys.assistant,
    queryFn: () => client.assistantStatus(),
  });
}

/** Save or remove this account's Claude API key; the status comes back either way. */
export function useAssistantKey() {
  const client = useClient();
  const queryClient = useQueryClient();
  const onSuccess = (status: AssistantStatus) => queryClient.setQueryData(keys.assistant, status);
  const save = useMutation<AssistantStatus, Error, string>({
    mutationFn: (key) => client.saveAssistantKey(key),
    onSuccess,
  });
  const remove = useMutation<AssistantStatus, Error, void>({
    mutationFn: () => client.deleteAssistantKey(),
    onSuccess,
  });
  return { save, remove };
}

export function useAssistantThreads() {
  const client = useClient();
  return useQuery<AssistantThreadSummary[]>({
    queryKey: keys.assistantThreads,
    queryFn: () => client.assistantThreads(),
  });
}

export function useAssistantThread(threadId: string | null) {
  const client = useClient();
  return useQuery<AssistantThread>({
    queryKey: keys.assistantThread(threadId ?? ''),
    queryFn: () => client.assistantThread(threadId as string),
    enabled: Boolean(threadId),
  });
}

export function useAssistantProjects() {
  const client = useClient();
  return useQuery<AssistantProject[]>({
    queryKey: keys.assistantProjects,
    queryFn: () => client.assistantProjects(),
  });
}

export function useAssistantProject(projectId: string | null) {
  const client = useClient();
  return useQuery<AssistantProjectDetail>({
    queryKey: keys.assistantProject(projectId ?? ''),
    queryFn: () => client.assistantProject(projectId as string),
    enabled: Boolean(projectId),
  });
}

/** Everything that changes a chat or a project, with the lists kept in step. */
export function useAssistantActions() {
  const client = useClient();
  const queryClient = useQueryClient();
  const refreshLists = () => {
    void queryClient.invalidateQueries({ queryKey: keys.assistantThreads });
    void queryClient.invalidateQueries({ queryKey: keys.assistantProjects });
  };
  const keepProject = (project: AssistantProjectDetail) => {
    queryClient.setQueryData(keys.assistantProject(project.id), project);
    refreshLists();
  };

  const createProject = useMutation<
    AssistantProjectDetail,
    Error,
    { name: string; description?: string; instructions?: string }
  >({
    mutationFn: (body) => client.createAssistantProject(body),
    onSuccess: keepProject,
  });
  const updateProject = useMutation<
    AssistantProjectDetail,
    Error,
    { id: string; name?: string; description?: string; instructions?: string }
  >({
    mutationFn: ({ id, ...body }) => client.updateAssistantProject(id, body),
    onSuccess: keepProject,
  });
  const deleteProject = useMutation<void, Error, string>({
    mutationFn: (id) => client.deleteAssistantProject(id),
    onSuccess: (_nothing, id) => {
      queryClient.removeQueries({ queryKey: keys.assistantProject(id) });
      refreshLists();
    },
  });
  const addProjectFile = useMutation<AssistantFile, Error, { projectId: string; file: File }>({
    mutationFn: ({ projectId, file }) => client.addAssistantProjectFile(projectId, file),
    onSuccess: (_file, { projectId }) => {
      void queryClient.invalidateQueries({ queryKey: keys.assistantProject(projectId) });
      refreshLists();
    },
  });
  const removeProjectFile = useMutation<void, Error, { projectId: string; fileId: string }>({
    mutationFn: ({ fileId }) => client.deleteAssistantAttachment(fileId),
    onSuccess: (_nothing, { projectId }) => {
      void queryClient.invalidateQueries({ queryKey: keys.assistantProject(projectId) });
      refreshLists();
    },
  });
  const updateThread = useMutation<
    AssistantThread,
    Error,
    { id: string; title?: string; project_id?: string }
  >({
    mutationFn: ({ id, ...body }) => client.updateAssistantThread(id, body),
    onSuccess: (thread) => {
      queryClient.setQueryData(keys.assistantThread(thread.id), thread);
      void queryClient.invalidateQueries({ queryKey: ['assistant', 'projects'] });
      refreshLists();
    },
  });
  const deleteThread = useMutation<void, Error, string>({
    mutationFn: (id) => client.deleteAssistantThread(id),
    onSuccess: (_nothing, id) => {
      queryClient.removeQueries({ queryKey: keys.assistantThread(id) });
      void queryClient.invalidateQueries({ queryKey: ['assistant', 'projects'] });
      refreshLists();
    },
  });

  return {
    createProject,
    updateProject,
    deleteProject,
    addProjectFile,
    removeProjectFile,
    updateThread,
    deleteThread,
  };
}

export function useAssistantExtensions() {
  const client = useClient();
  return useQuery<AssistantExtensions>({
    queryKey: keys.assistantExtensions,
    queryFn: () => client.assistantExtensions(),
  });
}

/** Adding, changing and removing connectors and plugins; each answers with the whole list. */
export function useAssistantExtensionActions() {
  const client = useClient();
  const queryClient = useQueryClient();
  const onSuccess = (extensions: AssistantExtensions) =>
    queryClient.setQueryData(keys.assistantExtensions, extensions);

  const addConnector = useMutation<
    AssistantExtensions,
    Error,
    { label: string; url: string; token?: string }
  >({ mutationFn: (body) => client.addAssistantConnector(body), onSuccess });
  const updateConnector = useMutation<
    AssistantExtensions,
    Error,
    { id: string; label?: string; url?: string; token?: string; enabled?: boolean }
  >({ mutationFn: ({ id, ...body }) => client.updateAssistantConnector(id, body), onSuccess });
  const deleteConnector = useMutation<AssistantExtensions, Error, string>({
    mutationFn: (id) => client.deleteAssistantConnector(id),
    onSuccess,
  });
  const testConnector = useMutation<AssistantConnectorTest, Error, string>({
    mutationFn: (id) => client.testAssistantConnector(id),
  });
  const signIn = useMutation<{ authorization_url: string }, Error, string>({
    mutationFn: (id) => client.connectAssistantConnector(id),
  });
  const signOut = useMutation<AssistantExtensions, Error, string>({
    mutationFn: (id) => client.disconnectAssistantConnector(id),
    onSuccess,
  });
  const addPlugin = useMutation<AssistantExtensions, Error, File>({
    mutationFn: (file) => client.addAssistantPlugin(file),
    onSuccess,
  });
  const updatePlugin = useMutation<AssistantExtensions, Error, { id: string; enabled: boolean }>({
    mutationFn: ({ id, enabled }) => client.updateAssistantPlugin(id, enabled),
    onSuccess,
  });
  const deletePlugin = useMutation<AssistantExtensions, Error, string>({
    mutationFn: (id) => client.deleteAssistantPlugin(id),
    onSuccess,
  });

  return {
    addConnector,
    updateConnector,
    deleteConnector,
    testConnector,
    signIn,
    signOut,
    addPlugin,
    updatePlugin,
    deletePlugin,
  };
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.isUnauthorised) {
      // Deliberately neutral: this is reached both when a hosted session has
      // ended and when the desktop shell's token is stale, and the previous
      // wording ("Restart StudyPilot") was wrong on the web.
      return 'You are not signed in, or your session has ended.';
    }
    return error.message;
  }
  if (error instanceof Error) return error.message;
  return 'Something went wrong.';
}

export type { UseQueryOptions };

// --- assignment guides ------------------------------------------------------
export function useAssignments(courseId: string | undefined) {
  const client = useClient();
  return useQuery<Assignment[]>({
    queryKey: keys.assignments(courseId ?? ''),
    queryFn: () => client.assignments(courseId ?? ''),
    enabled: Boolean(courseId),
  });
}

export function useAssignmentPlan(documentId: string | undefined) {
  const client = useClient();
  return useQuery<AssignmentPlan>({
    queryKey: keys.assignmentPlan(documentId ?? ''),
    queryFn: () => client.assignmentPlan(documentId ?? ''),
    enabled: Boolean(documentId),
    // A 404 means "not drafted yet", which the screen handles; retrying it
    // would just delay that answer.
    retry: false,
  });
}

export function useDraftAssignmentPlan(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      documentId,
      allowCloud,
      provider,
    }: {
      documentId: string;
      allowCloud: boolean;
      provider?: string | null;
    }) => client.draftAssignmentPlan(documentId, { allowCloud, provider }),
    onSuccess: (plan) => {
      queryClient.setQueryData(keys.assignmentPlan(plan.document_id), plan);
      void queryClient.invalidateQueries({ queryKey: keys.assignments(courseId) });
    },
  });
}

export function useAttemptReviews(planId: string | undefined) {
  const client = useClient();
  return useQuery<AttemptReview[]>({
    queryKey: keys.attemptReviews(planId ?? ''),
    queryFn: () => client.attemptReviews(planId as string),
    enabled: Boolean(planId),
  });
}

export function useCheckAttempt(planId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      stepIndex,
      text,
      allowCloud,
      provider,
    }: {
      stepIndex: number;
      text: string;
      allowCloud: boolean;
      provider?: string | null;
    }) => client.checkAttempt(planId, stepIndex, { text, allowCloud, provider }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.attemptReviews(planId) });
    },
  });
}

export function useSetStepApproval(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      planId,
      stepIndex,
      approval,
    }: {
      planId: string;
      stepIndex: number;
      approval: 'approved' | 'declined';
    }) => client.setStepApproval(planId, stepIndex, approval),
    onSuccess: (plan) => {
      queryClient.setQueryData(keys.assignmentPlan(plan.document_id), plan);
      void queryClient.invalidateQueries({ queryKey: keys.assignments(courseId) });
    },
  });
}

// --- provider keys (desktop) --------------------------------------------------
export function useProviderKeys() {
  const client = useClient();
  return useQuery<ProviderKeys>({
    queryKey: keys.providerKeys,
    queryFn: () => client.providerKeys(),
  });
}

export function useSetProviderKey() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ provider, key }: { provider: string; key: string }) =>
      client.setProviderKey(provider, key),
    onSuccess: (result) => {
      queryClient.setQueryData(keys.providerKeys, result);
      // The provider's availability changed, so the catalogue must be re-read.
      void queryClient.invalidateQueries({ queryKey: keys.providers });
    },
  });
}

export function useDeleteProviderKey() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (provider: string) => client.deleteProviderKey(provider),
    onSuccess: (result) => {
      queryClient.setQueryData(keys.providerKeys, result);
      void queryClient.invalidateQueries({ queryKey: keys.providers });
    },
  });
}

// --- Google Drive --------------------------------------------------------------
export function useGoogleDrive(options: { refetchInterval?: number | false } = {}) {
  const client = useClient();
  return useQuery<GoogleDriveStatus>({
    queryKey: keys.googleDrive,
    queryFn: () => client.googleDrive(),
    refetchInterval: options.refetchInterval ?? false,
  });
}

export function useConnectGoogleDrive() {
  const client = useClient();
  return useMutation({
    mutationFn: (openBrowser: boolean) => client.connectGoogleDrive(openBrowser),
  });
}

export function useDisconnectGoogleDrive() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => client.disconnectGoogleDrive(),
    onSuccess: (status) => {
      queryClient.setQueryData(keys.googleDrive, status);
      void queryClient.invalidateQueries({ queryKey: ['googleDrive', 'files'] });
    },
  });
}

export function useDriveFiles(folder: string, enabled: boolean) {
  const client = useClient();
  return useQuery<DriveListing>({
    queryKey: keys.driveFiles(folder),
    queryFn: ({ signal }) => client.driveFiles(folder, signal),
    enabled,
    staleTime: 30_000,
    retry: false,
  });
}

/** After an import or sync: everything a new document touches, plus the links. */
function afterDriveImport(queryClient: QueryClient, result: DriveImportResult) {
  void queryClient.invalidateQueries({ queryKey: keys.googleDrive });
  void queryClient.invalidateQueries({ queryKey: keys.documents(result.course_id) });
  void queryClient.invalidateQueries({ queryKey: keys.documents(undefined) });
  void queryClient.invalidateQueries({ queryKey: keys.assignments(result.course_id) });
  void queryClient.invalidateQueries({ queryKey: keys.conceptMap(result.course_id) });
  void queryClient.invalidateQueries({ queryKey: keys.courseTopics(result.course_id) });
  void queryClient.invalidateQueries({ queryKey: keys.courses });
  void queryClient.invalidateQueries({ queryKey: keys.dashboard });
}

export function useImportFromDrive() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<DriveImportResult, Error, DriveImportRequest>({
    mutationFn: (body) => client.importFromDrive(body),
    onSuccess: (result) => afterDriveImport(queryClient, result),
  });
}

export function useSyncDriveLink() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<DriveImportResult, Error, string>({
    mutationFn: (linkId) => client.syncDriveLink(linkId),
    onSuccess: (result) => afterDriveImport(queryClient, result),
  });
}

export function useUnlinkDriveFolder() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (linkId: string) => client.unlinkDriveFolder(linkId),
    onSuccess: (status) => queryClient.setQueryData(keys.googleDrive, status),
  });
}

// --- folders on this Mac ------------------------------------------------------------
/** Everything a finished scan changes: documents, topics, maps, the counts. */
function afterFolderScan(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: ['documents'] });
  void queryClient.invalidateQueries({ queryKey: ['assignments'] });
  void queryClient.invalidateQueries({ queryKey: ['courses'] });
  void queryClient.invalidateQueries({ queryKey: keys.dashboard });
}

export function useLocalFolders() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useQuery<LocalFolders>({
    queryKey: keys.localFolders,
    queryFn: async () => {
      const result = await client.localFolders();
      const previous = queryClient.getQueryData<LocalFolders>(keys.localFolders);
      const running = result.links.some(
        (link) => link.scan && ['queued', 'running'].includes(link.scan.state),
      );
      // A scan that just finished changed the library; re-read it once.
      const finishedNow = result.links.some((link) => {
        const was = previous?.links.find((p) => p.id === link.id)?.scan?.state;
        return link.scan?.state === 'done' && was !== undefined && was !== 'done';
      });
      // While it runs, rows go from queued to indexed one by one: keep the list live.
      if (finishedNow) afterFolderScan(queryClient);
      else if (running) void queryClient.invalidateQueries({ queryKey: ['documents'] });
      return result;
    },
    // Poll while any scan is running; otherwise sit still.
    refetchInterval: (query) =>
      query.state.data?.links.some((l) => l.scan && ['queued', 'running'].includes(l.scan.state))
        ? 1500
        : false,
  });
}

export function useLinkLocalFolder() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<LocalFolderLink, Error, LocalFolderLinkInput>({
    mutationFn: (body) => client.linkLocalFolder(body),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: keys.localFolders }),
  });
}

export function useCancelLocalFolderScan() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<LocalFolderLink, Error, string>({
    mutationFn: (linkId) => client.cancelLocalFolderScan(linkId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: keys.localFolders }),
  });
}

export function useRescanLocalFolder() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<LocalFolderLink, Error, string>({
    mutationFn: (linkId) => client.rescanLocalFolder(linkId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: keys.localFolders }),
  });
}

export function useUnlinkLocalFolder() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<LocalFolders, Error, string>({
    mutationFn: (linkId) => client.unlinkLocalFolder(linkId),
    onSuccess: (result) => {
      queryClient.setQueryData(keys.localFolders, result);
      afterFolderScan(queryClient);
    },
  });
}

export function useSaveNote() {
  const client = useClient();
  return useMutation<NoteSaved, Error, { noteId: string } & NoteSaveRequest>({
    mutationFn: ({ noteId, ...body }) => client.saveNote(noteId, body),
  });
}

// --- slide guides -----------------------------------------------------------

/**
 * The teaching slides kept for a page. Reading never calls a model.
 *
 * Never stale: a guide only changes when this session writes one, and the
 * mutation below puts the result here itself. A refetch on window focus would
 * otherwise replace an unsaved outline with "nothing written" and ask again.
 */
export function useSlideGuide(documentId: string | undefined, page: number) {
  const client = useClient();
  return useQuery<SlideGuideStatus>({
    queryKey: keys.slideGuide(documentId ?? '', page),
    queryFn: () => client.slideGuide(documentId as string, page),
    enabled: Boolean(documentId) && page > 0,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/**
 * Write (or rewrite) the teaching slides for one page.
 *
 * Keyed by the page, so a slide that is still being written when the reader
 * moves on finishes in the background and lands in the cache, and
 * `useIsMutating` with the same key says whether *this* slide is the one
 * being written.
 */
export const slideGuideMutationKey = (documentId: string, page: number) =>
  ['slide-guide', documentId, page] as const;

export function useWriteSlideGuide(documentId: string | undefined, page: number) {
  const client = useClient();
  const queryClient = useQueryClient();
  const id = documentId ?? '';
  return useMutation<SlideGuide, Error, SlideGuideRequest>({
    mutationKey: slideGuideMutationKey(id, page),
    mutationFn: (request) => client.writeSlideGuide(id, page, request),
    onSuccess: (guide) => {
      queryClient.setQueryData<SlideGuideStatus>(keys.slideGuide(id, page), { guide });
      if (guide.saved) {
        void queryClient.invalidateQueries({ queryKey: keys.guidedPages(id) });
      }
    },
  });
}

/** True while a lecture's explain-all job is queued or running. */
export const guideJobActive = (pages: GuidedPages | undefined) =>
  pages?.job != null && (pages.job.state === 'queued' || pages.job.state === 'running');

/**
 * Which pages of a document already have teaching slides, and how far an
 * explain-all job has got. Polls while a job runs, then stops.
 */
export function useGuidedPages(documentId: string | undefined, enabled = true) {
  const client = useClient();
  return useQuery<GuidedPages>({
    queryKey: keys.guidedPages(documentId ?? ''),
    queryFn: () => client.guidedPages(documentId as string),
    enabled: Boolean(documentId) && enabled,
    refetchInterval: (query) => (guideJobActive(query.state.data) ? 2000 : false),
  });
}

/** Start explaining every slide of a lecture; the job reports through `useGuidedPages`. */
export function useExplainAll(documentId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<GuidedPages, Error, ExplainAllRequest>({
    mutationFn: (request) => client.explainAll(documentId, request),
    onSuccess: (pages) => queryClient.setQueryData(keys.guidedPages(documentId), pages),
  });
}

export function useStopExplaining(documentId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<GuidedPages, Error, void>({
    mutationFn: () => client.stopExplaining(documentId),
    onSuccess: (pages) => queryClient.setQueryData(keys.guidedPages(documentId), pages),
  });
}

// --- class transcripts ------------------------------------------------------
export function useTranscript(documentId: string | undefined, enabled = true) {
  const client = useClient();
  return useQuery<TranscriptStatus>({
    queryKey: keys.transcript(documentId ?? ''),
    queryFn: () => client.transcript(documentId as string),
    enabled: Boolean(documentId) && enabled,
  });
}

export function useUploadTranscript(documentId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<TranscriptStatus, Error, File>({
    mutationFn: (file) => client.uploadTranscript(documentId, file),
    onSuccess: (status) => {
      queryClient.setQueryData(keys.transcript(documentId), status);
      void queryClient.invalidateQueries({ queryKey: keys.guidedPages(documentId) });
    },
  });
}

export function useDeleteTranscript(documentId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<TranscriptStatus, Error, void>({
    mutationFn: () => client.deleteTranscript(documentId),
    onSuccess: (status) => {
      queryClient.setQueryData(keys.transcript(documentId), status);
      void queryClient.invalidateQueries({ queryKey: keys.guidedPages(documentId) });
    },
  });
}

// --- the student's own note on a slide --------------------------------------
export function useSlideNote(documentId: string | undefined, page: number) {
  const client = useClient();
  return useQuery<SlideNote>({
    queryKey: keys.slideNote(documentId ?? '', page),
    queryFn: () => client.slideNote(documentId as string, page),
    enabled: Boolean(documentId) && page > 0,
    // Only this screen writes it, and it puts the saved note here itself.
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** Every slide note in a course or lecture, for the notes screen. */
export function useSlideNotes(courseId: string | undefined, documentId: string | undefined) {
  const client = useClient();
  return useQuery<SlideNoteListItem[]>({
    queryKey: ['slide-notes', courseId ?? '', documentId ?? ''],
    queryFn: () => client.slideNotes({ course_id: courseId, document_id: documentId }),
    enabled: Boolean(courseId),
  });
}

export function useSaveSlideNote(documentId: string | undefined) {
  const client = useClient();
  const queryClient = useQueryClient();
  const id = documentId ?? '';
  return useMutation<SlideNote, Error, { page: number; text: string }>({
    mutationFn: ({ page, text }) => client.saveSlideNote(id, page, text),
    onSuccess: (note) => {
      queryClient.setQueryData(keys.slideNote(id, note.page_number), note);
      void queryClient.invalidateQueries({ queryKey: ['slide-notes'] });
    },
  });
}

// --- past papers ------------------------------------------------------------
export function useExamProfile(courseId: string | undefined) {
  const client = useClient();
  return useQuery<ExamProfile>({
    queryKey: keys.examProfile(courseId ?? ''),
    queryFn: () => client.examProfile(courseId as string),
    enabled: Boolean(courseId),
  });
}

export function useAnalysePastPapers(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<ExamProfile, Error, { allowCloud: boolean }>({
    mutationFn: ({ allowCloud }) => client.analysePastPapers(courseId, allowCloud),
    onSuccess: (profile) => queryClient.setQueryData(keys.examProfile(courseId), profile),
  });
}

export function useForgetExamProfile(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<ExamProfile, Error, void>({
    mutationFn: () => client.forgetExamProfile(courseId),
    onSuccess: (profile) => queryClient.setQueryData(keys.examProfile(courseId), profile),
  });
}

export function useSetDocumentKind() {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<DocumentSummary, Error, { id: string; kind: string }>({
    mutationFn: ({ id, kind }) => client.setDocumentKind(id, kind),
    onSuccess: (document) => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] });
      void queryClient.invalidateQueries({ queryKey: keys.examProfile(document.course_id) });
      void queryClient.invalidateQueries({ queryKey: keys.assignments(document.course_id) });
    },
  });
}

// --- folders ----------------------------------------------------------------
export function useFolders(courseId: string | undefined) {
  const client = useClient();
  return useQuery<CourseFolder[]>({
    queryKey: keys.folders(courseId ?? ''),
    queryFn: () => client.folders(courseId as string),
    enabled: Boolean(courseId),
  });
}

/** Create, rename and delete folders; each answers with the course's folders as they now are. */
const workspacesKey = (courseId: string) => ['workspaces', courseId] as const;

/** The folders on this Mac linked to a course to be worked in. */
export function useWorkspaces(courseId: string | undefined) {
  const client = useClient();
  return useQuery<Workspaces>({
    queryKey: workspacesKey(courseId ?? ''),
    queryFn: () => client.workspaces(courseId),
    enabled: Boolean(courseId),
  });
}

export function useWorkspaceActions(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  const refresh = () => void queryClient.invalidateQueries({ queryKey: workspacesKey(courseId) });
  const link = useMutation<Workspace, Error, { path: string; folderId?: string }>({
    mutationFn: ({ path, folderId }) =>
      client.linkWorkspace({ course_id: courseId, path, folder_id: folderId }),
    onSuccess: refresh,
  });
  const unlink = useMutation<Workspaces, Error, string>({
    mutationFn: (id) => client.unlinkWorkspace(id),
    onSuccess: (result) => queryClient.setQueryData(workspacesKey(courseId), result),
  });
  return { link, unlink, refresh };
}

const teamKey = (workspaceId: string) => ['team', workspaceId] as const;

/** Several models working in a linked folder. Polls while they work, not while they wait. */
export function useTeam(workspaceId: string, allowCloud: boolean) {
  const client = useClient();
  return useQuery<TeamState>({
    queryKey: [...teamKey(workspaceId), allowCloud],
    queryFn: () => client.teamState(workspaceId, allowCloud),
    refetchInterval: (query) => {
      const status = query.state.data?.run?.status;
      return status === 'queued' || status === 'running' ? 2500 : false;
    },
  });
}

export function useTeamActions(workspaceId: string, allowCloud: boolean) {
  const client = useClient();
  const queryClient = useQueryClient();
  const onSuccess = (state: TeamState) =>
    queryClient.setQueryData([...teamKey(workspaceId), allowCloud], state);
  const start = useMutation<TeamState, Error, TeamStartRequest>({
    mutationFn: (body) => client.startTeam(workspaceId, body),
    onSuccess,
  });
  const answer = useMutation<TeamState, Error, Record<string, string>>({
    mutationFn: (answers) => client.answerTeam(workspaceId, answers),
    onSuccess,
  });
  const decide = useMutation<TeamState, Error, TeamRunDecision>({
    mutationFn: (body) => client.decideTeamRun(workspaceId, body),
    onSuccess,
  });
  const stop = useMutation<TeamState, Error, void>({
    mutationFn: () => client.stopTeam(workspaceId),
    onSuccess,
  });
  return { start, answer, decide, stop };
}

const WRITING_SAMPLES_KEY = ['writing-samples'] as const;

/** What the student has given as examples of how they write. */
export function useWritingSamples() {
  const client = useClient();
  return useQuery<WritingSamples>({
    queryKey: WRITING_SAMPLES_KEY,
    queryFn: () => client.writingSamples(),
  });
}

/** Adding and removing writing samples; each answers with the whole list. */
export function useWritingSampleActions() {
  const client = useClient();
  const queryClient = useQueryClient();
  const settle = (samples: WritingSamples) =>
    queryClient.setQueryData(WRITING_SAMPLES_KEY, samples);
  const add = useMutation<WritingSamples, Error, File>({
    mutationFn: (file) => client.addWritingSample(file),
    onSuccess: settle,
  });
  const remove = useMutation<WritingSamples, Error, string>({
    mutationFn: (id) => client.removeWritingSample(id),
    onSuccess: settle,
  });
  return { add, remove };
}

export function useFolderActions(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  const settle = (folders: CourseFolder[]) => {
    queryClient.setQueryData(keys.folders(courseId), folders);
    void queryClient.invalidateQueries({ queryKey: ['documents'] });
    void queryClient.invalidateQueries({ queryKey: keys.assignments(courseId) });
    // Deleting an assignment's folder deletes its files: every count changes.
    void queryClient.invalidateQueries({ queryKey: keys.courses });
    void queryClient.invalidateQueries({ queryKey: keys.dashboard });
    void queryClient.invalidateQueries({ queryKey: keys.health });
    void queryClient.invalidateQueries({ queryKey: keys.localFolders });
  };
  const create = useMutation<
    CourseFolder[],
    Error,
    { name: string; section: CourseFolder['section'] }
  >({
    mutationFn: ({ name, section }) => client.createFolder(courseId, name, section),
    onSuccess: settle,
  });
  const rename = useMutation<CourseFolder[], Error, { id: string; name: string }>({
    mutationFn: ({ id, name }) => client.renameFolder(id, name),
    onSuccess: settle,
  });
  const remove = useMutation<CourseFolder[], Error, string>({
    mutationFn: (id) => client.deleteFolder(id),
    onSuccess: settle,
  });
  /** An assignment's folder: its files go with it, and its briefs unless kept. */
  const removeWithFiles = useMutation<CourseFolder[], Error, { id: string; keepBriefs: boolean }>({
    mutationFn: ({ id, keepBriefs }) => client.deleteFolder(id, { keepBriefs }),
    onSuccess: settle,
  });
  /** Files of an assignment whose folder is gone. */
  const clearUnfiled = useMutation<{ removed: number }, Error, void>({
    mutationFn: () => client.deleteUnfiledAssignmentFiles(courseId),
    onSuccess: () => void queryClient.invalidateQueries(),
  });
  return { create, rename, remove, removeWithFiles, clearUnfiled };
}

export function useSetDocumentFolder(courseId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<DocumentSummary, Error, { id: string; folderId: string }>({
    mutationFn: ({ id, folderId }) => client.setDocumentFolder(id, folderId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] });
      void queryClient.invalidateQueries({ queryKey: keys.folders(courseId) });
      void queryClient.invalidateQueries({ queryKey: keys.assignments(courseId) });
    },
  });
}

// --- models working an assignment out together ------------------------------
const councilBusy = (state: CouncilState | undefined) =>
  [state?.guide, state?.solution].some(
    (run) => run && (run.status === 'queued' || run.status === 'running'),
  );

/** The seats, the guide and the completed work. Polls while a discussion runs. */
export function useCouncil(documentId: string | undefined, allowCloud: boolean) {
  const client = useClient();
  return useQuery<CouncilState>({
    queryKey: [...keys.council(documentId ?? ''), allowCloud],
    queryFn: () => client.councilState(documentId as string, allowCloud),
    enabled: Boolean(documentId),
    refetchInterval: (query) => (councilBusy(query.state.data) ? 2500 : false),
  });
}

export function useStartCouncil(documentId: string, allowCloud: boolean) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<CouncilState, Error, { kind: 'guide' | 'solution' } & CouncilStartRequest>({
    mutationFn: ({ kind, ...body }) => client.startCouncil(documentId, kind, body),
    onSuccess: (state) =>
      queryClient.setQueryData([...keys.council(documentId), allowCloud], state),
  });
}

export function useStopCouncil(documentId: string) {
  const client = useClient();
  const queryClient = useQueryClient();
  return useMutation<CouncilState, Error, 'guide' | 'solution'>({
    mutationFn: (kind) => client.stopCouncil(documentId, kind),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: keys.council(documentId) }),
  });
}
