"""Repository layer.

Every method that reads or writes private content takes an explicit
``user_id`` and filters on it.  This is the single enforcement point for
ownership: route handlers never build their own queries, so a missing filter
cannot leak another user's material.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.storage.models import (
    Assessment,
    AssessmentAttempt,
    AssignmentAttempt,
    AssignmentPlan,
    AssistantAttachment,
    AssistantConnector,
    AssistantKey,
    AssistantPlugin,
    AssistantProject,
    AssistantThread,
    AttentionSample,
    Chunk,
    Citation,
    CouncilRun,
    Course,
    CourseFolder,
    Document,
    DriveConnection,
    DriveLink,
    ExamProfile,
    Flashcard,
    FlashcardReview,
    LearningSession,
    LectureTranscript,
    LocalFolderLink,
    MasteryEstimate,
    Message,
    Note,
    OAuthFlow,
    Page,
    Question,
    QuestionResponse,
    SlideGuide,
    SlideNote,
    TeamRun,
    Topic,
    User,
    UserSettings,
    Workspace,
    WritingSample,
)


class NotFoundError(LookupError):
    """Raised when a row does not exist, or is not owned by the caller.

    Deliberately indistinguishable from "does not exist" so that the API cannot
    be used to probe for the existence of another user's documents.
    """


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: str) -> User:
        user = self.session.get(User, user_id)
        if user is None:
            raise NotFoundError(user_id)
        return user

    def get_by_handle(self, handle: str) -> User | None:
        return self.session.scalar(select(User).where(User.handle == handle))

    def ensure_local_profile(self, handle: str = "local", display_name: str = "Me") -> User:
        """Return the desktop's single local profile, creating it if absent.

        The first two requests of a fresh installation arrive together (the
        app shell asks for the dashboard and the course list at once), and
        each finds no profile. Both try to insert; the unique handle makes the
        second fail. That is the expected outcome, not an error: roll back to
        the savepoint and read the row the other request committed.
        """
        user = self.get_by_handle(handle)
        if user is not None:
            return user
        savepoint = self.session.begin_nested()
        try:
            user = User(handle=handle, display_name=display_name, is_local_profile=True)
            self.session.add(user)
            self.session.flush()
            self.session.add(UserSettings(user_id=user.id))
            self.session.flush()
            savepoint.commit()
            return user
        except IntegrityError:
            savepoint.rollback()
            existing = self.get_by_handle(handle)
            if existing is None:  # pragma: no cover - the other writer rolled back too
                raise
            return existing

    def settings(self, user_id: str) -> UserSettings:
        row = self.session.get(UserSettings, user_id)
        if row is None:
            row = UserSettings(user_id=user_id)
            self.session.add(row)
            self.session.flush()
        return row

    def update_settings(self, user_id: str, values: dict[str, object]) -> UserSettings:
        row = self.settings(user_id)
        for key, value in values.items():
            if value is not None and hasattr(row, key):
                setattr(row, key, value)
        self.session.flush()
        return row

    def delete_all_data(self, user_id: str) -> None:
        """Hard-delete every row belonging to a user (right to erasure)."""
        user = self.session.get(User, user_id)
        if user is not None:
            self.session.delete(user)
            self.session.flush()


class CourseRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, *, include_archived: bool = False) -> list[Course]:
        stmt = select(Course).where(Course.user_id == user_id)
        if not include_archived:
            stmt = stmt.where(Course.archived.is_(False))
        return list(self.session.scalars(stmt.order_by(Course.created_at.desc())))

    def get(self, user_id: str, course_id: str) -> Course:
        course = self.session.scalar(
            select(Course).where(Course.id == course_id, Course.user_id == user_id)
        )
        if course is None:
            raise NotFoundError(course_id)
        return course

    def create(self, user_id: str, **values: object) -> Course:
        course = Course(user_id=user_id, **values)  # type: ignore[arg-type]
        self.session.add(course)
        self.session.flush()
        return course

    def update(self, user_id: str, course_id: str, values: dict[str, object]) -> Course:
        course = self.get(user_id, course_id)
        for key, value in values.items():
            if value is not None and hasattr(course, key):
                setattr(course, key, value)
        self.session.flush()
        return course

    def delete(self, user_id: str, course_id: str) -> None:
        course = self.get(user_id, course_id)
        self.session.delete(course)
        self.session.flush()

    def counts(self, user_id: str, course_id: str) -> dict[str, int]:
        self.get(user_id, course_id)
        documents = self.session.scalar(
            select(func.count(Document.id)).where(Document.course_id == course_id)
        )
        pages = self.session.scalar(
            select(func.count(Page.id))
            .select_from(Page)
            .join(Document, Document.id == Page.document_id)
            .where(Document.course_id == course_id)
        )
        topics = self.session.scalar(
            select(func.count(Topic.id)).where(Topic.course_id == course_id)
        )
        return {
            "documents": int(documents or 0),
            "pages": int(pages or 0),
            "topics": int(topics or 0),
        }


class DocumentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, course_id: str | None = None) -> list[Document]:
        stmt = select(Document).where(Document.user_id == user_id)
        if course_id:
            stmt = stmt.where(Document.course_id == course_id)
        return list(self.session.scalars(stmt.order_by(Document.created_at.desc())))

    def get(self, user_id: str, document_id: str) -> Document:
        document = self.session.scalar(
            select(Document).where(Document.id == document_id, Document.user_id == user_id)
        )
        if document is None:
            raise NotFoundError(document_id)
        return document

    def find_by_hash(self, user_id: str, course_id: str, content_hash: str) -> Document | None:
        return self.session.scalar(
            select(Document).where(
                Document.user_id == user_id,
                Document.course_id == course_id,
                Document.content_hash == content_hash,
            )
        )

    def create(self, **values: object) -> Document:
        document = Document(**values)  # type: ignore[arg-type]
        self.session.add(document)
        self.session.flush()
        return document

    def set_status(self, document: Document, status: str, detail: str = "") -> Document:
        document.status = status
        document.status_detail = detail
        self.session.flush()
        return document

    def delete(self, user_id: str, document_id: str) -> Document:
        document = self.get(user_id, document_id)
        self.session.delete(document)
        self.session.flush()
        return document

    def pages(self, user_id: str, document_id: str) -> list[Page]:
        self.get(user_id, document_id)
        return list(
            self.session.scalars(
                select(Page).where(Page.document_id == document_id).order_by(Page.page_number)
            )
        )

    def page(self, user_id: str, document_id: str, page_number: int) -> Page:
        self.get(user_id, document_id)
        page = self.session.scalar(
            select(Page).where(Page.document_id == document_id, Page.page_number == page_number)
        )
        if page is None:
            raise NotFoundError(f"{document_id}#{page_number}")
        return page


class ChunkRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_all(self, chunks: list[Chunk]) -> None:
        self.session.add_all(chunks)
        self.session.flush()

    def get_many(self, user_id: str, chunk_ids: list[str]) -> list[Chunk]:
        if not chunk_ids:
            return []
        rows = list(
            self.session.scalars(
                select(Chunk).where(Chunk.user_id == user_id, Chunk.id.in_(chunk_ids))
            )
        )
        order = {cid: i for i, cid in enumerate(chunk_ids)}
        return sorted(rows, key=lambda c: order.get(c.id, len(order)))

    def get(self, user_id: str, chunk_id: str) -> Chunk:
        chunk = self.session.scalar(
            select(Chunk).where(Chunk.id == chunk_id, Chunk.user_id == user_id)
        )
        if chunk is None:
            raise NotFoundError(chunk_id)
        return chunk

    def scoped_ids(
        self,
        user_id: str,
        *,
        course_ids: list[str] | None = None,
        document_ids: list[str] | None = None,
        level: str = "child",
    ) -> list[str]:
        """Return the chunk ids the caller is allowed to retrieve from.

        This is the access-control filter applied *before* retrieval.
        """
        stmt = select(Chunk.id).where(Chunk.user_id == user_id, Chunk.level == level)
        if course_ids:
            stmt = stmt.where(Chunk.course_id.in_(course_ids))
        if document_ids:
            stmt = stmt.where(Chunk.document_id.in_(document_ids))
        return list(self.session.scalars(stmt))

    def by_document(self, user_id: str, document_id: str, level: str | None = None) -> list[Chunk]:
        stmt = select(Chunk).where(Chunk.user_id == user_id, Chunk.document_id == document_id)
        if level:
            stmt = stmt.where(Chunk.level == level)
        return list(self.session.scalars(stmt.order_by(Chunk.ordinal)))

    def delete_for_document(self, document_id: str) -> list[str]:
        ids = list(self.session.scalars(select(Chunk.id).where(Chunk.document_id == document_id)))
        self.session.execute(delete(Chunk).where(Chunk.document_id == document_id))
        self.session.flush()
        return ids

    def count(self, user_id: str, level: str = "child") -> int:
        """Count chunks. Defaults to ``child``: the retrievable, embedded units.

        Parent chunks are page-level context, not search targets, so counting
        them would overstate how much material is actually indexed.
        """
        stmt = select(func.count(Chunk.id)).where(Chunk.user_id == user_id)
        if level:
            stmt = stmt.where(Chunk.level == level)
        return int(self.session.scalar(stmt) or 0)


class TopicRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, course_id: str | None = None) -> list[Topic]:
        stmt = select(Topic).where(Topic.user_id == user_id)
        if course_id:
            stmt = stmt.where(Topic.course_id == course_id)
        return list(self.session.scalars(stmt.order_by(Topic.first_page)))

    def upsert_many(
        self, user_id: str, course_id: str, topics: list[dict[str, object]]
    ) -> list[Topic]:
        result: list[Topic] = []
        for payload in topics:
            slug = str(payload["slug"])
            existing = self.session.scalar(
                select(Topic).where(
                    Topic.user_id == user_id, Topic.course_id == course_id, Topic.slug == slug
                )
            )
            if existing is None:
                existing = Topic(
                    user_id=user_id, course_id=course_id, slug=slug, name=str(payload["name"])
                )
                self.session.add(existing)
            for key, value in payload.items():
                if key != "slug" and hasattr(existing, key):
                    setattr(existing, key, value)
            result.append(existing)
        self.session.flush()
        return result


class SessionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, limit: int = 20) -> list[LearningSession]:
        return list(
            self.session.scalars(
                select(LearningSession)
                .where(LearningSession.user_id == user_id)
                .order_by(LearningSession.last_active_at.desc())
                .limit(limit)
            )
        )

    def get(self, user_id: str, session_id: str) -> LearningSession:
        row = self.session.scalar(
            select(LearningSession).where(
                LearningSession.id == session_id, LearningSession.user_id == user_id
            )
        )
        if row is None:
            raise NotFoundError(session_id)
        return row

    def create(self, user_id: str, **values: object) -> LearningSession:
        row = LearningSession(user_id=user_id, **values)  # type: ignore[arg-type]
        self.session.add(row)
        self.session.flush()
        return row

    def get_or_create_for_document(
        self, user_id: str, course_id: str, document_id: str
    ) -> LearningSession:
        row = self.session.scalar(
            select(LearningSession)
            .where(
                LearningSession.user_id == user_id,
                LearningSession.document_id == document_id,
            )
            .order_by(LearningSession.last_active_at.desc())
        )
        if row is not None:
            return row
        return self.create(user_id, course_id=course_id, document_id=document_id)

    def touch(self, row: LearningSession, **values: object) -> LearningSession:
        for key, value in values.items():
            if value is not None and hasattr(row, key):
                setattr(row, key, value)
        row.last_active_at = datetime.now(UTC)
        self.session.flush()
        return row

    def messages(self, user_id: str, session_id: str, limit: int = 200) -> list[Message]:
        self.get(user_id, session_id)
        rows = list(
            self.session.scalars(
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
        )
        return list(reversed(rows))

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        meta: dict[str, object] | None = None,
        citations: list[dict[str, object]] | None = None,
    ) -> Message:
        message = Message(session_id=session_id, role=role, content=content, meta=meta or {})
        self.session.add(message)
        self.session.flush()
        for index, citation in enumerate(citations or [], start=1):
            self.session.add(
                Citation(
                    message_id=message.id,
                    marker=int(citation.get("marker", index)),
                    chunk_id=str(citation.get("chunk_id", "")),
                    document_id=str(citation.get("document_id", "")),
                    page_number=int(citation.get("page_number", 0)),
                    quote=str(citation.get("quote", "")),
                    bbox=citation.get("bbox"),  # type: ignore[arg-type]
                    score=float(citation.get("score", 0.0)),
                )
            )
        self.session.flush()
        return message

    def delete(self, user_id: str, session_id: str) -> None:
        self.session.delete(self.get(user_id, session_id))
        self.session.flush()


class FlashcardRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_all(self, cards: list[Flashcard]) -> list[Flashcard]:
        self.session.add_all(cards)
        self.session.flush()
        return cards

    def list(
        self,
        user_id: str,
        *,
        course_id: str | None = None,
        document_id: str | None = None,
        due_only: bool = False,
        limit: int = 100,
    ) -> list[Flashcard]:
        stmt = select(Flashcard).where(Flashcard.user_id == user_id, Flashcard.suspended.is_(False))
        if course_id:
            stmt = stmt.where(Flashcard.course_id == course_id)
        if document_id:
            stmt = stmt.where(Flashcard.document_id == document_id)
        if due_only:
            stmt = stmt.where(Flashcard.due_at <= datetime.now(UTC))
        return list(self.session.scalars(stmt.order_by(Flashcard.due_at).limit(limit)))

    def get(self, user_id: str, card_id: str) -> Flashcard:
        card = self.session.scalar(
            select(Flashcard).where(Flashcard.id == card_id, Flashcard.user_id == user_id)
        )
        if card is None:
            raise NotFoundError(card_id)
        return card

    def record_review(self, card: Flashcard, rating: int, interval_days: int) -> FlashcardReview:
        review = FlashcardReview(card_id=card.id, rating=rating, interval_days=interval_days)
        self.session.add(review)
        self.session.flush()
        return review

    def due_count(self, user_id: str) -> int:
        return int(
            self.session.scalar(
                select(func.count(Flashcard.id)).where(
                    Flashcard.user_id == user_id,
                    Flashcard.suspended.is_(False),
                    Flashcard.due_at <= datetime.now(UTC),
                )
            )
            or 0
        )

    def upcoming(self, user_id: str, days: int = 7) -> int:
        horizon = datetime.now(UTC) + timedelta(days=days)
        return int(
            self.session.scalar(
                select(func.count(Flashcard.id)).where(
                    Flashcard.user_id == user_id,
                    Flashcard.suspended.is_(False),
                    Flashcard.due_at <= horizon,
                )
            )
            or 0
        )


class AssessmentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, **values: object) -> Assessment:
        row = Assessment(**values)  # type: ignore[arg-type]
        self.session.add(row)
        self.session.flush()
        return row

    def add_questions(self, questions: list[Question]) -> None:
        self.session.add_all(questions)
        self.session.flush()

    def get(self, user_id: str, assessment_id: str) -> Assessment:
        row = self.session.scalar(
            select(Assessment).where(Assessment.id == assessment_id, Assessment.user_id == user_id)
        )
        if row is None:
            raise NotFoundError(assessment_id)
        return row

    def list(
        self,
        user_id: str,
        *,
        course_id: str | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[Assessment]:
        stmt = select(Assessment).where(Assessment.user_id == user_id)
        if course_id:
            stmt = stmt.where(Assessment.course_id == course_id)
        if kind:
            stmt = stmt.where(Assessment.kind == kind)
        return list(self.session.scalars(stmt.order_by(Assessment.created_at.desc()).limit(limit)))

    def questions(self, assessment_id: str) -> list[Question]:
        return list(
            self.session.scalars(
                select(Question)
                .where(Question.assessment_id == assessment_id)
                .order_by(Question.ordinal)
            )
        )

    def start_attempt(self, user_id: str, assessment: Assessment) -> AssessmentAttempt:
        attempt = AssessmentAttempt(
            assessment_id=assessment.id,
            user_id=user_id,
            max_score=float(assessment.total_marks),
        )
        self.session.add(attempt)
        self.session.flush()
        return attempt

    def get_attempt(self, user_id: str, attempt_id: str) -> AssessmentAttempt:
        row = self.session.scalar(
            select(AssessmentAttempt).where(
                AssessmentAttempt.id == attempt_id, AssessmentAttempt.user_id == user_id
            )
        )
        if row is None:
            raise NotFoundError(attempt_id)
        return row

    def save_responses(self, attempt: AssessmentAttempt, responses: list[QuestionResponse]) -> None:
        self.session.add_all(responses)
        self.session.flush()

    def attempts_for(self, user_id: str, limit: int = 20) -> list[AssessmentAttempt]:
        return list(
            self.session.scalars(
                select(AssessmentAttempt)
                .where(
                    AssessmentAttempt.user_id == user_id,
                    AssessmentAttempt.submitted_at.is_not(None),
                )
                .order_by(AssessmentAttempt.submitted_at.desc())
                .limit(limit)
            )
        )

    def responses(self, attempt_id: str) -> list[QuestionResponse]:
        return list(
            self.session.scalars(
                select(QuestionResponse).where(QuestionResponse.attempt_id == attempt_id)
            )
        )


class MasteryRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, course_id: str | None = None) -> list[MasteryEstimate]:
        stmt = select(MasteryEstimate).where(MasteryEstimate.user_id == user_id)
        if course_id:
            stmt = stmt.where(MasteryEstimate.course_id == course_id)
        return list(self.session.scalars(stmt.order_by(MasteryEstimate.probability)))

    def get_or_create(
        self, user_id: str, course_id: str, topic_slug: str, topic_name: str = ""
    ) -> MasteryEstimate:
        row = self.session.scalar(
            select(MasteryEstimate).where(
                MasteryEstimate.user_id == user_id,
                MasteryEstimate.course_id == course_id,
                MasteryEstimate.topic_slug == topic_slug,
            )
        )
        if row is None:
            row = MasteryEstimate(
                user_id=user_id,
                course_id=course_id,
                topic_slug=topic_slug,
                topic_name=topic_name or topic_slug,
            )
            self.session.add(row)
            self.session.flush()
        return row

    def save(self, row: MasteryEstimate) -> MasteryEstimate:
        self.session.flush()
        return row


class NoteRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, course_id: str | None = None) -> list[Note]:
        stmt = select(Note).where(Note.user_id == user_id)
        if course_id:
            stmt = stmt.where(Note.course_id == course_id)
        return list(self.session.scalars(stmt.order_by(Note.updated_at.desc())))

    def get(self, user_id: str, note_id: str) -> Note:
        row = self.session.scalar(select(Note).where(Note.id == note_id, Note.user_id == user_id))
        if row is None:
            raise NotFoundError(note_id)
        return row

    def create(self, **values: object) -> Note:
        row = Note(**values)  # type: ignore[arg-type]
        self.session.add(row)
        self.session.flush()
        return row

    def update(self, user_id: str, note_id: str, values: dict[str, object]) -> Note:
        row = self.get(user_id, note_id)
        for key, value in values.items():
            if value is not None and hasattr(row, key):
                setattr(row, key, value)
        row.edited_by_user = True
        self.session.flush()
        return row

    def delete(self, user_id: str, note_id: str) -> None:
        self.session.delete(self.get(user_id, note_id))
        self.session.flush()


class AttentionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_samples(self, samples: list[AttentionSample]) -> None:
        self.session.add_all(samples)
        self.session.flush()

    def aggregate_for_document(self, user_id: str, document_id: str) -> list[dict[str, object]]:
        rows = self.session.execute(
            select(
                AttentionSample.page_number,
                AttentionSample.element_index,
                func.sum(AttentionSample.dwell_ms),
                func.max(AttentionSample.source),
            )
            .where(
                AttentionSample.user_id == user_id,
                AttentionSample.document_id == document_id,
            )
            .group_by(AttentionSample.page_number, AttentionSample.element_index)
        ).all()
        return [
            {
                "page_number": int(r[0]),
                "element_index": int(r[1]),
                "dwell_ms": int(r[2] or 0),
                "source": r[3],
            }
            for r in rows
        ]

    def delete_all(self, user_id: str) -> int:
        result = self.session.execute(
            delete(AttentionSample).where(AttentionSample.user_id == user_id)
        )
        self.session.flush()
        return int(result.rowcount or 0)


class AssignmentAttemptRepository:
    """Reviews of a student's attempts, per plan step, oldest first."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_plan(self, user_id: str, plan_id: str) -> list[AssignmentAttempt]:
        return list(
            self.session.scalars(
                select(AssignmentAttempt)
                .where(AssignmentAttempt.user_id == user_id, AssignmentAttempt.plan_id == plan_id)
                .order_by(AssignmentAttempt.created_at.asc(), AssignmentAttempt.id.asc())
            )
        )

    def list_for_step(self, user_id: str, plan_id: str, step_index: int) -> list[AssignmentAttempt]:
        return [a for a in self.list_for_plan(user_id, plan_id) if a.step_index == step_index]

    def create(self, user_id: str, **values: object) -> AssignmentAttempt:
        row = AssignmentAttempt(user_id=user_id, **values)  # type: ignore[arg-type]
        self.session.add(row)
        self.session.flush()
        return row


