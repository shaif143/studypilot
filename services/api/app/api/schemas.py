"""Pydantic request and response models.

These are the API contract shared with the TypeScript client; field names match
the generated types in ``packages/api-client``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: Model ids are plain tokens: letters, digits, dots, dashes, colons, slashes.
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")

ORM = ConfigDict(from_attributes=True)


# --- health ---------------------------------------------------------------
class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    runtime: dict[str, Any]


# --- providers / settings -------------------------------------------------
class ModelChoiceOut(BaseModel):
    id: str
    label: str


class ProviderInfoOut(BaseModel):
    key: str
    label: str
    sends_data_off_device: bool
    available: bool
    generative: bool
    requires_api_key: bool
    detail: str
    model: str
    #: Which non-text briefs this provider can read. Decides whether an
    #: image or audio upload can be transcribed on this installation.
    accepts_images: bool = False
    accepts_audio: bool = False
    #: Models the user can pick; the first is the default. Empty when fixed.
    models: list[ModelChoiceOut] = Field(default_factory=list)


class ProvidersResponse(BaseModel):
    llm: list[ProviderInfoOut]
    embedding: list[ProviderInfoOut]
    active_llm: str
    #: The model the active provider will use for this user.
    active_model: str = ""
    active_embedding: str
    #: True when the active generation provider actually writes text.
    active_is_generative: bool


class SettingsOut(BaseModel):
    model_config = ORM

    theme: str
    preferred_llm_provider: str = ""
    #: Model id per provider key; a provider absent here uses its default.
    preferred_llm_models: dict[str, str] = Field(default_factory=dict)
    learning_style: str

    @field_validator("preferred_llm_models", mode="before")
    @classmethod
    def _none_is_empty(cls, value: object) -> object:
        return {} if value is None else value

    explanation_level: str
    assignment_policy: str
    quiz_checkpoint_slides: int
    allow_cloud_processing: bool
    allow_cloud_vision: bool
    allow_external_search: bool
    allow_telemetry: bool
    allow_attention_tracking: bool
    allow_federated_participation: bool
    retention_days: int | None


class SettingsUpdate(BaseModel):
    theme: Literal["system", "light", "dark"] | None = None
    #: "" clears the choice and returns to the installation default.
    preferred_llm_provider: Literal["", "extractive", "ollama", "anthropic", "gemini"] | None = None
    #: Replaces the whole map. An empty id removes that provider's choice.
    preferred_llm_models: dict[str, str] | None = None
    learning_style: str | None = None

    @field_validator("preferred_llm_models")
    @classmethod
    def _model_ids_are_plain(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        cleaned: dict[str, str] = {}
        for provider, raw in value.items():
            if provider not in {"ollama", "anthropic", "gemini"}:
                raise ValueError(f"No such provider: {provider}")
            model = raw.strip()
            if not model:
                continue
            if len(model) > 96 or not _MODEL_ID.match(model):
                raise ValueError(f"That does not look like a model id: {model[:40]}")
            cleaned[provider] = model
        return cleaned

    explanation_level: Literal["simple", "intermediate", "advanced"] | None = None
    assignment_policy: Literal["socratic", "explain", "off"] | None = None
    quiz_checkpoint_slides: int | None = Field(default=None, ge=1, le=100)
    allow_cloud_processing: bool | None = None
    allow_cloud_vision: bool | None = None
    allow_external_search: bool | None = None
    allow_telemetry: bool | None = None
    allow_attention_tracking: bool | None = None
    allow_federated_participation: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=3650)


# --- courses --------------------------------------------------------------
class CourseCreate(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    code: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=4000)
    institution: str = Field(default="", max_length=256)
    integrity_policy: str = Field(default="", max_length=4000)


class CourseUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=256)
    code: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    institution: str | None = Field(default=None, max_length=256)
    integrity_policy: str | None = Field(default=None, max_length=4000)
    archived: bool | None = None


class CourseOut(BaseModel):
    model_config = ORM

    id: str
    title: str
    code: str
    description: str
    institution: str
    integrity_policy: str
    archived: bool
    created_at: datetime
    document_count: int = 0
    page_count: int = 0
    topic_count: int = 0


# --- documents ------------------------------------------------------------
class DocumentOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    title: str
    original_filename: str
    media_type: str
    byte_size: int
    page_count: int
    status: str
    status_detail: str
    kind: str
    embedding_model: str
    extraction_meta: dict[str, Any]
    #: "upload"; "google_drive" or "local_folder" when only the index is kept here.
    source: str = "upload"
    source_ref: str = ""
    created_at: datetime
    folder_id: str | None = None


class PageElementOut(BaseModel):
    index: int
    kind: str
    text: str
    bbox: list[float]
    font_size: float = 0.0
    bold: bool = False


class PageOut(BaseModel):
    model_config = ORM

    page_number: int
    heading: str
    text: str
    width: float
    height: float
    preview_path: str
    has_equations: bool
    has_figures: bool
    has_tables: bool
    elements: list[PageElementOut] = Field(default_factory=list)


class PageSummaryOut(BaseModel):
    model_config = ORM

    page_number: int
    heading: str
    preview_path: str
    has_equations: bool
    has_figures: bool
    has_tables: bool


class UploadResponse(BaseModel):
    document: DocumentOut
    status: str
    page_count: int
    chunk_count: int
    topic_count: int
    warnings: list[str] = Field(default_factory=list)
    duration_ms: int
    #: True when an identical file was already in this course.
    deduplicated: bool = False


class ArchiveMemberOut(BaseModel):
    #: The member's path inside the archive.
    path: str
    #: indexed | partial | failed | skipped
    status: str
    detail: str = ""
    result: UploadResponse | None = None


class ArchiveUploadResponse(BaseModel):
    archive: str
    members: list[ArchiveMemberOut]


class TopicOut(BaseModel):
    model_config = ORM

    id: str
    name: str
    slug: str
    summary: str
    document_id: str | None
    first_page: int
    last_page: int


# --- tutor ----------------------------------------------------------------
class CitationOut(BaseModel):
    marker: int
    chunk_id: str
    document_id: str
    document_title: str = ""
    page_number: int
    section: str = ""
    bbox: list[float] | None = None
    score: float = 0.0
    quote: str = ""
    cited_inline: bool = True


class SourceOut(BaseModel):
    chunk_id: str
    text: str
    page_number: int
    document_id: str
    document_title: str
    section: str
    topic_slug: str
    element_type: str
    bbox: list[float] | None = None
    score: float
    retrievers: list[str] = Field(default_factory=list)


class AskAttachmentIn(BaseModel):
    """A file or photo sent with a question. Read for this answer and not kept."""

    filename: str = Field(min_length=1, max_length=255)
    #: The file's bytes, base64-encoded.
    data: str = Field(max_length=30_000_000)


class GitHubIssueIn(BaseModel):
    #: The issue's link, or ``owner/repository#123``.
    reference: str = Field(min_length=3, max_length=400)


class GitHubIssueOut(BaseModel):
    title: str
    filename: str
    text: str
    url: str
    comment_count: int = 0


class AskRequest(BaseModel):
    question: str = Field(default="", max_length=4000)
    #: Files and photos the question is about.
    attachments: list[AskAttachmentIn] = Field(default_factory=list, max_length=10)
    course_id: str | None = None
    document_id: str | None = None
    session_id: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    mode: Literal["question", "explain", "assignment"] = "question"
    explanation_level: Literal["simple", "intermediate", "advanced"] | None = None
    hint_level: int = Field(default=1, ge=1, le=6)
    #: Per-request opt-in to a cloud provider. Required in addition to the
    #: stored setting; one does not imply the other.
    allow_cloud: bool = False
    provider: str | None = None

    @field_validator("question")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class AnswerResponse(BaseModel):
    session_id: str
    message_id: str
    answer: str
    citations: list[CitationOut] = Field(default_factory=list)
    sources: list[SourceOut] = Field(default_factory=list)
    #: Supported by retrieved course material with at least one valid citation.
    grounded: bool
    #: False when the text was quoted from sources rather than written by a model.
    generative: bool
    abstained: bool
    provider: str
    model: str
    query_class: str = ""
    evidence_sufficient: bool = True
    evidence_note: str = ""
    recommended_action: str = ""
    recommendation_reason: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    warnings: list[str] = Field(default_factory=list)


class MessageOut(BaseModel):
    model_config = ORM

    id: str
    role: str
    content: str
    created_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict)
    citations: list[CitationOut] = Field(default_factory=list)


class LearningSessionOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str | None
    document_id: str | None
    current_page: int
    current_topic: str
    learning_mode: str
    recommended_action: str
    slides_since_checkpoint: int
    last_active_at: datetime
    document_title: str = ""
    course_title: str = ""


class SessionUpdate(BaseModel):
    current_page: int | None = Field(default=None, ge=1)
    current_topic: str | None = None
    learning_mode: str | None = None
    slides_since_checkpoint: int | None = Field(default=None, ge=0)


# --- assessment -----------------------------------------------------------
class QuizGenerateRequest(BaseModel):
    course_id: str
    document_id: str | None = None
    topic_slug: str | None = None
    page_from: int | None = Field(default=None, ge=1)
    page_to: int | None = Field(default=None, ge=1)
    question_count: int = Field(default=5, ge=1, le=40)
    kinds: list[Literal["mcq", "short_answer", "numeric", "explanation"]] = Field(
        default_factory=lambda: ["mcq", "short_answer"]
    )
    difficulty: Literal["easy", "balanced", "hard"] = "balanced"
    kind: Literal["quiz", "mock_exam"] = "quiz"
    time_limit_seconds: int | None = Field(default=None, ge=60, le=4 * 3600)
    topic_weights: dict[str, float] | None = None
    allow_cloud: bool = False
    #: Follow the course's past papers (forms, marks, likely topics). None means
    #: "if they have been analysed"; False writes a generic quiz.
    exam_style: bool | None = None


class QuestionOut(BaseModel):
    model_config = ORM

    id: str
    ordinal: int
    kind: str
    prompt: str
    options: list[str] = Field(default_factory=list)
    marks: int
    difficulty: str
    topic_slug: str
    provenance: str
    source_page: int | None = None


class AssessmentOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    document_id: str | None
    kind: str
    title: str
    total_marks: int
    time_limit_seconds: int | None
    generator: str
    created_at: datetime
    questions: list[QuestionOut] = Field(default_factory=list)
    blueprint: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ResponseIn(BaseModel):
    question_id: str
    selected_option: int | None = None
    answer_text: str = Field(default="", max_length=8000)
    numeric_value: float | None = None


class SubmitRequest(BaseModel):
    responses: list[ResponseIn]
    allow_cloud: bool = False


class GradedResponseOut(BaseModel):
    question_id: str
    awarded_marks: float
    max_marks: float
    correct: bool | None
    marking_method: str
    feedback: str
    expected_answer: str = ""
    correct_option: int | None = None
    explanation: str = ""
    source_page: int | None = None


class AttemptResultOut(BaseModel):
    attempt_id: str
    assessment_id: str
    score: float
    max_score: float
    percentage: float
    responses: list[GradedResponseOut]
    weak_topics: list[str] = Field(default_factory=list)
    mastery_changes: list[dict[str, Any]] = Field(default_factory=list)
    recommended_action: str = ""
    recommendation_reason: str = ""


# --- flashcards -----------------------------------------------------------
class FlashcardGenerateRequest(BaseModel):
    course_id: str
    document_id: str | None = None
    topic_slug: str | None = None
    page_from: int | None = Field(default=None, ge=1)
    page_to: int | None = Field(default=None, ge=1)
    count: int = Field(default=10, ge=1, le=60)
    allow_cloud: bool = False
    exam_style: bool | None = None


class FlashcardOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    document_id: str | None
    topic_slug: str
    front: str
    back: str
    difficulty: str
    provenance: str
    source_page: int | None
    ease: float
    interval_days: int
    repetitions: int
    due_at: datetime


class FlashcardReviewIn(BaseModel):
    rating: int = Field(ge=0, le=3)


# --- notes ----------------------------------------------------------------
class NoteGenerateRequest(BaseModel):
    course_id: str
    document_id: str | None = None
    mode: Literal["concept", "exam", "weakness"] = "concept"
    topic_slug: str | None = None
    title: str | None = None
    allow_cloud: bool = False


class NoteOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    document_id: str | None
    title: str
    mode: str
    body_markdown: str
    generated_by: str
    edited_by_user: bool
    citations: list[Any] = Field(default_factory=list)
    updated_at: datetime


class NoteUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=256)
    body_markdown: str | None = Field(default=None, max_length=200_000)


# --- analytics ------------------------------------------------------------
class ConceptMapNodeOut(BaseModel):
    id: str
    topic_id: str
    slug: str
    name: str
    document_id: str | None
    first_page: int
    mastery_label: Literal["weak", "developing", "strong", "unknown"]
    mastery_probability: float | None = None
    observations: int = 0


class ConceptMapEdgeOut(BaseModel):
    source: str
    target: str
    kind: Literal["prerequisite", "next"]


class ConceptMapOut(BaseModel):
    """A course's topics as a graph, with a Mermaid rendering built by code."""

    nodes: list[ConceptMapNodeOut]
    edges: list[ConceptMapEdgeOut]
    mermaid: str
    #: Slugs of weak topics with no weak predecessor: where to start revising.
    revisit_first: list[str] = Field(default_factory=list)


