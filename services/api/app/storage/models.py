"""SQLAlchemy ORM models.

The schema is deliberately provider-neutral (no SQLite-only column types) so the
same models can back a hosted PostgreSQL deployment.  SQLite-specific features
(FTS5 for sparse retrieval) live in :mod:`app.rag.sparse` behind an interface.

Ownership is modelled explicitly: every row that can contain private academic
content carries a ``user_id`` so authorisation can be enforced in the repository
layer rather than relying on callers to filter correctly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSON, list[Any]: JSON}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class User(Base, TimestampMixin):
    """A local profile (desktop) or an authenticated account (hosted)."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    handle: Mapped[str] = mapped_column(String(128), unique=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    is_local_profile: Mapped[bool] = mapped_column(Boolean, default=True)

    # --- hosted accounts -------------------------------------------------
    #: Null for the desktop's local profile, which has nothing to sign in to.
    #: Stored lower-cased so lookups are case-insensitive.
    email: Mapped[str | None] = mapped_column(String(320), unique=True, default=None)
    #: Argon2id hash. Never a password, and never logged.
    password_hash: Mapped[str | None] = mapped_column(String(512), default=None)
    #: Bumping this invalidates every outstanding session for the user, which
    #: is what a password change and "sign out everywhere" both need.
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    courses: Mapped[list[Course]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    settings: Mapped[UserSettings | None] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )


class UserSettings(Base, TimestampMixin):
    """Per-user preferences, including the privacy and consent controls."""

    __tablename__ = "user_settings"

    user_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    theme: Mapped[str] = mapped_column(String(16), default="system")
    learning_style: Mapped[str] = mapped_column(String(32), default="balanced")
    explanation_level: Mapped[str] = mapped_column(String(16), default="intermediate")
    #: Guidance policy for the assignment coach: "socratic" | "explain" | "off".
    assignment_policy: Mapped[str] = mapped_column(String(16), default="socratic")
    quiz_checkpoint_slides: Mapped[int] = mapped_column(Integer, default=5)
    #: The generation provider this user chose in Settings. Empty means the
    #: installation's default (STUDYPILOT_LLM_PROVIDER). Needed on the desktop,
    #: where there is no environment to configure the default in.
    preferred_llm_provider: Mapped[str] = mapped_column(String(32), default="")
    #: Model id per provider key, e.g. {"anthropic": "claude-opus-5-5"}. A
    #: provider absent here uses its own default. Nullable so an existing
    #: database gains the column without a rewrite; code reads None as {}.
    preferred_llm_models: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)

    # Privacy / consent. All default to the most private option.
    allow_cloud_processing: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_cloud_vision: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_external_search: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_telemetry: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_attention_tracking: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_federated_participation: Mapped[bool] = mapped_column(Boolean, default=False)
    retention_days: Mapped[int | None] = mapped_column(Integer, default=None)

    user: Mapped[User] = relationship(back_populates="settings")