class AssignmentPlanRepository:
    """Plans are private to the account that owns the brief, like everything."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def latest_for_document(self, user_id: str, document_id: str) -> AssignmentPlan | None:
        return self.session.scalar(
            select(AssignmentPlan)
            .where(AssignmentPlan.user_id == user_id, AssignmentPlan.document_id == document_id)
            .order_by(AssignmentPlan.created_at.desc())
            .limit(1)
        )

    def latest_by_document(self, user_id: str, course_id: str) -> dict[str, AssignmentPlan]:
        """Newest plan per brief in a course, for the assignments listing."""
        rows = self.session.scalars(
            select(AssignmentPlan)
            .where(AssignmentPlan.user_id == user_id, AssignmentPlan.course_id == course_id)
            .order_by(AssignmentPlan.created_at.desc())
        )
        latest: dict[str, AssignmentPlan] = {}
        for plan in rows:
            latest.setdefault(plan.document_id, plan)
        return latest

    def get(self, user_id: str, plan_id: str) -> AssignmentPlan:
        plan = self.session.scalar(
            select(AssignmentPlan).where(
                AssignmentPlan.id == plan_id, AssignmentPlan.user_id == user_id
            )
        )
        if plan is None:
            raise NotFoundError(plan_id)
        return plan

    def create(self, user_id: str, **values: object) -> AssignmentPlan:
        plan = AssignmentPlan(user_id=user_id, **values)  # type: ignore[arg-type]
        self.session.add(plan)
        self.session.flush()
        return plan

    def set_step_approval(
        self, user_id: str, plan_id: str, step_index: int, approval: str
    ) -> AssignmentPlan:
        plan = self.get(user_id, plan_id)
        steps = [dict(step) for step in plan.steps]
        target = next((s for s in steps if int(s.get("index", -1)) == step_index), None)
        if target is None:
            raise NotFoundError(f"step {step_index}")
        if target.get("approval") == "not_required":
            # A grounded step has nothing to approve; refusing keeps the record
            # honest about which steps ever needed a decision.
            raise ValueError("That step is grounded in your material and needs no approval.")
        target["approval"] = approval
        plan.steps = steps
        plan.status = (
            "needs_approval" if any(s.get("approval") == "pending" for s in steps) else "ready"
        )
        self.session.flush()
        return plan


class DriveRepository:
    """Google Drive connections, linked folders and sign-ins in progress."""

    #: A sign-in the browser has not brought back within this is abandoned.
    FLOW_TTL = timedelta(minutes=15)

    def __init__(self, session: Session) -> None:
        self.session = session

    # --- the connection ------------------------------------------------------
    def connection(self, user_id: str) -> DriveConnection | None:
        return self.session.get(DriveConnection, user_id)

    def save_connection(
        self, user_id: str, *, account_email: str, scope: str, token_ciphertext: str
    ) -> DriveConnection:
        row = self.connection(user_id)
        if row is None:
            row = DriveConnection(user_id=user_id)
            self.session.add(row)
        row.account_email = account_email
        row.scope = scope
        row.token_ciphertext = token_ciphertext
        self.session.flush()
        return row

    def delete_connection(self, user_id: str) -> None:
        row = self.connection(user_id)
        if row is not None:
            self.session.delete(row)
        self.session.execute(delete(DriveLink).where(DriveLink.user_id == user_id))
        self.session.flush()

    # --- linked folders ------------------------------------------------------
    def links(self, user_id: str, course_id: str | None = None) -> list[DriveLink]:
        stmt = select(DriveLink).where(DriveLink.user_id == user_id)
        if course_id:
            stmt = stmt.where(DriveLink.course_id == course_id)
        return list(self.session.scalars(stmt.order_by(DriveLink.created_at)))

    def link(self, user_id: str, link_id: str) -> DriveLink:
        row = self.session.scalar(
            select(DriveLink).where(DriveLink.id == link_id, DriveLink.user_id == user_id)
        )
        if row is None:
            raise NotFoundError(link_id)
        return row

    def link_folder(
        self, user_id: str, course_id: str, *, folder_id: str, folder_name: str, recursive: bool
    ) -> DriveLink:
        row = self.session.scalar(
            select(DriveLink).where(
                DriveLink.user_id == user_id,
                DriveLink.course_id == course_id,
                DriveLink.folder_id == folder_id,
            )
        )
        if row is None:
            row = DriveLink(user_id=user_id, course_id=course_id, folder_id=folder_id)
            self.session.add(row)
        row.folder_name = folder_name
        row.recursive = recursive
        self.session.flush()
        return row

    def record_sync(self, row: DriveLink, summary: dict[str, object]) -> DriveLink:
        row.last_synced_at = datetime.now(UTC)
        row.last_summary = dict(summary)
        self.session.flush()
        return row

    def unlink(self, user_id: str, link_id: str) -> None:
        row = self.link(user_id, link_id)
        self.session.delete(row)
        self.session.flush()

    # --- sign-ins in progress ----------------------------------------------------
    def start_flow(self, *, state: str, user_id: str, verifier: str, redirect_uri: str) -> None:
        cutoff = datetime.now(UTC) - self.FLOW_TTL
        self.session.execute(delete(OAuthFlow).where(OAuthFlow.created_at < cutoff))
        self.session.add(
            OAuthFlow(state=state, user_id=user_id, verifier=verifier, redirect_uri=redirect_uri)
        )
        self.session.flush()

    def take_flow(self, state: str) -> OAuthFlow | None:
        """The flow for a state, removed so it can be used once; None if unknown or stale."""
        row = self.session.get(OAuthFlow, state)
        if row is None:
            return None
        self.session.delete(row)
        self.session.flush()
        created = row.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if created < datetime.now(UTC) - self.FLOW_TTL:
            return None
        return row

    # --- documents that came from Drive -------------------------------------------
    def documents_from_drive(self, user_id: str, course_id: str) -> dict[str, Document]:
        rows = self.session.scalars(
            select(Document).where(
                Document.user_id == user_id,
                Document.course_id == course_id,
                Document.source == "google_drive",
            )
        )
        return {row.source_ref: row for row in rows}


class LocalFolderRepository:
    """Folders on this machine linked to courses."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def links(self, user_id: str, course_id: str | None = None) -> list[LocalFolderLink]:
        stmt = select(LocalFolderLink).where(LocalFolderLink.user_id == user_id)
        if course_id:
            stmt = stmt.where(LocalFolderLink.course_id == course_id)
        return list(self.session.scalars(stmt.order_by(LocalFolderLink.created_at)))

    def link(self, user_id: str, link_id: str) -> LocalFolderLink:
        row = self.session.scalar(
            select(LocalFolderLink).where(
                LocalFolderLink.id == link_id, LocalFolderLink.user_id == user_id
            )
        )
        if row is None:
            raise NotFoundError(link_id)
        return row

    def link_folder(
        self,
        user_id: str,
        course_id: str,
        *,
        path: str,
        recursive: bool,
        read_media: bool,
        kind: str | None = None,
        folder_id: str | None = None,
    ) -> LocalFolderLink:
        row = self.session.scalar(
            select(LocalFolderLink).where(
                LocalFolderLink.user_id == user_id,
                LocalFolderLink.course_id == course_id,
                LocalFolderLink.path == path,
            )
        )
        if row is None:
            row = LocalFolderLink(user_id=user_id, course_id=course_id, path=path)
            self.session.add(row)
        row.recursive = recursive
        row.read_media = read_media
        row.kind = kind
        row.folder_id = folder_id
        self.session.flush()
        return row

    def record_scan(self, row: LocalFolderLink, summary: dict[str, object]) -> LocalFolderLink:
        row.last_scanned_at = datetime.now(UTC)
        row.last_summary = dict(summary)
        self.session.flush()
        return row

    def unlink(self, user_id: str, link_id: str) -> None:
        self.session.delete(self.link(user_id, link_id))
        self.session.flush()

    def documents_from_folder(self, user_id: str, course_id: str) -> dict[str, Document]:
        rows = self.session.scalars(
            select(Document).where(
                Document.user_id == user_id,
                Document.course_id == course_id,
                Document.source == "local_folder",
            )
        )
        return {row.source_ref: row for row in rows}

    def owns_path(self, user_id: str, path: str) -> bool:
        """Whether the path lies inside a folder this user linked."""
        from pathlib import Path

        target = Path(path)
        for link in self.links(user_id):
            root = Path(link.path)
            if target == root or root in target.parents:
                return True
        return False