class MasteryOut(BaseModel):
    model_config = ORM

    topic_slug: str
    topic_name: str
    probability: float
    observations: int
    correct_observations: int
    uncertainty: float
    label: str = "unknown"
    confident: bool = False


class RecommendationOut(BaseModel):
    action: str
    topic_slug: str
    topic_name: str
    reason: str
    priority: int


class DashboardResponse(BaseModel):
    course_count: int
    document_count: int
    page_count: int
    indexed_chunk_count: int
    due_flashcards: int
    upcoming_reviews: int
    recent_sessions: list[LearningSessionOut] = Field(default_factory=list)
    recent_documents: list[DocumentOut] = Field(default_factory=list)
    mastery: list[MasteryOut] = Field(default_factory=list)
    weak_topics: list[MasteryOut] = Field(default_factory=list)
    recommendations: list[RecommendationOut] = Field(default_factory=list)
    recent_attempts: list[dict[str, Any]] = Field(default_factory=list)


# --- attention (experimental) ---------------------------------------------
class AttentionSampleIn(BaseModel):
    page_number: int = Field(ge=1)
    element_index: int = Field(ge=0)
    dwell_ms: int = Field(ge=0, le=600_000)
    source: Literal["simulated", "webcam"] = "simulated"


class AttentionBatchIn(BaseModel):
    document_id: str
    samples: list[AttentionSampleIn] = Field(max_length=2000)