class Course(Base, TimestampMixin):
    __tablename__ = "courses"
    __table_args__ = (Index("ix_courses_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(256))
    code: Mapped[str] = mapped_column(String(64), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    institution: Mapped[str] = mapped_column(String(256), default="")
    #: Institution-specific academic-integrity note shown to the assignment coach.
    integrity_policy: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)

    user: Mapped[User] = relationship(back_populates="courses")
    documents: Mapped[list[Document]] = relationship(
        back_populates="course", cascade="all, delete-orphan"
    )
    topics: Mapped[list[Topic]] = relationship(
        back_populates="course", cascade="all, delete-orphan"
    )


class Document(Base, TimestampMixin):
    """An uploaded source file plus its ingestion state."""

    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_course", "course_id"),
        Index("ix_documents_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(512))
    original_filename: Mapped[str] = mapped_column(String(512))
    media_type: Mapped[str] = mapped_column(String(128), default="application/pdf")
    #: SHA-256 of the file bytes; also the blob-store key.
    content_hash: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    #: "pending" | "processing" | "indexed" | "partial" | "failed"
    status: Mapped[str] = mapped_column(String(16), default="pending")
    status_detail: Mapped[str] = mapped_column(Text, default="")
    #: lecture | past_paper | assignment (a brief) | textbook | assignment_file
    kind: Mapped[str] = mapped_column(String(32), default="lecture")
    embedding_model: Mapped[str] = mapped_column(String(128), default="")
    extraction_meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: Where the bytes live: "upload" (the blob store) or "google_drive" (only
    #: the index is kept here; the file is read from Drive when opened).
    source: Mapped[str] = mapped_column(String(32), default="upload")
    #: The file's id at the source, empty for an upload.
    source_ref: Mapped[str] = mapped_column(String(256), default="")
    #: The source's modification stamp when it was indexed; a sync compares it.
    source_version: Mapped[str] = mapped_column(String(64), default="")
    #: The folder the student filed it in within its course, if any. Not a
    #: foreign key: deleting a folder leaves its documents in the course.
    folder_id: Mapped[str | None] = mapped_column(String(32), default=None)

    course: Mapped[Course] = relationship(back_populates="documents")
    pages: Mapped[list[Page]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="Page.page_number"
    )
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class AssignmentPlan(Base, TimestampMixin):
    """A step-by-step guide derived from one assignment brief.

    The brief is a :class:`Document` of kind ``assignment``. The plan is kept
    as JSON because its shape is owned by :mod:`app.assignments.planner` and
    revised with it; the columns here are what the API filters and the UI
    lists on.

    Every step records how it is grounded. ``slides`` means the step cites
    the course's own lecture material and the deterministic coverage check
    agreed; ``beyond`` means it does not, and the step then waits for the
    student's explicit approval with a disclosure saying so. That decision is
    made in code, never by the model — the model may flag a step as beyond
    the slides, but it cannot declare one grounded.
    """

    __tablename__ = "assignment_plans"
    __table_args__ = (
        Index("ix_assignment_plans_document", "document_id"),
        Index("ix_assignment_plans_user_course", "user_id", "course_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    #: "ready" | "needs_approval" | "failed"
    status: Mapped[str] = mapped_column(String(16), default="ready")
    #: Requirements extracted from the brief: see planner.Requirement.
    requirements: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: Ordered steps: see planner.PlanStep.
    steps: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: A one-paragraph summary of what the brief asks for, in the model's words
    #: or, without a model, the brief's own opening lines.
    summary: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    #: False when no language model was involved and the plan is a list of the
    #: brief's requirements with matching material, not a drafted guide.
    generative: Mapped[bool] = mapped_column(Boolean, default=False)
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)


class AssignmentAttempt(Base, TimestampMixin):
    """One review of the student's attempt at one step of a plan.

    Kept whole — the attempt text and the review — so the next review of the
    same step can see what was already said and raise the hint level, and so
    the student can look back at how their reasoning changed. Private to the
    account, deleted with the plan.
    """

    __tablename__ = "assignment_attempts"
    __table_args__ = (Index("ix_assignment_attempts_plan", "plan_id", "step_index"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    plan_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("assignment_plans.id", ondelete="CASCADE")
    )
    step_index: Mapped[int] = mapped_column(Integer)
    attempt_text: Mapped[str] = mapped_column(Text)
    #: "on_track" | "needs_work" | "off_track"
    verdict: Mapped[str] = mapped_column(String(16), default="needs_work")
    summary: Mapped[str] = mapped_column(Text, default="")
    #: [{"what", "why", "citations": [n]}]
    issues: Mapped[list[Any]] = mapped_column(JSON, default=list)
    next_hint: Mapped[str] = mapped_column(Text, default="")
    hint_level: Mapped[int] = mapped_column(Integer, default=1)
    citations: Mapped[list[Any]] = mapped_column(JSON, default=list)
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)


class Page(Base):
    """One page (PDF) or slide (PPTX) with its extracted elements."""

    __tablename__ = "pages"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_pages_doc_number"),
        Index("ix_pages_document", "document_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    page_number: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str] = mapped_column(String(512), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    width: Mapped[float] = mapped_column(Float, default=0.0)
    height: Mapped[float] = mapped_column(Float, default=0.0)
    preview_path: Mapped[str] = mapped_column(String(512), default="")
    #: Extracted elements with bounding boxes: see app.ingestion.pdf.PageElement.
    elements: Mapped[list[Any]] = mapped_column(JSON, default=list)
    has_equations: Mapped[bool] = mapped_column(Boolean, default=False)
    has_figures: Mapped[bool] = mapped_column(Boolean, default=False)
    has_tables: Mapped[bool] = mapped_column(Boolean, default=False)

    document: Mapped[Document] = relationship(back_populates="pages")


class Topic(Base, TimestampMixin):
    """A concept detected in course material, used for mastery and navigation."""

    __tablename__ = "topics"
    __table_args__ = (Index("ix_topics_course", "course_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(256))
    slug: Mapped[str] = mapped_column(String(256))
    summary: Mapped[str] = mapped_column(Text, default="")
    document_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE"), default=None
    )
    first_page: Mapped[int] = mapped_column(Integer, default=0)
    last_page: Mapped[int] = mapped_column(Integer, default=0)
    #: Ids of topics that are prerequisites for this one.
    prerequisite_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)

    course: Mapped[Course] = relationship(back_populates="topics")


class Chunk(Base):
    """A retrievable unit of content with full provenance.

    Parent chunks carry page-level context used for answer generation; child
    chunks are the smaller units that are embedded and matched.
    """

    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_document", "document_id"),
        Index("ix_chunks_user", "user_id"),
        Index("ix_chunks_course", "course_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    parent_id: Mapped[str | None] = mapped_column(String(32), default=None)
    #: "parent" | "child"
    level: Mapped[str] = mapped_column(String(8), default="child")
    page_number: Mapped[int] = mapped_column(Integer, default=0)
    #: Inclusive page span; equals page_number for single-page chunks.
    page_end: Mapped[int] = mapped_column(Integer, default=0)
    section: Mapped[str] = mapped_column(String(512), default="")
    topic_slug: Mapped[str] = mapped_column(String(256), default="")
    #: "text" | "heading" | "table" | "figure" | "equation"
    element_type: Mapped[str] = mapped_column(String(32), default="text")
    text: Mapped[str] = mapped_column(Text)
    #: [x0, y0, x1, y1] in PDF points, for in-viewer highlighting.
    bbox: Mapped[list[Any] | None] = mapped_column(JSON, default=None)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0)
    document_version: Mapped[int] = mapped_column(Integer, default=1)
    embedding_model: Mapped[str] = mapped_column(String(128), default="")
    ordinal: Mapped[int] = mapped_column(Integer, default=0)

    document: Mapped[Document] = relationship(back_populates="chunks")


class LearningSession(Base, TimestampMixin):
    """A resumable study session; the persisted projection of the agent state."""

    __tablename__ = "learning_sessions"
    __table_args__ = (Index("ix_sessions_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("courses.id", ondelete="CASCADE"), default=None
    )
    document_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE"), default=None
    )
    current_page: Mapped[int] = mapped_column(Integer, default=1)
    current_topic: Mapped[str] = mapped_column(String(256), default="")
    learning_mode: Mapped[str] = mapped_column(String(32), default="read")
    recommended_action: Mapped[str] = mapped_column(String(64), default="")
    slides_since_checkpoint: Mapped[int] = mapped_column(Integer, default=0)
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    messages: Mapped[list[Message]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="Message.created_at"
    )


class Message(Base):
    """One turn of a tutor conversation."""

    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_session", "session_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("learning_sessions.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    #: Provenance for the answer: provider, grounding state, citation list.
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[LearningSession] = relationship(back_populates="messages")
    citations: Mapped[list[Citation]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class Citation(Base):
    """A resolved pointer from generated text back into a source document."""

    __tablename__ = "citations"
    __table_args__ = (Index("ix_citations_message", "message_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("messages.id", ondelete="CASCADE")
    )
    chunk_id: Mapped[str] = mapped_column(String(32))
    document_id: Mapped[str] = mapped_column(String(32))
    page_number: Mapped[int] = mapped_column(Integer)
    marker: Mapped[int] = mapped_column(Integer, default=1)
    quote: Mapped[str] = mapped_column(Text, default="")
    bbox: Mapped[list[Any] | None] = mapped_column(JSON, default=None)
    score: Mapped[float] = mapped_column(Float, default=0.0)

    message: Mapped[Message] = relationship(back_populates="citations")


class Flashcard(Base, TimestampMixin):
    __tablename__ = "flashcards"
    __table_args__ = (Index("ix_flashcards_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    document_id: Mapped[str | None] = mapped_column(String(32), default=None)
    topic_slug: Mapped[str] = mapped_column(String(256), default="")
    front: Mapped[str] = mapped_column(Text)
    back: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(String(16), default="medium")
    #: Provenance is a first-class field: never claim a card came from a past paper.
    #: "ai_generated" | "past_paper" | "past_paper_variation" | "user"
    provenance: Mapped[str] = mapped_column(String(32), default="ai_generated")
    source_page: Mapped[int | None] = mapped_column(Integer, default=None)
    source_chunk_id: Mapped[str | None] = mapped_column(String(32), default=None)
    # SM-2 style scheduling state.
    ease: Mapped[float] = mapped_column(Float, default=2.5)
    interval_days: Mapped[int] = mapped_column(Integer, default=0)
    repetitions: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)

    reviews: Mapped[list[FlashcardReview]] = relationship(
        back_populates="card", cascade="all, delete-orphan"
    )


class FlashcardReview(Base):
    __tablename__ = "flashcard_reviews"
    __table_args__ = (Index("ix_reviews_card", "card_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    card_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("flashcards.id", ondelete="CASCADE")
    )
    rating: Mapped[int] = mapped_column(Integer)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    interval_days: Mapped[int] = mapped_column(Integer, default=0)

    card: Mapped[Flashcard] = relationship(back_populates="reviews")


class Assessment(Base, TimestampMixin):
    """A generated quiz or mock examination."""

    __tablename__ = "assessments"
    __table_args__ = (Index("ix_assessments_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    document_id: Mapped[str | None] = mapped_column(String(32), default=None)
    #: "quiz" | "mock_exam"
    kind: Mapped[str] = mapped_column(String(16), default="quiz")
    title: Mapped[str] = mapped_column(String(256), default="")
    blueprint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    time_limit_seconds: Mapped[int | None] = mapped_column(Integer, default=None)
    total_marks: Mapped[int] = mapped_column(Integer, default=0)
    generator: Mapped[str] = mapped_column(String(64), default="")

    questions: Mapped[list[Question]] = relationship(
        back_populates="assessment", cascade="all, delete-orphan", order_by="Question.ordinal"
    )
    attempts: Mapped[list[AssessmentAttempt]] = relationship(
        back_populates="assessment", cascade="all, delete-orphan"
    )


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (Index("ix_questions_assessment", "assessment_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    assessment_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("assessments.id", ondelete="CASCADE")
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0)
    #: "mcq" | "short_answer" | "numeric" | "explanation"
    kind: Mapped[str] = mapped_column(String(16), default="mcq")
    prompt: Mapped[str] = mapped_column(Text)
    options: Mapped[list[Any]] = mapped_column(JSON, default=list)
    correct_option: Mapped[int | None] = mapped_column(Integer, default=None)
    expected_answer: Mapped[str] = mapped_column(Text, default="")
    #: Keywords/criteria used for deterministic or rubric-based marking.
    rubric: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    numeric_answer: Mapped[float | None] = mapped_column(Float, default=None)
    numeric_tolerance: Mapped[float] = mapped_column(Float, default=0.01)
    marks: Mapped[int] = mapped_column(Integer, default=1)
    difficulty: Mapped[str] = mapped_column(String(16), default="medium")
    topic_slug: Mapped[str] = mapped_column(String(256), default="")
    provenance: Mapped[str] = mapped_column(String(32), default="ai_generated")
    source_chunk_id: Mapped[str | None] = mapped_column(String(32), default=None)
    source_page: Mapped[int | None] = mapped_column(Integer, default=None)
    explanation: Mapped[str] = mapped_column(Text, default="")

    assessment: Mapped[Assessment] = relationship(back_populates="questions")


class AssessmentAttempt(Base):
    __tablename__ = "assessment_attempts"
    __table_args__ = (Index("ix_attempts_assessment", "assessment_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    assessment_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("assessments.id", ondelete="CASCADE")
    )
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    max_score: Mapped[float] = mapped_column(Float, default=0.0)
    feedback: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    assessment: Mapped[Assessment] = relationship(back_populates="attempts")
    responses: Mapped[list[QuestionResponse]] = relationship(
        back_populates="attempt", cascade="all, delete-orphan"
    )


class QuestionResponse(Base):
    __tablename__ = "question_responses"
    __table_args__ = (Index("ix_responses_attempt", "attempt_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    attempt_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("assessment_attempts.id", ondelete="CASCADE")
    )
    question_id: Mapped[str] = mapped_column(String(32))
    selected_option: Mapped[int | None] = mapped_column(Integer, default=None)
    answer_text: Mapped[str] = mapped_column(Text, default="")
    numeric_value: Mapped[float | None] = mapped_column(Float, default=None)
    awarded_marks: Mapped[float] = mapped_column(Float, default=0.0)
    max_marks: Mapped[float] = mapped_column(Float, default=0.0)
    correct: Mapped[bool | None] = mapped_column(Boolean, default=None)
    #: "deterministic" | "rubric" | "llm_rubric" | "unmarked"
    marking_method: Mapped[str] = mapped_column(String(24), default="deterministic")
    feedback: Mapped[str] = mapped_column(Text, default="")

    attempt: Mapped[AssessmentAttempt] = relationship(back_populates="responses")


class MasteryEstimate(Base, TimestampMixin):
    """Interpretable per-topic mastery with uncertainty and evidence count."""

    __tablename__ = "mastery_estimates"
    __table_args__ = (
        UniqueConstraint("user_id", "course_id", "topic_slug", name="uq_mastery_scope"),
        Index("ix_mastery_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    topic_slug: Mapped[str] = mapped_column(String(256))
    topic_name: Mapped[str] = mapped_column(String(256), default="")
    #: P(knows the skill) under Bayesian Knowledge Tracing.
    probability: Mapped[float] = mapped_column(Float, default=0.25)
    observations: Mapped[int] = mapped_column(Integer, default=0)
    correct_observations: Mapped[int] = mapped_column(Integer, default=0)
    #: Width of the credible interval; wide means "we do not know yet".
    uncertainty: Mapped[float] = mapped_column(Float, default=1.0)
    last_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class Note(Base, TimestampMixin):
    __tablename__ = "notes"
    __table_args__ = (Index("ix_notes_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    document_id: Mapped[str | None] = mapped_column(String(32), default=None)
    title: Mapped[str] = mapped_column(String(256))
    #: "concept" | "exam" | "weakness"
    mode: Mapped[str] = mapped_column(String(16), default="concept")
    body_markdown: Mapped[str] = mapped_column(Text, default="")
    generated_by: Mapped[str] = mapped_column(String(64), default="")
    edited_by_user: Mapped[bool] = mapped_column(Boolean, default=False)
    citations: Mapped[list[Any]] = mapped_column(JSON, default=list)


class AttentionSample(Base):
    """Aggregated, opt-in attention estimates.

    Stores only element-level dwell aggregates, never raw gaze coordinates or
    camera frames. See docs/PRIVACY.md.
    """

    __tablename__ = "attention_samples"
    __table_args__ = (Index("ix_attention_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(String(32))
    page_number: Mapped[int] = mapped_column(Integer)
    element_index: Mapped[int] = mapped_column(Integer)
    dwell_ms: Mapped[int] = mapped_column(Integer, default=0)
    #: "simulated" | "webcam" — simulated is the MVP default.
    source: Mapped[str] = mapped_column(String(16), default="simulated")
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


ALL_TABLES = Base.metadata


class DriveConnection(Base, TimestampMixin):
    """One Google account linked by a user, tokens encrypted at rest.

    The ciphertext is a Fernet token over the access and refresh tokens; the
    key is held by `app.secrets` (Keychain on a Mac, environment when hosted)
    and never stored next to this row.
    """

    __tablename__ = "drive_connections"

    user_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    account_email: Mapped[str] = mapped_column(String(320), default="")
    scope: Mapped[str] = mapped_column(String(512), default="")
    token_ciphertext: Mapped[str] = mapped_column(Text, default="")


class DriveLink(Base, TimestampMixin):
    """A Drive folder kept linked to a course, re-checked on "Sync now"."""

    __tablename__ = "drive_links"
    __table_args__ = (
        UniqueConstraint("course_id", "folder_id", name="uq_drive_links_course_folder"),
        Index("ix_drive_links_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    folder_id: Mapped[str] = mapped_column(String(256))
    folder_name: Mapped[str] = mapped_column(String(512), default="")
    recursive: Mapped[bool] = mapped_column(Boolean, default=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    #: Counts from the last sync, for the Library to show.
    last_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class OAuthFlow(Base):
    """An authorisation in progress: the state the browser must bring back.

    Rows live for minutes. The verifier never leaves this process, which is
    what makes the authorisation code useless to anyone who intercepts it.
    """

    __tablename__ = "oauth_flows"

    state: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(32), default="google")
    verifier: Mapped[str] = mapped_column(String(256))
    redirect_uri: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LocalFolderLink(Base, TimestampMixin):
    """A folder on this machine kept linked to a course, indexed in place.

    Nothing is copied: a document from here keeps its index and reads its
    bytes from the file when opened. Desktop only; a hosted deployment has no
    file system of the user's to read.
    """

    __tablename__ = "local_folder_links"
    __table_args__ = (
        UniqueConstraint("course_id", "path", name="uq_local_folder_links_course_path"),
        Index("ix_local_folder_links_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024))
    recursive: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Images and recordings go to the consent-gated model on each scan.
    read_media: Mapped[bool] = mapped_column(Boolean, default=False)
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: What its files are to the course: lectures, or the files of an assignment.
    #: Empty on links made before this was asked, which are lectures.
    kind: Mapped[str | None] = mapped_column(String(32), default=None)
    #: The course folder its files are filed in, if any (an assignment's folder).
    folder_id: Mapped[str | None] = mapped_column(String(32), default=None)


class SlideGuide(Base, TimestampMixin):
    """The teaching slides written for one page of a document.

    Written once by a model and kept, so reopening a slide is instant and
    costs nothing. One per page: a regeneration replaces it. Removed with the
    document it explains.
    """

    __tablename__ = "slide_guides"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_slide_guides_doc_page"),
        Index("ix_slide_guides_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    page_number: Mapped[int] = mapped_column(Integer)
    #: The explanation depth it was written at: "simple" | "intermediate" | "advanced".
    level: Mapped[str] = mapped_column(String(16), default="intermediate")
    #: [{"kind", "title", "markdown"}], in reading order.
    cards: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: Search phrases for finding a lecture video; links are built from them.
    video_queries: Mapped[list[Any]] = mapped_column(JSON, default=list)
    generated_by: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(String(64), default="")
    #: True when the model was shown the slide as an image, not only its text.
    saw_image: Mapped[bool] = mapped_column(Boolean, default=False)
    #: True when the class transcript was in front of the model too.
    used_transcript: Mapped[bool] = mapped_column(Boolean, default=False)


class WritingSample(Base, TimestampMixin):
    """Something the student wrote, kept as an example of how they write.

    It belongs to the student, not to a course: a way of writing is the same
    in every module. Only its text is kept, and it is never indexed, searched
    or cited from: its one use is to show a model the tone and shape the
    student's own report should have.
    """

    __tablename__ = "writing_samples"
    __table_args__ = (Index("ix_writing_samples_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(512), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    word_count: Mapped[int] = mapped_column(Integer, default=0)


class Workspace(Base, TimestampMixin):
    """A folder on this machine that Claude works in, where it is.

    Only the path is kept. Nothing in the folder is copied, indexed or read
    until a conversation asks for it. Desktop only: a hosted deployment has
    no file system of the user's.
    """

    __tablename__ = "workspaces"
    __table_args__ = (Index("ix_workspaces_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    #: The assignment folder of the course it belongs to, if any.
    folder_id: Mapped[str | None] = mapped_column(String(32), default=None)
    path: Mapped[str] = mapped_column(String(1024))
    name: Mapped[str] = mapped_column(String(200), default="")


class TeamRun(Base, TimestampMixin):
    """Several models doing one assignment in a linked folder, start to finish.

    One run goes through stages and can stop twice to wait for the student:
    once for answers to what the models ask before they begin, and once for
    permission to run the finished code. Everything said and done is kept:
    what the scout read, the plan and the work with their discussions, the
    files written, and every time the code was run with what it printed.
    """

    __tablename__ = "team_runs"
    __table_args__ = (Index("ix_team_runs_workspace", "workspace_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32))
    workspace_id: Mapped[str] = mapped_column(String(32))
    #: queued | running | waiting_answers | waiting_approval | done | failed | cancelled
    status: Mapped[str] = mapped_column(String(24), default="queued")
    #: Where it has got to: explore | requests | plan | work | check | run | done
    stage: Mapped[str] = mapped_column(String(24), default="explore")
    phase_detail: Mapped[str] = mapped_column(Text, default="")
    #: What the student asked for, in their own words.
    instructions: Mapped[str] = mapped_column(Text, default="")
    allow_cloud: Mapped[bool] = mapped_column(Boolean, default=False)
    #: The seats asked for; empty means every model that is ready.
    member_keys: Mapped[list[Any]] = mapped_column(JSON, default=list)
    members: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: What the scout wrote after going through the folder.
    dossier: Mapped[str] = mapped_column(Text, default="")
    #: What the scout asked for and what came back: [{"asked", "summary"}].
    scouting: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: The files every model is given in full: [{"title", "text"}].
    pack: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: [{"id", "text", "asked_by"}], and the student's answers by id.
    questions: Mapped[list[Any]] = mapped_column(JSON, default=list)
    answers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: The plan and the work, each a discussion: {"status", "events", "result_markdown",
    #: "consensus", "members", "warnings"}.
    plan: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    work: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: Files written into the folder: [{"path", "bytes"}].
    files: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: The command waiting for the student's permission, if one is.
    pending_run: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: What the student allowed: {"network", "timeout", "interpreter", "remember"}.
    run_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: Each time the code was run: {"command", "exit_code", "seconds", "output", "ok", "note"}.
    attempts: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: What was made and where it stands, for the student.
    summary: Mapped[str] = mapped_column(Text, default="")
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(Text, default="")


class LectureTranscript(Base, TimestampMixin):
    """What was said in the class a lecture's slides were shown in.

    One per document. It is not indexed for search or cited from: its job is
    to tell the slide explainer how the lecturer actually taught each slide.
    Removed with the lecture it belongs to.
    """

    __tablename__ = "lecture_transcripts"
    __table_args__ = (
        UniqueConstraint("document_id", name="uq_lecture_transcripts_document"),
        Index("ix_lecture_transcripts_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    filename: Mapped[str] = mapped_column(String(512), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    word_count: Mapped[int] = mapped_column(Integer, default=0)


class SlideNote(Base, TimestampMixin):
    """The student's own note on one slide. One per page; an empty note is deleted."""

    __tablename__ = "slide_notes"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_slide_notes_doc_page"),
        Index("ix_slide_notes_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    page_number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, default="")


class ExamProfile(Base, TimestampMixin):
    """What a course's past papers say about its exam, and what is likely next.

    One per course, replaced when the papers are analysed again. ``papers``
    records which papers it was drawn from, so a profile older than the
    papers can be shown as out of date.
    """

    __tablename__ = "exam_profiles"
    __table_args__ = (
        UniqueConstraint("course_id", name="uq_exam_profiles_course"),
        Index("ix_exam_profiles_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    profile: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    papers: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    #: "llm:<provider>" when a model analysed the papers, "counted" for the fallback.
    generated_by: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(String(128), default="")


class CourseFolder(Base, TimestampMixin):
    """A folder the student made to organise a course's files.

    ``section`` says where it shows: among the course's lectures, or among its
    assignments. It groups documents; it holds no files of its own, and
    deleting it leaves the documents in the course.
    """

    __tablename__ = "course_folders"
    __table_args__ = (Index("ix_course_folders_course", "course_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    #: "course" | "assignments"
    section: Mapped[str] = mapped_column(String(16), default="course")


class CouncilRun(Base, TimestampMixin):
    """One discussion between models about one assignment.

    Kept whole: who took part, every draft, issue, ruling and vote, and the
    version they ended on. The discussion is the evidence for the answer, so
    it is stored beside it rather than thrown away.
    """

    __tablename__ = "council_runs"
    __table_args__ = (
        Index("ix_council_runs_document", "document_id"),
        Index("ix_council_runs_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[str] = mapped_column(String(32), ForeignKey("courses.id", ondelete="CASCADE"))
    #: The assignment brief it is about.
    document_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("documents.id", ondelete="CASCADE")
    )
    #: "guide" (the step-by-step process) | "solution" (the completed assignment)
    kind: Mapped[str] = mapped_column(String(16))
    #: queued | running | done | failed | cancelled
    status: Mapped[str] = mapped_column(String(16), default="queued")
    phase: Mapped[str] = mapped_column(String(32), default="")
    phase_detail: Mapped[str] = mapped_column(Text, default="")
    #: [{"key", "name", "model", "local"}] for the models that took part.
    members: Mapped[list[Any]] = mapped_column(JSON, default=list)
    reference_document_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: What the student asked for in their own words, if they said anything.
    instructions: Mapped[str | None] = mapped_column(Text, default=None)
    #: The numbered passages the models were given, as citations.
    citations: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: The discussion, in order: drafts, reviews, defences, rulings, votes.
    events: Mapped[list[Any]] = mapped_column(JSON, default=list)
    result_markdown: Mapped[str] = mapped_column(Text, default="")
    consensus: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(Text, default="")


class AssistantKey(Base, TimestampMixin):
    """The Claude API key one account typed in for the chat, encrypted at rest.

    One row per account. The ciphertext is a Fernet token; the key that opens
    it is kept where the installation keeps its secrets, never in this table,
    so a copy of the database alone gives nobody a usable key. ``hint`` is the
    last four characters, so the screen can say which key is saved without
    the value ever leaving the server again.
    """

    __tablename__ = "assistant_keys"

    user_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    ciphertext: Mapped[str] = mapped_column(Text)
    hint: Mapped[str] = mapped_column(String(8), default="")


class AssistantProject(Base, TimestampMixin):
    """A project in the chat: instructions and files shared by its conversations.

    Every conversation started in a project is given the project's
    instructions and can see its files, so a course or a piece of work is
    explained once rather than at the top of every chat.
    """

    __tablename__ = "assistant_projects"
    __table_args__ = (Index("ix_assistant_projects_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    #: What Claude is told at the start of every conversation in the project.
    instructions: Mapped[str] = mapped_column(Text, default="")


class AssistantThread(Base, TimestampMixin):
    """One conversation with Claude in the chat.

    ``messages`` is the conversation exactly as it is sent to the Messages
    API, and it is only ever appended to: the model's thinking blocks are
    signed against everything before them, so an edited history is refused.
    Attached files are held as small placeholders here and their bytes in the
    blob store, so a photo is not stored again in every row that follows it.
    """

    __tablename__ = "assistant_threads"
    __table_args__ = (Index("ix_assistant_threads_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    #: The project it belongs to, if any. Not a foreign key: deleting a project
    #: leaves its conversations, outside any project.
    project_id: Mapped[str | None] = mapped_column(String(32), default=None)
    title: Mapped[str] = mapped_column(String(200), default="")
    #: The model the last turn was asked of.
    model: Mapped[str] = mapped_column(String(64), default="")
    messages: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: How many messages it holds, kept beside them so a list of chats can
    #: leave the conversations themselves unread, and skip the empty ones.
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    #: Running token counts: {"input", "output", "cache_read", "cache_write", "cost_usd"}.
    usage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    #: The linked folder it works in, if it is a conversation about one.
    workspace_id: Mapped[str | None] = mapped_column(String(32), default=None)


class AssistantAttachment(Base, TimestampMixin):
    """A file or photo in the chat: attached to a message, or kept in a project.

    Exactly one of ``thread_id`` and ``project_id`` is set. Neither is a
    foreign key, so the row outlives nothing by accident: the repository
    removes a conversation's or a project's files with it, bytes included.
    """

    __tablename__ = "assistant_attachments"
    __table_args__ = (
        Index("ix_assistant_attachments_thread", "thread_id"),
        Index("ix_assistant_attachments_project", "project_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    thread_id: Mapped[str | None] = mapped_column(String(32), default=None)
    project_id: Mapped[str | None] = mapped_column(String(32), default=None)
    filename: Mapped[str] = mapped_column(String(512))
    media_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    #: How Claude is shown it: "image" | "pdf" | "text" | "file" (named, not shown).
    kind: Mapped[str] = mapped_column(String(16), default="file")
    #: Where the bytes are in the blob store's keyed area.
    asset_key: Mapped[str] = mapped_column(String(256))


class AssistantConnector(Base, TimestampMixin):
    """A remote MCP server an account has connected to the chat.

    Anthropic's API reaches the server; this application only stores where it
    is and, if it needs one, the access token for it, encrypted like the
    account's Claude key and never returned.
    """

    __tablename__ = "assistant_connectors"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_assistant_connectors_user_name"),
        Index("ix_assistant_connectors_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    #: The name the API knows it by: lower-case letters, digits, "-" and "_".
    name: Mapped[str] = mapped_column(String(64))
    #: What the student called it.
    label: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(1000))
    token_ciphertext: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    #: The plugin it came with, if it was not added by hand.
    plugin_id: Mapped[str | None] = mapped_column(String(32), default=None)
    #: What a sign-in left behind, encrypted: the registration with the
    #: connector's authorisation server, the refresh token, when the access
    #: token expires, and a sign-in that is under way.
    oauth_ciphertext: Mapped[str] = mapped_column(Text, default="")
    #: The state a sign-in under way must bring back; cleared when it does.
    oauth_state: Mapped[str | None] = mapped_column(String(64), default=None)
    #: A sign-in was completed and its token is the one in use.
    signed_in: Mapped[bool] = mapped_column(Boolean, default=False)


class AssistantPlugin(Base, TimestampMixin):
    """A plugin added to the chat: its skills and commands, read from its archive.

    Only text is kept. A skill's instructions and reference files are read by
    Claude when a task calls for them; a command is a prompt run by typing its
    name. Nothing in a plugin is executed here.
    """

    __tablename__ = "assistant_plugins"
    __table_args__ = (Index("ix_assistant_plugins_user", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(40), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    #: [{"name", "description", "body", "files": {path: text}}]
    skills: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: [{"name", "description", "body"}]
    commands: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: What the archive held that is not used here, for the screen to say.
    notes: Mapped[list[Any]] = mapped_column(JSON, default=list)