class SlideGuideRepository:
    """Teaching slides written for a page. Ownership rides on the document."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: str, document_id: str, page_number: int) -> SlideGuide | None:
        return self.session.scalar(
            select(SlideGuide).where(
                SlideGuide.user_id == user_id,
                SlideGuide.document_id == document_id,
                SlideGuide.page_number == page_number,
            )
        )

    def list(self, user_id: str) -> list[SlideGuide]:
        return list(
            self.session.scalars(
                select(SlideGuide)
                .where(SlideGuide.user_id == user_id)
                .order_by(SlideGuide.document_id, SlideGuide.page_number)
            )
        )

    def pages_with_guides(self, user_id: str, document_id: str) -> list[int]:
        return list(
            self.session.scalars(
                select(SlideGuide.page_number)
                .where(SlideGuide.user_id == user_id, SlideGuide.document_id == document_id)
                .order_by(SlideGuide.page_number)
            )
        )

    def save(
        self, user_id: str, document_id: str, page_number: int, **values: object
    ) -> SlideGuide:
        """Insert, or replace the one already written for this page."""
        row = self.get(user_id, document_id, page_number)
        if row is None:
            row = SlideGuide(user_id=user_id, document_id=document_id, page_number=page_number)
            self.session.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        self.session.flush()
        return row


class TeamRunRepository:
    """Runs of several models working in a linked folder."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, **values: object) -> TeamRun:
        row = TeamRun(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def get(self, user_id: str, run_id: str) -> TeamRun:
        row = self.session.scalar(
            select(TeamRun).where(TeamRun.user_id == user_id, TeamRun.id == run_id)
        )
        if row is None:
            raise NotFoundError("run")
        return row

    def latest(self, user_id: str, workspace_id: str) -> TeamRun | None:
        return self.session.scalar(
            select(TeamRun)
            .where(TeamRun.user_id == user_id, TeamRun.workspace_id == workspace_id)
            .order_by(TeamRun.created_at.desc())
            .limit(1)
        )


class WorkspaceRepository:
    """Folders on this machine that are linked to be worked in."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, course_id: str | None = None) -> list[Workspace]:
        query = select(Workspace).where(Workspace.user_id == user_id)
        if course_id:
            query = query.where(Workspace.course_id == course_id)
        return list(self.session.scalars(query.order_by(Workspace.created_at)))

    def get(self, user_id: str, workspace_id: str) -> Workspace:
        row = self.session.scalar(
            select(Workspace).where(Workspace.user_id == user_id, Workspace.id == workspace_id)
        )
        if row is None:
            raise NotFoundError("linked folder")
        return row

    def link(
        self, user_id: str, course_id: str, *, path: str, name: str, folder_id: str | None
    ) -> Workspace:
        row = self.session.scalar(
            select(Workspace).where(
                Workspace.user_id == user_id,
                Workspace.course_id == course_id,
                Workspace.path == path,
            )
        )
        if row is None:
            row = Workspace(user_id=user_id, course_id=course_id, path=path)
            self.session.add(row)
        row.name = name[:200]
        row.folder_id = folder_id
        self.session.flush()
        return row

    def unlink(self, user_id: str, workspace_id: str) -> None:
        self.session.delete(self.get(user_id, workspace_id))
        self.session.flush()


class WritingSampleRepository:
    """The student's own writing, kept as examples of their style."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str) -> list[WritingSample]:
        return list(
            self.session.scalars(
                select(WritingSample)
                .where(WritingSample.user_id == user_id)
                .order_by(WritingSample.created_at)
            )
        )

    def add(self, user_id: str, *, filename: str, text: str, word_count: int) -> WritingSample:
        row = WritingSample(
            user_id=user_id, filename=filename[:512], text=text, word_count=word_count
        )
        self.session.add(row)
        self.session.flush()
        return row

    def delete(self, user_id: str, sample_id: str) -> None:
        row = self.session.scalar(
            select(WritingSample).where(
                WritingSample.user_id == user_id, WritingSample.id == sample_id
            )
        )
        if row is None:
            raise NotFoundError("That writing sample does not exist.")
        self.session.delete(row)
        self.session.flush()


class TranscriptRepository:
    """A lecture's class transcript. Ownership rides on the document."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: str, document_id: str) -> LectureTranscript | None:
        return self.session.scalar(
            select(LectureTranscript).where(
                LectureTranscript.user_id == user_id,
                LectureTranscript.document_id == document_id,
            )
        )

    def list(self, user_id: str) -> list[LectureTranscript]:
        return list(
            self.session.scalars(
                select(LectureTranscript)
                .where(LectureTranscript.user_id == user_id)
                .order_by(LectureTranscript.document_id)
            )
        )

    def documents_with_transcripts(self, user_id: str, document_ids: list[str]) -> set[str]:
        if not document_ids:
            return set()
        return set(
            self.session.scalars(
                select(LectureTranscript.document_id).where(
                    LectureTranscript.user_id == user_id,
                    LectureTranscript.document_id.in_(document_ids),
                )
            )
        )

    def save(
        self, user_id: str, document_id: str, *, filename: str, text: str
    ) -> LectureTranscript:
        row = self.get(user_id, document_id)
        if row is None:
            row = LectureTranscript(user_id=user_id, document_id=document_id)
            self.session.add(row)
        row.filename = filename[:512]
        row.text = text
        row.word_count = len(text.split())
        self.session.flush()
        return row

    def delete(self, user_id: str, document_id: str) -> None:
        row = self.get(user_id, document_id)
        if row is not None:
            self.session.delete(row)
            self.session.flush()


class SlideNoteRepository:
    """The student's own notes, one per slide."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: str, document_id: str, page_number: int) -> SlideNote | None:
        return self.session.scalar(
            select(SlideNote).where(
                SlideNote.user_id == user_id,
                SlideNote.document_id == document_id,
                SlideNote.page_number == page_number,
            )
        )

    def list(self, user_id: str, document_id: str | None = None) -> list[SlideNote]:
        query = select(SlideNote).where(SlideNote.user_id == user_id)
        if document_id:
            query = query.where(SlideNote.document_id == document_id)
        return list(
            self.session.scalars(query.order_by(SlideNote.document_id, SlideNote.page_number))
        )

    def save(self, user_id: str, document_id: str, page_number: int, text: str) -> SlideNote | None:
        """Keep the note, or remove it when it has been emptied."""
        row = self.get(user_id, document_id, page_number)
        if not text.strip():
            if row is not None:
                self.session.delete(row)
                self.session.flush()
            return None
        if row is None:
            row = SlideNote(user_id=user_id, document_id=document_id, page_number=page_number)
            self.session.add(row)
        row.text = text
        self.session.flush()
        return row


class ExamProfileRepository:
    """A course's exam profile: one row, replaced on each analysis."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: str, course_id: str) -> ExamProfile | None:
        return self.session.scalar(
            select(ExamProfile).where(
                ExamProfile.user_id == user_id, ExamProfile.course_id == course_id
            )
        )

    def list(self, user_id: str) -> list[ExamProfile]:
        return list(self.session.scalars(select(ExamProfile).where(ExamProfile.user_id == user_id)))

    def save(self, user_id: str, course_id: str, **values: object) -> ExamProfile:
        row = self.get(user_id, course_id)
        if row is None:
            row = ExamProfile(user_id=user_id, course_id=course_id)
            self.session.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        self.session.flush()
        return row

    def delete(self, user_id: str, course_id: str) -> None:
        row = self.get(user_id, course_id)
        if row is not None:
            self.session.delete(row)
            self.session.flush()


class FolderRepository:
    """Folders a student made inside a course."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, user_id: str, course_id: str) -> list[CourseFolder]:
        return list(
            self.session.scalars(
                select(CourseFolder)
                .where(CourseFolder.user_id == user_id, CourseFolder.course_id == course_id)
                .order_by(CourseFolder.section, CourseFolder.name)
            )
        )

    def get(self, user_id: str, folder_id: str) -> CourseFolder:
        row = self.session.scalar(
            select(CourseFolder).where(
                CourseFolder.id == folder_id, CourseFolder.user_id == user_id
            )
        )
        if row is None:
            raise NotFoundError("Folder not found.")
        return row

    def create(self, user_id: str, course_id: str, *, name: str, section: str) -> CourseFolder:
        row = CourseFolder(user_id=user_id, course_id=course_id, name=name, section=section)
        self.session.add(row)
        self.session.flush()
        return row

    def delete(self, user_id: str, folder_id: str) -> None:
        """Remove the folder. Its documents stay in the course, unfiled."""
        row = self.get(user_id, folder_id)
        for document in self.session.scalars(
            select(Document).where(Document.user_id == user_id, Document.folder_id == folder_id)
        ):
            document.folder_id = None
        self.session.delete(row)
        self.session.flush()

    def counts(self, user_id: str, course_id: str) -> dict[str, int]:
        rows = self.session.execute(
            select(Document.folder_id, func.count(Document.id))
            .where(
                Document.user_id == user_id,
                Document.course_id == course_id,
                Document.folder_id.is_not(None),
            )
            .group_by(Document.folder_id)
        )
        return {str(folder_id): int(count) for folder_id, count in rows}


class CouncilRepository:
    """Discussions between models about an assignment."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, **values: object) -> CouncilRun:
        row = CouncilRun(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def get(self, user_id: str, run_id: str) -> CouncilRun:
        row = self.session.scalar(
            select(CouncilRun).where(CouncilRun.id == run_id, CouncilRun.user_id == user_id)
        )
        if row is None:
            raise NotFoundError("Discussion not found.")
        return row

    def latest(self, user_id: str, document_id: str, kind: str) -> CouncilRun | None:
        return self.session.scalar(
            select(CouncilRun)
            .where(
                CouncilRun.user_id == user_id,
                CouncilRun.document_id == document_id,
                CouncilRun.kind == kind,
            )
            .order_by(CouncilRun.created_at.desc())
            .limit(1)
        )

    def latest_done(self, user_id: str, document_id: str, kind: str) -> CouncilRun | None:
        return self.session.scalar(
            select(CouncilRun)
            .where(
                CouncilRun.user_id == user_id,
                CouncilRun.document_id == document_id,
                CouncilRun.kind == kind,
                CouncilRun.status == "done",
            )
            .order_by(CouncilRun.created_at.desc())
            .limit(1)
        )

    def list(self, user_id: str) -> list[CouncilRun]:
        return list(
            self.session.scalars(
                select(CouncilRun)
                .where(CouncilRun.user_id == user_id)
                .order_by(CouncilRun.created_at)
            )
        )


class AssistantRepository:
    """The chat: an account's key, its projects, its conversations and their files."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # --- the key ---------------------------------------------------------
    def key(self, user_id: str) -> AssistantKey | None:
        return self.session.get(AssistantKey, user_id)

    def save_key(self, user_id: str, ciphertext: str, hint: str) -> AssistantKey:
        row = self.key(user_id)
        if row is None:
            row = AssistantKey(user_id=user_id, ciphertext=ciphertext, hint=hint)
            self.session.add(row)
        else:
            row.ciphertext = ciphertext
            row.hint = hint
        self.session.flush()
        return row

    def delete_key(self, user_id: str) -> None:
        row = self.key(user_id)
        if row is not None:
            self.session.delete(row)
            self.session.flush()

    # --- projects --------------------------------------------------------
    def projects(self, user_id: str) -> list[AssistantProject]:
        return list(
            self.session.scalars(
                select(AssistantProject)
                .where(AssistantProject.user_id == user_id)
                .order_by(AssistantProject.updated_at.desc())
            )
        )

    def project(self, user_id: str, project_id: str) -> AssistantProject:
        row = self.session.get(AssistantProject, project_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("project")
        return row

    def create_project(self, user_id: str, **values: object) -> AssistantProject:
        row = AssistantProject(user_id=user_id, **values)
        self.session.add(row)
        self.session.flush()
        return row

    def delete_project(self, user_id: str, project_id: str) -> list[AssistantAttachment]:
        """Remove a project and its files; its conversations stay, outside any project.

        Returns the files removed, so their bytes can be removed as well.
        """
        row = self.project(user_id, project_id)
        files = self.project_files(user_id, project_id)
        for attachment in files:
            self.session.delete(attachment)
        for thread in self.threads(
            user_id, project_id=project_id, limit=10_000, include_empty=True
        ):
            thread.project_id = None
        self.session.delete(row)
        self.session.flush()
        return files

    def project_files(self, user_id: str, project_id: str) -> list[AssistantAttachment]:
        return list(
            self.session.scalars(
                select(AssistantAttachment)
                .where(
                    AssistantAttachment.user_id == user_id,
                    AssistantAttachment.project_id == project_id,
                )
                .order_by(AssistantAttachment.created_at, AssistantAttachment.id)
            )
        )

    def project_counts(self, user_id: str) -> dict[str, dict[str, int]]:
        """Per project: how many conversations and files it holds."""
        counts: dict[str, dict[str, int]] = {}
        for project_id, total in self.session.execute(
            select(AssistantThread.project_id, func.count())
            .where(
                AssistantThread.user_id == user_id,
                AssistantThread.project_id.is_not(None),
                AssistantThread.message_count > 0,
            )
            .group_by(AssistantThread.project_id)
        ):
            counts.setdefault(project_id, {"threads": 0, "files": 0})["threads"] = total
        for project_id, total in self.session.execute(
            select(AssistantAttachment.project_id, func.count())
            .where(
                AssistantAttachment.user_id == user_id,
                AssistantAttachment.project_id.is_not(None),
            )
            .group_by(AssistantAttachment.project_id)
        ):
            counts.setdefault(project_id, {"threads": 0, "files": 0})["files"] = total
        return counts

    # --- conversations ---------------------------------------------------
    def threads(
        self,
        user_id: str,
        *,
        project_id: str | None = None,
        workspace_id: str | None = None,
        limit: int = 200,
        include_empty: bool = False,
        with_messages: bool = False,
    ) -> list[AssistantThread]:
        """An account's conversations, newest first.

        For a list: the conversations themselves are left unread unless asked
        for, and one that was opened but never written in is left out.
        """
        query = select(AssistantThread).where(AssistantThread.user_id == user_id)
        # A conversation in a linked folder belongs to that folder's page, not
        # to the general list of chats.
        if workspace_id is not None:
            query = query.where(AssistantThread.workspace_id == workspace_id)
        else:
            query = query.where(AssistantThread.workspace_id.is_(None))
        if project_id is not None:
            query = query.where(AssistantThread.project_id == project_id)
        if not include_empty:
            query = query.where(AssistantThread.message_count > 0)
        if not with_messages:
            query = query.options(defer(AssistantThread.messages))
        return list(
            self.session.scalars(query.order_by(AssistantThread.updated_at.desc()).limit(limit))
        )

    def thread(self, user_id: str, thread_id: str) -> AssistantThread:
        row = self.session.get(AssistantThread, thread_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("conversation")
        return row

    def create_thread(
        self,
        user_id: str,
        *,
        model: str = "",
        project_id: str | None = None,
        workspace_id: str | None = None,
    ) -> AssistantThread:
        row = AssistantThread(
            user_id=user_id,
            model=model,
            project_id=project_id,
            workspace_id=workspace_id,
            messages=[],
            usage={},
        )
        self.session.add(row)
        self.session.flush()
        return row

    def delete_thread(self, user_id: str, thread_id: str) -> list[AssistantAttachment]:
        """Remove a conversation; returns its attachments so their bytes can go too."""
        row = self.thread(user_id, thread_id)
        attached = self.attachments(user_id, thread_id)
        for attachment in attached:
            self.session.delete(attachment)
        self.session.delete(row)
        self.session.flush()
        return attached

    # --- attachments -----------------------------------------------------
    def attachments(self, user_id: str, thread_id: str) -> list[AssistantAttachment]:
        return list(
            self.session.scalars(
                select(AssistantAttachment)
                .where(
                    AssistantAttachment.user_id == user_id,
                    AssistantAttachment.thread_id == thread_id,
                )
                .order_by(AssistantAttachment.created_at, AssistantAttachment.id)
            )
        )

    def attachment(self, user_id: str, attachment_id: str) -> AssistantAttachment:
        row = self.session.get(AssistantAttachment, attachment_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("attachment")
        return row

    def add_attachment(self, **values: object) -> AssistantAttachment:
        row = AssistantAttachment(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def delete_attachment(self, user_id: str, attachment_id: str) -> AssistantAttachment:
        row = self.attachment(user_id, attachment_id)
        self.session.delete(row)
        self.session.flush()
        return row

    # --- connectors and plugins --------------------------------------------
    def connectors(self, user_id: str, *, enabled_only: bool = False) -> list[AssistantConnector]:
        query = select(AssistantConnector).where(AssistantConnector.user_id == user_id)
        if enabled_only:
            query = query.where(AssistantConnector.enabled.is_(True))
        # By name: the order they are sent in must not change between requests.
        return list(self.session.scalars(query.order_by(AssistantConnector.name)))

    def connector(self, user_id: str, connector_id: str) -> AssistantConnector:
        row = self.session.get(AssistantConnector, connector_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("connector")
        return row

    def connector_by_state(self, state: str) -> AssistantConnector | None:
        """The connector a returning sign-in belongs to. Whose it is comes from the row."""
        if not state:
            return None
        return self.session.scalars(
            select(AssistantConnector).where(AssistantConnector.oauth_state == state)
        ).first()

    def add_connector(self, **values: object) -> AssistantConnector:
        row = AssistantConnector(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def delete_connector(self, user_id: str, connector_id: str) -> None:
        self.session.delete(self.connector(user_id, connector_id))
        self.session.flush()

    def plugins(self, user_id: str, *, enabled_only: bool = False) -> list[AssistantPlugin]:
        query = select(AssistantPlugin).where(AssistantPlugin.user_id == user_id)
        if enabled_only:
            query = query.where(AssistantPlugin.enabled.is_(True))
        return list(self.session.scalars(query.order_by(AssistantPlugin.name, AssistantPlugin.id)))

    def plugin(self, user_id: str, plugin_id: str) -> AssistantPlugin:
        row = self.session.get(AssistantPlugin, plugin_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("plugin")
        return row

    def add_plugin(self, **values: object) -> AssistantPlugin:
        row = AssistantPlugin(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def delete_plugin(self, user_id: str, plugin_id: str) -> None:
        """Remove a plugin, and the connectors that came with it."""
        row = self.plugin(user_id, plugin_id)
        for connector in self.connectors(user_id):
            if connector.plugin_id == row.id:
                self.session.delete(connector)
        self.session.delete(row)
        self.session.flush()