class AttentionReportOut(BaseModel):
    document_id: str
    #: Elements with little recorded dwell relative to the page average.
    low_attention: list[dict[str, Any]] = Field(default_factory=list)
    totals: list[dict[str, Any]] = Field(default_factory=list)
    enabled: bool
    note: str


# --- privacy --------------------------------------------------------------
class ExportResponse(BaseModel):
    exported_at: datetime
    profile: dict[str, Any]
    courses: list[dict[str, Any]]
    documents: list[dict[str, Any]]
    sessions: list[dict[str, Any]]
    flashcards: list[dict[str, Any]]
    assessments: list[dict[str, Any]]
    notes: list[dict[str, Any]]
    mastery: list[dict[str, Any]]
    #: Teaching slides written for pages of the user's lectures.
    slide_guides: list[dict[str, Any]] = Field(default_factory=list)
    lecture_transcripts: list[dict[str, Any]] = Field(default_factory=list)
    #: The user's own writing, kept as examples of their style.
    writing_samples: list[dict[str, Any]] = Field(default_factory=list)
    slide_notes: list[dict[str, Any]] = Field(default_factory=list)
    exam_profiles: list[dict[str, Any]] = Field(default_factory=list)
    #: Projects of the Claude chat, with the names of their files.
    assistant_projects: list[dict[str, Any]] = Field(default_factory=list)
    #: Conversations of the Claude chat as they read on screen. Never the key.
    assistant_chats: list[dict[str, Any]] = Field(default_factory=list)
    #: Connectors (never their tokens) and plugins added to the Claude chat.
    assistant_connectors: list[dict[str, Any]] = Field(default_factory=list)
    assistant_plugins: list[dict[str, Any]] = Field(default_factory=list)
    note: str


