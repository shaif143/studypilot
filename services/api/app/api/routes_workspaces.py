"""Folders on this Mac that Claude works in, where they are.

Linking one stores its path and nothing else: no file is copied, indexed or
opened, so a folder of four hundred recordings is linked as fast as an empty
one. A conversation started in it is given tools to look, read, search,
unpack and write there (see ``assistant.folder``). Desktop only: a hosted
deployment has no file system of the user's to read.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import ContextDep, SessionDep, UserDep, require_token
from app.api.schemas import (
    AssistantThreadSummaryOut,
    WorkspaceIn,
    WorkspaceOut,
    WorkspacesOut,
)
from app.assistant import service
from app.assistant.folder import OUTPUT_DIR, Folder
from app.ingestion import local_folders
from app.storage.models import Workspace
from app.storage.repositories import (
    AssistantRepository,
    CourseRepository,
    FolderRepository,
    NotFoundError,
    WorkspaceRepository,
)

router = APIRouter(
    prefix="/api/workspaces", tags=["workspaces"], dependencies=[Depends(require_token)]
)


def _require_desktop(context: ContextDep) -> None:
    if context.settings.is_hosted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A folder on your computer can only be linked in the Mac app: a website "
            "cannot read your files. Upload the files instead.",
        )


def _out(row: Workspace, session: SessionDep) -> WorkspaceOut:
    folder = Folder(row.path)
    stats = folder.stats()
    threads = AssistantRepository(session).threads(row.user_id, workspace_id=row.id, limit=30)
    return WorkspaceOut(
        id=row.id,
        course_id=row.course_id,
        folder_id=row.folder_id,
        path=row.path,
        name=row.name or folder.root.name,
        exists=folder.exists,
        file_count=stats.files,
        total_bytes=stats.bytes,
        kinds=stats.kinds,
        truncated=stats.truncated,
        output_folder=OUTPUT_DIR,
        threads=[AssistantThreadSummaryOut(**service.describe_summary(t)) for t in threads],
    )


@router.get("", response_model=WorkspacesOut)
def list_workspaces(
    context: ContextDep, user: UserDep, session: SessionDep, course_id: str | None = None
) -> WorkspacesOut:
    """The folders linked to be worked in, each counted quickly: names and sizes only."""
    if context.settings.is_hosted:
        return WorkspacesOut(available=False)
    rows = WorkspaceRepository(session).list(user.id, course_id)
    return WorkspacesOut(available=True, workspaces=[_out(row, session) for row in rows])


@router.post("", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
def link_workspace(
    body: WorkspaceIn, context: ContextDep, user: UserDep, session: SessionDep
) -> WorkspaceOut:
    """Link a folder to a course. Returns at once: nothing in it is read."""
    _require_desktop(context)
    CourseRepository(session).get(user.id, body.course_id)  # ownership
    try:
        resolved = local_folders.resolve_folder(body.path)
    except local_folders.FolderError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    folder_id: str | None = None
    if body.folder_id:
        try:
            folder = FolderRepository(session).get(user.id, body.folder_id)
        except NotFoundError:
            folder = None
        if folder is not None and folder.course_id == body.course_id:
            folder_id = folder.id
    row = WorkspaceRepository(session).link(
        user.id, body.course_id, path=str(resolved), name=resolved.name, folder_id=folder_id
    )
    return _out(row, session)


@router.get("/{workspace_id}", response_model=WorkspaceOut)
def get_workspace(
    workspace_id: str, context: ContextDep, user: UserDep, session: SessionDep
) -> WorkspaceOut:
    _require_desktop(context)
    return _out(WorkspaceRepository(session).get(user.id, workspace_id), session)


@router.delete("/{workspace_id}", response_model=WorkspacesOut)
def unlink_workspace(
    workspace_id: str, context: ContextDep, user: UserDep, session: SessionDep
) -> WorkspacesOut:
    """Stop working in a folder. Nothing on disk is touched, and its conversations are kept."""
    _require_desktop(context)
    repo = WorkspaceRepository(session)
    row = repo.get(user.id, workspace_id)
    course_id = row.course_id
    repo.unlink(user.id, workspace_id)
    rows = repo.list(user.id, course_id)
    return WorkspacesOut(available=True, workspaces=[_out(item, session) for item in rows])
