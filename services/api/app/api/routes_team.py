"""Several models doing an assignment in a linked folder.

One run per folder at a time. It is started with what the student wants, and
it comes back to the student twice: with the questions the models have before
they begin, and for permission to run the code they wrote. Both are answered
here, and each answer carries the run on from where it stopped.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import ContextDep, SessionDep, UserDep, UsersDep, require_token
from app.api.schemas import (
    CouncilSeatOut,
    TeamAnswersRequest,
    TeamRunDecision,
    TeamRunOut,
    TeamStartRequest,
    TeamStateOut,
)
from app.assistant.folder import OUTPUT_DIR
from app.council import runner, team
from app.council import service as council
from app.storage.models import TeamRun
from app.storage.repositories import TeamRunRepository, WorkspaceRepository

router = APIRouter(prefix="/api/workspaces", tags=["team"], dependencies=[Depends(require_token)])


def _run_out(run: TeamRun | None) -> TeamRunOut | None:
    if run is None:
        return None
    out = TeamRunOut.model_validate(run)
    out.pack_files = [str(item.get("title", "")) for item in run.pack]
    # A run left "running" by a backend that was quit mid-way is not running.
    if out.status in team.ACTIVE and not team.is_running(run.id):
        out.status = "cancelled"
        out.phase_detail = "The app was closed while this was running. Start it again."
    return out


def _state(
    context: ContextDep,
    user_id: str,
    workspace_id: str,
    users: UsersDep,
    session: SessionDep,
    *,
    allow_cloud: bool,
) -> TeamStateOut:
    seats = council.describe_seats(
        context.settings, users.settings(user_id), allow_cloud=allow_cloud
    )
    run = TeamRunRepository(session).latest(user_id, workspace_id)
    return TeamStateOut(
        seats=[
            CouncilSeatOut(**{k: v for k, v in seat.items() if k != "provider"}) for seat in seats
        ],
        run=_run_out(run),
        can_run_code=runner.available() and not context.settings.is_hosted,
        output_folder=OUTPUT_DIR,
    )


def _workspace(context: ContextDep, user_id: str, workspace_id: str, session: SessionDep):
    if context.settings.is_hosted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Working in a folder on your computer is possible only in the Mac app.",
        )
    return WorkspaceRepository(session).get(user_id, workspace_id)


def _waiting(run: TeamRun | None, expected: str) -> TeamRun:
    if run is None or run.status != expected or team.is_running(run.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="There is nothing waiting for that answer.",
        )
    return run


@router.get("/{workspace_id}/team", response_model=TeamStateOut)
def team_state(
    workspace_id: str,
    context: ContextDep,
    user: UserDep,
    users: UsersDep,
    session: SessionDep,
    allow_cloud: bool = False,
) -> TeamStateOut:
    """Who can take part, and the latest run in this folder with everything it has done."""
    _workspace(context, user.id, workspace_id, session)
    return _state(context, user.id, workspace_id, users, session, allow_cloud=allow_cloud)


@router.post(
    "/{workspace_id}/team", response_model=TeamStateOut, status_code=status.HTTP_202_ACCEPTED
)
def start_team(
    workspace_id: str,
    payload: TeamStartRequest,
    context: ContextDep,
    user: UserDep,
    users: UsersDep,
    session: SessionDep,
) -> TeamStateOut:
    """Start the models on this folder. Returns at once; the run is read from ``/team``."""
    workspace = _workspace(context, user.id, workspace_id, session)
    user_settings = users.settings(user.id)
    if user_settings.assignment_policy == "off":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assignment help is switched off in Settings.",
        )
    runs = TeamRunRepository(session)
    current = runs.latest(user.id, workspace_id)
    if current is not None and team.is_running(current.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The models are already working in this folder. Stop them first to start again.",
        )
    seats = council.describe_seats(context.settings, user_settings, allow_cloud=payload.allow_cloud)
    ready = council.members_from(seats, list(payload.members))
    if len(ready) < 2:
        not_ready = "; ".join(
            f"{seat['name']}: {seat['detail']}" for seat in seats if not seat["ready"]
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Checking each other's work needs at least two models, and "
                f"{'only ' + ready[0].name + ' is' if ready else 'none is'} ready. {not_ready}"
            ),
        )
    run = runs.create(
        user_id=user.id,
        course_id=workspace.course_id,
        workspace_id=workspace.id,
        status="queued",
        stage="explore",
        phase_detail="Starting.",
        instructions=payload.instructions.strip(),
        allow_cloud=payload.allow_cloud,
        member_keys=list(payload.members),
        answers={},
        plan={},
        work={},
        pending_run={},
        run_policy={},
    )
    session.commit()  # the job's own session must see the row
    team.start(context, run_id=run.id, user_id=user.id)
    return _state(context, user.id, workspace_id, users, session, allow_cloud=payload.allow_cloud)


@router.post("/{workspace_id}/team/answers", response_model=TeamStateOut)
def answer_questions(
    workspace_id: str,
    payload: TeamAnswersRequest,
    context: ContextDep,
    user: UserDep,
    users: UsersDep,
    session: SessionDep,
) -> TeamStateOut:
    """Answer what the models asked, and let them begin.

    A question left without an answer is not held against the student: the
    models are told it was not answered and to state what they assume.
    """
    _workspace(context, user.id, workspace_id, session)
    run = _waiting(TeamRunRepository(session).latest(user.id, workspace_id), "waiting_answers")
    known = {str(question["id"]) for question in run.questions}
    answers = {
        key: " ".join(value.split())[:2000]
        for key, value in payload.answers.items()
        if key in known and value.strip()
    }
    # Marked as answered even when every box was left empty, so it does not ask again.
    run.answers = {**answers, "_answered": "yes"}
    run.status = "queued"
    session.commit()
    team.start(context, run_id=run.id, user_id=user.id)
    return _state(context, user.id, workspace_id, users, session, allow_cloud=run.allow_cloud)


@router.post("/{workspace_id}/team/run", response_model=TeamStateOut)
def decide_run(
    workspace_id: str,
    payload: TeamRunDecision,
    context: ContextDep,
    user: UserDep,
    users: UsersDep,
    session: SessionDep,
) -> TeamStateOut:
    """Allow or refuse the command the models want to run on this Mac.

    Allowed, it runs in a sandbox: no network unless that is turned on here,
    and able to write only in the output folder. Refused, the run ends with
    the code written and not run, and says so.
    """
    _workspace(context, user.id, workspace_id, session)
    run = _waiting(TeamRunRepository(session).latest(user.id, workspace_id), "waiting_approval")
    if not payload.allow:
        run.pending_run = {}
        run.stage = "done"
        run.status = "done"
        run.phase_detail = ""
        run.warnings = [
            *run.warnings,
            "The code was written but not run: you did not allow it. Nothing in it has "
            "been checked by running.",
        ]
        session.commit()
        return _state(context, user.id, workspace_id, users, session, allow_cloud=run.allow_cloud)
    interpreter = ""
    if payload.interpreter.strip():
        try:
            interpreter = runner.check_interpreter(payload.interpreter)
        except runner.RunRefusedError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    run.run_policy = {
        "network": payload.network,
        "timeout": int(payload.timeout_minutes * 60),
        "interpreter": interpreter,
        "remember": payload.remember,
    }
    run.stage = "run"
    run.status = "queued"
    session.commit()
    team.start(context, run_id=run.id, user_id=user.id)
    return _state(context, user.id, workspace_id, users, session, allow_cloud=run.allow_cloud)


@router.delete("/{workspace_id}/team", response_model=TeamStateOut)
def stop_team(
    workspace_id: str,
    context: ContextDep,
    user: UserDep,
    users: UsersDep,
    session: SessionDep,
) -> TeamStateOut:
    """Stop the run, a program it is running included. What was done is kept."""
    _workspace(context, user.id, workspace_id, session)
    run = TeamRunRepository(session).latest(user.id, workspace_id)
    if run is not None:
        if team.is_running(run.id):
            team.stop(run.id)
        elif run.status in team.WAITING:
            run.status = "cancelled"
            run.pending_run = {}
            run.phase_detail = "Stopped. What had been done is kept below."
            session.commit()
    allow = bool(run.allow_cloud) if run is not None else False
    return _state(context, user.id, workspace_id, users, session, allow_cloud=allow)