class DeleteResultOut(BaseModel):
    deleted: bool
    detail: str


# --- assignment guides ----------------------------------------------------
class PlanCitationOut(BaseModel):
    marker: int
    chunk_id: str
    document_id: str
    document_title: str = ""
    page_number: int
    section: str = ""
    quote: str = ""


class PlanStepOut(BaseModel):
    index: int
    title: str
    instruction: str
    why: str = ""
    requirement_ids: list[str] = Field(default_factory=list)
    #: "slides" when grounded in the course's lecture material, else "beyond".
    grounding: Literal["slides", "beyond"]
    citations: list[PlanCitationOut] = Field(default_factory=list)
    approval: Literal["not_required", "pending", "approved", "declined"]
    #: The warning shown on a step that goes beyond the slides. Empty when grounded.
    disclosure: str = ""
    coverage: float = 0.0
    model_flagged_beyond: bool = False
    beyond_reason: str = ""


class RequirementOut(BaseModel):
    id: str
    text: str
    kind: Literal["deliverable", "constraint", "criterion", "tool"] = "deliverable"
    quote: str = ""


class AssignmentPlanOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    document_id: str
    status: Literal["ready", "needs_approval", "failed"]
    summary: str
    requirements: list[RequirementOut]
    steps: list[PlanStepOut]
    provider: str
    model: str
    #: False means no language model drafted this: it is the brief's
    #: requirements with matching passages, and the UI must say so.
    generative: bool
    warnings: list[str] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    created_at: datetime


class PlanRequest(BaseModel):
    #: Per-request opt-in to a cloud provider, in addition to the stored setting.
    allow_cloud: bool = False
    provider: str | None = None


class StepApprovalRequest(BaseModel):
    approval: Literal["approved", "declined"]


class AttemptRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    allow_cloud: bool = False
    provider: str | None = None


class AttemptIssueOut(BaseModel):
    what: str
    why: str = ""
    citations: list[int] = Field(default_factory=list)


class AttemptReviewOut(BaseModel):
    """A review of the student's attempt at one step: what is wrong, why, next hint."""

    model_config = ORM

    id: str
    plan_id: str
    step_index: int
    attempt_text: str
    verdict: Literal["on_track", "needs_work", "off_track"]
    summary: str
    issues: list[AttemptIssueOut]
    next_hint: str
    #: 1 (concept) to 5 (line-by-line), set by code from how often this step was asked about.
    hint_level: int
    citations: list[PlanCitationOut]
    provider: str
    model: str
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime


class AssignmentOut(BaseModel):
    """One assignment brief in a course, with its latest plan if any."""

    document: DocumentOut
    plan: AssignmentPlanOut | None = None


# --- provider keys (desktop) ------------------------------------------------
class ProviderKeyStatusOut(BaseModel):
    provider: str
    configured: bool
    #: Set outside the app (environment); cannot be removed from inside it.
    from_environment: bool


class ProviderKeysOut(BaseModel):
    #: False on a hosted deployment, where keys belong to the operator.
    editable: bool
    keys: list[ProviderKeyStatusOut]
    #: Where a key entered here is kept: "keychain" on macOS, else the
    #: platform's secret store, or "file" (mode 0600) when none is usable.
    storage: str = "file"


class ProviderKeyIn(BaseModel):
    key: str = Field(min_length=8, max_length=512)


# --- Google Drive ----------------------------------------------------------------
class DriveLinkOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    folder_id: str
    folder_name: str
    recursive: bool
    last_synced_at: datetime | None
    last_summary: dict[str, Any]


class GoogleDriveStatusOut(BaseModel):
    #: An OAuth client is set up on this installation.
    configured: bool
    #: Where that client comes from: "bundled" (shipped with the app, nothing
    #: to type), "settings" (typed into the desktop app), "environment" (the
    #: operator's), or "none".
    client_source: Literal["bundled", "settings", "environment", "none"]
    #: The desktop app lets the user enter the client; a hosted site does not.
    editable: bool
    connected: bool
    #: The connection may write (newer connections); an older read-only one
    #: has to be made again before notes can be saved to Drive.
    can_write: bool = False
    account_email: str = ""
    links: list[DriveLinkOut] = Field(default_factory=list)
    #: What the app keeps for a Drive file. Always the index alone.
    keeps: Literal["index_only"] = "index_only"


class DriveConnectRequest(BaseModel):
    #: On the desktop the backend opens the consent page itself; a test or a
    #: caller that opens it another way says no.
    open_browser: bool = True


class DriveConnectOut(BaseModel):
    auth_url: str
    redirect_uri: str


class DriveFileOut(BaseModel):
    id: str
    name: str
    mime_type: str
    modified_time: str
    size: int
    is_folder: bool
    importable: bool
    why_skipped: str
    path: str = ""


class DriveListingOut(BaseModel):
    folder: DriveFileOut
    parent_id: str
    files: list[DriveFileOut]


class DriveImportRequest(BaseModel):
    course_id: str
    #: A folder id or link. Empty means "just these files".
    folder: str = ""
    file_ids: list[str] = Field(default_factory=list, max_length=200)
    recursive: bool = True
    #: Keep the folder linked to the course so it can be synced later.
    link: bool = False


class DriveImportOutcomeOut(BaseModel):
    file_id: str
    name: str
    path: str = ""
    #: indexed | partial | failed | skipped | unchanged | removed
    status: str
    detail: str = ""
    document_id: str | None = None


class DriveImportOut(BaseModel):
    course_id: str
    outcomes: list[DriveImportOutcomeOut]
    counts: dict[str, int]
    link: DriveLinkOut | None = None
    duration_ms: int = 0


# --- folders on this machine ----------------------------------------------------------
class LocalFolderScanOut(BaseModel):
    #: queued | running | done | failed | cancelled
    state: str
    #: Asked to stop; it finishes the file it is on first.
    stopping: bool = False
    #: "documents" or "media": the slow part (images, recordings) comes last.
    phase: str = "documents"
    done: int = 0
    total: int = 0
    current: str = ""
    counts: dict[str, int] = Field(default_factory=dict)
    error: str = ""


class WritingSampleOut(BaseModel):
    """Something the student wrote, kept as an example of their style."""

    id: str
    filename: str
    word_count: int
    #: Its opening words, so the student can see which file this is.
    preview: str = ""
    created_at: datetime | None = None


class WritingSamplesOut(BaseModel):
    samples: list[WritingSampleOut] = Field(default_factory=list)
    max_samples: int = 5


class LocalFolderLinkOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    path: str
    recursive: bool
    read_media: bool
    last_scanned_at: datetime | None
    last_summary: dict[str, Any]
    #: "assignment_file" for a folder linked to an assignment; empty or "lecture" otherwise.
    kind: str | None = None
    #: The course folder its files are filed in, if any.
    folder_id: str | None = None
    #: Present while a scan is in progress or just finished.
    scan: LocalFolderScanOut | None = None


class LocalFolderLinkIn(BaseModel):
    course_id: str
    path: str = Field(min_length=1, max_length=1024)
    recursive: bool = True
    #: Consent for the cloud model to read images and recordings in it.
    read_media: bool = False
    #: Run the first scan before answering (tests); otherwise in the background.
    wait: bool = False
    #: What its files are: lectures (the default), or the files of an assignment.
    kind: Literal["lecture", "assignment_file"] = "lecture"
    #: The course folder to file them in: an assignment's folder.
    folder_id: str = ""


class LocalFoldersOut(BaseModel):
    #: False on a hosted deployment, which has no file system of the user's.
    available: bool
    links: list[LocalFolderLinkOut] = Field(default_factory=list)


# --- saving a note next to the material --------------------------------------------
class NoteSaveRequest(BaseModel):
    #: "local" (a folder linked on this Mac) or "drive" (a linked Drive folder).
    target: Literal["local", "drive"]
    link_id: str


class NoteSavedOut(BaseModel):
    target: str
    #: The file's path on this Mac, or its Drive link.
    location: str


# --- slide guides -----------------------------------------------------------
class GuideCardOut(BaseModel):
    #: "overview" | "explanation" | "equation" | "visual" | "example" | "background"
    kind: str
    title: str
    markdown: str
    #: True when the content is the model's own rather than the slide's.
    beyond_slide: bool = False


class VideoLinkOut(BaseModel):
    title: str
    url: str


class GuideCheckOut(BaseModel):
    """What the completeness check found in a slide's explanation."""

    #: False when the explanation stopped part-way or skipped part of the slide.
    complete: bool = True
    #: What is missing, as sentences for the student.
    problems: list[str] = Field(default_factory=list)
    #: Times the writer was asked this time; 0 for an explanation read back from storage.
    attempts: int = 0


class SlideGuideOut(BaseModel):
    document_id: str
    page_number: int
    cards: list[GuideCardOut]
    #: Search links built from the model's phrases; never a model-written address.
    videos: list[VideoLinkOut] = Field(default_factory=list)
    #: "llm:<provider>" when a model wrote it, "source_outline" for the slide's own text.
    generated_by: str
    model: str = ""
    level: str = "intermediate"
    saw_image: bool = False
    used_transcript: bool = False
    #: False for the slide's own text, which is not kept: opening the slide again asks again.
    saved: bool = True
    warnings: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None
    #: The checkpoint's verdict. Absent for the slide's own text, which is not an explanation.
    check: GuideCheckOut | None = None


class SlideGuideStatusOut(BaseModel):
    """What is already written for a page, without writing anything."""

    guide: SlideGuideOut | None = None


class SlideGuideRequest(BaseModel):
    #: Second half of the consent gate; the first is the stored setting.
    allow_cloud: bool = False
    #: Write it again even though one is kept.
    regenerate: bool = False
    level: Literal["simple", "intermediate", "advanced"] | None = None


class GuideJobOut(BaseModel):
    """A whole lecture being explained."""

    #: "queued" | "running" | "done" | "failed" | "cancelled"
    state: str
    total: int = 0
    done: int = 0
    written: int = 0
    failed: int = 0
    error: str = ""
    #: Asked to stop; the slides already with the model are still coming back.
    stopping: bool = False


class GuidedPagesOut(BaseModel):
    """Which pages of a document already have teaching slides."""

    pages: list[int] = Field(default_factory=list)
    page_count: int = 0
    #: The explain-all job for this lecture, while it runs and a while after.
    job: GuideJobOut | None = None
    has_transcript: bool = False


class ExplainAllRequest(BaseModel):
    allow_cloud: bool = False
    level: Literal["simple", "intermediate", "advanced"] | None = None
    #: Also rewrite the slides already explained.
    regenerate: bool = False


class TranscriptOut(BaseModel):
    document_id: str
    filename: str
    word_count: int
    updated_at: datetime | None = None


class TranscriptStatusOut(BaseModel):
    """`transcript` is null when the lecture has none."""

    transcript: TranscriptOut | None = None


class SlideNoteOut(BaseModel):
    document_id: str
    page_number: int
    text: str = ""
    updated_at: datetime | None = None


class SlideNoteListItem(BaseModel):
    document_id: str
    document_title: str
    course_id: str
    page_number: int
    text: str
    updated_at: datetime | None = None


class SlideNoteIn(BaseModel):
    text: str = Field(default="", max_length=20000)


class ExamPaperOut(BaseModel):
    document_id: str
    title: str
    page_count: int
    status: str


class ExamProfileOut(BaseModel):
    """A course's past papers and what was learned from them."""

    course_id: str
    papers: list[ExamPaperOut] = Field(default_factory=list)
    #: None until the papers have been analysed.
    profile: dict[str, Any] | None = None
    #: "llm:<provider>" when a model analysed the papers, "counted" for the format only.
    generated_by: str = ""
    model: str = ""
    #: True when papers were added, removed or changed since the analysis.
    stale: bool = False
    warnings: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None


class ExamAnalyseRequest(BaseModel):
    allow_cloud: bool = False


class DocumentUpdate(BaseModel):
    kind: Literal["lecture", "past_paper", "assignment", "textbook", "assignment_file"] | None = (
        None
    )
    #: The folder to file it in; an empty string takes it out of its folder.
    folder_id: str | None = None


class FolderOut(BaseModel):
    model_config = ORM

    id: str
    course_id: str
    name: str
    #: "course" | "assignments"
    section: str
    document_count: int = 0


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    section: Literal["course", "assignments"] = "course"


class FolderUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class CouncilSeatOut(BaseModel):
    """One of the four models, and whether it can take part right now."""

    key: str
    name: str
    model: str = ""
    ready: bool = False
    local: bool = False
    #: Why it cannot take part, or what using it means.
    detail: str = ""


class CouncilRunOut(BaseModel):
    model_config = ORM

    id: str
    document_id: str
    #: "guide" | "solution"
    kind: str
    #: queued | running | done | failed | cancelled
    status: str
    phase: str = ""
    phase_detail: str = ""
    members: list[dict[str, Any]] = Field(default_factory=list)
    reference_document_ids: list[str] = Field(default_factory=list)
    #: What the student asked for, if they said anything.
    instructions: str | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    result_markdown: str = ""
    consensus: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CouncilStateOut(BaseModel):
    """Where an assignment stands: its seats, its guide and its completed work."""

    seats: list[CouncilSeatOut]
    guide: CouncilRunOut | None = None
    solution: CouncilRunOut | None = None


class CouncilStartRequest(BaseModel):
    allow_cloud: bool = False
    #: The files to use as references. Empty means every lecture in the course.
    reference_document_ids: list[str] = Field(default_factory=list)
    #: Seat only these models; empty seats every one that is ready.
    members: list[Literal["anthropic", "openai", "gemini", "ollama"]] = Field(default_factory=list)
    #: What the student wants, in their own words: a focus, a constraint, a format.
    instructions: str = Field(default="", max_length=4000)


# --- the Claude chat ---------------------------------------------------------
class AssistantModelOut(BaseModel):
    id: str
    label: str
    detail: str = ""


class AssistantKeyOut(BaseModel):
    """Whether this account has a Claude API key. The value is never returned."""

    configured: bool
    #: "account" (saved in the chat) | "installation" (this machine's own key) | ""
    source: str = ""
    #: The last four characters, so the screen can say which key is saved.
    hint: str = ""


class AssistantStatusOut(BaseModel):
    """What the chat needs before it can be used, and which of it is in place."""

    key: AssistantKeyOut
    models: list[AssistantModelOut]
    default_model: str
    #: The operator's switch: may anything here go to a cloud model at all.
    installation_allows_cloud: bool
    #: This account's own switch, in Settings.
    account_allows_cloud: bool
    #: True when a message can be sent: both switches on and a key present.
    ready: bool
    max_upload_bytes: int


class AssistantKeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=400)


class AssistantFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    #: "image" | "pdf" | "text" | "file"
    kind: str
    media_type: str
    byte_size: int
    created_at: datetime | None = None


class AssistantThreadSummaryOut(BaseModel):
    id: str
    title: str
    model: str
    project_id: str | None = None
    #: The linked folder it works in, if it is a conversation about one.
    workspace_id: str | None = None
    created_at: datetime
    updated_at: datetime
    #: A reply is being written for it right now.
    running: bool = False


class AssistantItemOut(BaseModel):
    """One message as the screen draws it."""

    role: Literal["user", "assistant"]
    #: A student's own words (their messages only).
    text: str = ""
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    #: An assistant reply in order: text, and the steps it took.
    blocks: list[dict[str, Any]] = Field(default_factory=list)


class AssistantUsageOut(BaseModel):
    input: int = 0
    output: int = 0
    #: An estimate at list prices, not a bill.
    cost_usd: float = 0.0


class AssistantThreadOut(AssistantThreadSummaryOut):
    items: list[AssistantItemOut] = Field(default_factory=list)
    usage: AssistantUsageOut = Field(default_factory=AssistantUsageOut)


class AssistantThreadCreate(BaseModel):
    project_id: str | None = None
    #: Start the conversation in a linked folder, with the tools to work in it.
    workspace_id: str | None = None
    model: str = ""


class TeamStartRequest(BaseModel):
    allow_cloud: bool = False
    #: Seat only these models; empty seats every one that is ready.
    members: list[Literal["anthropic", "openai", "gemini", "ollama"]] = Field(default_factory=list)
    #: What the student wants, in their own words.
    instructions: str = Field(default="", max_length=6000)


class TeamAnswersRequest(BaseModel):
    #: The student's answer to each question, by its id. A question left out is not answered.
    answers: dict[str, str] = Field(default_factory=dict)


class TeamRunDecision(BaseModel):
    """The student's answer to "may this command be run on your Mac?"."""

    allow: bool
    #: Let the program use the network. Off unless the student turns it on.
    network: bool = False
    timeout_minutes: float = Field(default=10, ge=0.1, le=180)
    #: The Python to use, as a full path; empty uses the one that was found.
    interpreter: str = Field(default="", max_length=1024)
    #: Run it again without asking after a correction, for the rest of this run.
    remember: bool = False


class TeamRunOut(BaseModel):
    model_config = ORM

    id: str
    workspace_id: str
    status: str
    stage: str
    phase_detail: str = ""
    instructions: str = ""
    members: list[dict[str, Any]] = Field(default_factory=list)
    dossier: str = ""
    scouting: list[dict[str, Any]] = Field(default_factory=list)
    #: The names of the files every model was given in full.
    pack_files: list[str] = Field(default_factory=list)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    answers: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    work: dict[str, Any] = Field(default_factory=dict)
    files: list[dict[str, Any]] = Field(default_factory=list)
    pending_run: dict[str, Any] = Field(default_factory=dict)
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)
    error: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None


class TeamStateOut(BaseModel):
    seats: list[CouncilSeatOut]
    run: TeamRunOut | None = None
    #: Whether code can be run on this machine at all (the Mac app, with its sandbox).
    can_run_code: bool = False
    output_folder: str = ""


class WorkspaceIn(BaseModel):
    course_id: str
    path: str = Field(min_length=1, max_length=1024)
    #: The assignment folder of the course it belongs to, if any.
    folder_id: str = ""


class WorkspaceOut(BaseModel):
    """A folder on this machine that Claude works in where it is."""

    id: str
    course_id: str
    folder_id: str | None = None
    path: str
    name: str
    #: False when the folder has been moved, renamed or its drive is not connected.
    exists: bool = True
    file_count: int = 0
    total_bytes: int = 0
    #: Suffix -> how many, the commonest first.
    kinds: dict[str, int] = Field(default_factory=dict)
    #: True when counting stopped early: there are at least this many.
    truncated: bool = False
    #: Where the files Claude writes go, inside the folder.
    output_folder: str = ""
    #: Its conversations, newest first.
    threads: list[AssistantThreadSummaryOut] = Field(default_factory=list)


class WorkspacesOut(BaseModel):
    #: False on a hosted deployment, which has no file system of the user's.
    available: bool
    workspaces: list[WorkspaceOut] = Field(default_factory=list)


class AssistantThreadUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    #: A project to move it into; an empty string takes it out of its project.
    project_id: str | None = None


class AssistantMessageIn(BaseModel):
    text: str = Field(default="", max_length=400_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=10)
    model: str = ""


class AssistantProjectOut(BaseModel):
    id: str
    name: str
    description: str = ""
    instructions: str = ""
    thread_count: int = 0
    file_count: int = 0
    created_at: datetime
    updated_at: datetime


class AssistantProjectDetailOut(AssistantProjectOut):
    files: list[AssistantFileOut] = Field(default_factory=list)
    threads: list[AssistantThreadSummaryOut] = Field(default_factory=list)


class AssistantProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    instructions: str = Field(default="", max_length=40_000)


class AssistantProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    instructions: str | None = Field(default=None, max_length=40_000)


class AssistantConnectorOut(BaseModel):
    """A remote MCP server connected to the chat. Its token is never returned."""

    id: str
    #: The name the API knows it by.
    name: str
    label: str
    url: str
    has_token: bool
    #: It was signed in to, as opposed to given a pasted token.
    signed_in: bool = False
    enabled: bool
    #: The plugin it came with, if any.
    plugin_id: str | None = None
    created_at: datetime


class AssistantConnectorCreate(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=1000)
    token: str = Field(default="", max_length=8000)


class AssistantConnectorUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=1000)
    #: A new token; an empty string removes the saved one; absent keeps it.
    token: str | None = Field(default=None, max_length=8000)
    enabled: bool | None = None


class AssistantConnectorTestOut(BaseModel):
    ok: bool
    #: The tools the server offered, when it answered.
    tools: list[str] = Field(default_factory=list)
    detail: str = ""


class AssistantSkillOut(BaseModel):
    #: The name Claude loads it under.
    name: str
    description: str = ""
    file_count: int = 0


class AssistantCommandOut(BaseModel):
    #: What is typed after "/".
    name: str
    description: str = ""
    plugin: str = ""


class AssistantPluginOut(BaseModel):
    id: str
    name: str
    version: str = ""
    description: str = ""
    enabled: bool
    skills: list[AssistantSkillOut] = Field(default_factory=list)
    commands: list[AssistantCommandOut] = Field(default_factory=list)
    #: What its archive held that is not used here.
    notes: list[str] = Field(default_factory=list)
    created_at: datetime


class AssistantPluginUpdate(BaseModel):
    enabled: bool


class AssistantExtensionsOut(BaseModel):
    connectors: list[AssistantConnectorOut] = Field(default_factory=list)
    plugins: list[AssistantPluginOut] = Field(default_factory=list)
    #: The commands of the plugins that are switched on, for the "/" menu.
    commands: list[AssistantCommandOut] = Field(default_factory=list)
    max_connectors: int = 10


class AssistantConnectorSignInOut(BaseModel):
    #: Where to send the browser to sign in to the connector.
    authorization_url: str
