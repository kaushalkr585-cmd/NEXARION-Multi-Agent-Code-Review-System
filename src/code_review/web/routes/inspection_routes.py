"""Durable background repository inspection job REST and SSE reconnection routes."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from code_review.config import get_settings
from code_review.db.database import get_db, get_session_factory
from code_review.db.models import (
    ConversationRecord,
    MessageRecord,
    RepositoryInspectionEventRecord,
    RepositoryInspectionJobRecord,
    UserRecord,
)
from code_review.github.auth_resolver import resolve_user_github_context
from code_review.github.chat_orchestrator import _match_repositories_to_prompt
from code_review.github.inspection_jobs import (
    ensure_inspection_tables,
    get_inspection_job_manager,
    serialize_job,
)
from code_review.github.mode_router import ChatModeResolver, extract_explicit_repo_slug
from code_review.github.service import GitHubApiError, GitHubService
from code_review.web.auth import get_current_user_optional

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/inspections", tags=["Repository Inspections"])


class CreateInspectionJobRequest(BaseModel):
    conversation_id: str
    repository: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=120)
    repo: str | None = Field(default=None, max_length=120)
    branch: str | None = Field(default=None, max_length=255)
    prompt: str = Field(default="Inspect repository", max_length=12000)
    mode: str = Field(default="normal")
    provider: str | None = Field(default=None, max_length=50)
    model: str | None = Field(default=None, max_length=120)
    message_id: str | None = Field(default=None, max_length=64)


def _check_conversation_access(
    db: Session,
    conversation_id: str,
    user: UserRecord | None,
) -> ConversationRecord:
    q = db.query(ConversationRecord).filter(ConversationRecord.id == conversation_id)
    if user is not None:
        q = q.filter((ConversationRecord.user_id == user.id) | (ConversationRecord.user_id.is_(None)))
    else:
        q = q.filter(ConversationRecord.user_id.is_(None))
    conv = q.first()
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
def create_inspection_job(
    payload: CreateInspectionJobRequest,
    db: Session = Depends(get_db),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    ensure_inspection_tables()
    conv = _check_conversation_access(db, payload.conversation_id, user)
    resolved_mode = ChatModeResolver.resolve(mode=payload.mode)
    settings = get_settings()

    owner = (payload.owner or "").strip()
    repo = (payload.repo or "").strip()
    slug = payload.repository or extract_explicit_repo_slug(payload.prompt)
    if slug and "/" in slug and not (owner and repo):
        owner, repo = slug.split("/", 1)
        owner = owner.strip()
        repo = repo.strip()

    auth = resolve_user_github_context(db, user)
    if not (owner and repo) and auth.connected:
        from code_review.github.access_guard import GitHubAccessGuard, grant_scope

        grant = GitHubAccessGuard.authorize_chat_turn(
            db=db,
            user=user,
            conversation_id=conv.id,
            mode=resolved_mode,
            intent="github_repo_inspection",
            is_github_intent=True,
            allow_tools=True,
            allowed_tools={"get_user_repositories", "get_repository_details"},
            explicit_repo=None,
            auth_connected=auth.connected,
            auth_status=auth.connection_status,
            operation="resolve_inspection_repository",
            reason="Resolve target repo for inspection job",
        )
        if grant:
            with grant_scope(grant):
                svc = GitHubService(auth.token, cache_scope=auth.cache_scope, access_grant=grant, bound_user=user, db=db)
                try:
                    repos = svc.list_repositories(limit=100)
                    matched, _ = _match_repositories_to_prompt(payload.prompt, repos)
                    if matched:
                        full = matched["full_name"]
                        owner, repo = full.split("/", 1)
                except GitHubApiError as exc:
                    raise HTTPException(status_code=502, detail=str(exc)) from exc

    if not (owner and repo):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not identify target repository owner/repo.",
        )

    mgr = get_inspection_job_manager()
    message_id = payload.message_id
    if not message_id:
        placeholder = MessageRecord(
            conversation_id=conv.id,
            role="assistant",
            content=f"# Repository Inspection: {owner}/{repo}\n\nStarting durable repository inspection...",
        )
        db.add(placeholder)
        db.commit()
        db.refresh(placeholder)
        message_id = placeholder.id

    active_provider = (payload.provider or settings.llm_provider or "nvidia").lower().strip()
    active_model = payload.model or (
        settings.nvidia_model if active_provider in ("nvidia", "llm") else settings.ollama_model
    )

    job, deduplicated = mgr.create_or_reuse_job(
        db,
        conversation_id=conv.id,
        user_id=user.id if user else None,
        owner=owner,
        repo=repo,
        branch=payload.branch or "main",
        prompt=payload.prompt,
        provider=active_provider,
        model_name=active_model,
        chat_mode=resolved_mode,
        persist_repo_context=(resolved_mode == "github"),
        message_id=message_id,
    )
    if not deduplicated:
        mgr.dispatch_background(job.id)
    return {"job": serialize_job(job), "deduplicated": deduplicated}


@router.get("/jobs/{job_id}")
def get_inspection_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    ensure_inspection_tables()
    mgr = get_inspection_job_manager()
    job = mgr.get_job(db, job_id, user_id=user.id if user else None)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inspection job not found")
    return {"job": serialize_job(job, include_heavy=True)}


@router.get("/conversations/{conversation_id}/jobs")
def list_conversation_inspection_jobs(
    conversation_id: str,
    db: Session = Depends(get_db),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    ensure_inspection_tables()
    _check_conversation_access(db, conversation_id, user)
    mgr = get_inspection_job_manager()
    jobs = mgr.list_conversation_jobs(db, conversation_id, user_id=user.id if user else None)
    return {"jobs": [serialize_job(j, include_heavy=False) for j in jobs]}


@router.post("/jobs/{job_id}/resume")
def resume_inspection_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    ensure_inspection_tables()
    mgr = get_inspection_job_manager()
    job = mgr.prepare_resume_or_retry(db, job_id, user_id=user.id if user else None, retry_failed_only=False)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inspection job not found")
    mgr.dispatch_background(job.id, retry_failed_only=False)
    return {"job": serialize_job(job)}


@router.post("/jobs/{job_id}/retry-failed")
def retry_failed_inspection_stage(
    job_id: str,
    db: Session = Depends(get_db),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    ensure_inspection_tables()
    mgr = get_inspection_job_manager()
    job = mgr.prepare_resume_or_retry(db, job_id, user_id=user.id if user else None, retry_failed_only=True)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inspection job not found")
    mgr.dispatch_background(job.id, retry_failed_only=True)
    return {"job": serialize_job(job)}


@router.post("/jobs/{job_id}/cancel")
def cancel_inspection_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    ensure_inspection_tables()
    mgr = get_inspection_job_manager()
    job = mgr.cancel_job(db, job_id, user_id=user.id if user else None)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inspection job not found")
    return {"job": serialize_job(job)}


@router.get("/jobs/{job_id}/events")
async def stream_inspection_job_events(
    job_id: str,
    request: Request,
    after_seq: int = Query(default=0, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    user: UserRecord | None = Depends(get_current_user_optional),
) -> StreamingResponse:
    ensure_inspection_tables()
    session_factory = get_session_factory()
    start_seq = after_seq
    if start_seq == 0 and last_event_id and last_event_id.isdigit():
        start_seq = int(last_event_id)

    with session_factory() as db:
        mgr = get_inspection_job_manager()
        job = mgr.get_job(db, job_id, user_id=user.id if user else None)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inspection job not found")

    async def event_stream():
        cursor = start_seq
        last_hb = time.monotonic()
        heartbeat_interval = 4.0

        while True:
            if await request.is_disconnected():
                # Closing the SSE stream MUST NOT cancel the underlying background inspection job!
                break

            with session_factory() as db:
                events = (
                    db.query(RepositoryInspectionEventRecord)
                    .filter(
                        RepositoryInspectionEventRecord.job_id == job_id,
                        RepositoryInspectionEventRecord.seq > cursor,
                    )
                    .order_by(RepositoryInspectionEventRecord.seq.asc())
                    .all()
                )
                job_row = (
                    db.query(RepositoryInspectionJobRecord)
                    .filter(RepositoryInspectionJobRecord.id == job_id)
                    .first()
                )
                terminal_status = job_row.status if job_row else "FAILED"
                job_snapshot = serialize_job(job_row) if job_row else None

            if events:
                for ev in events:
                    cursor = ev.seq
                    yield (
                        f"id: {ev.seq}\n"
                        f"event: {ev.event_type}\n"
                        f"data: {json.dumps(ev.payload_json, ensure_ascii=False)}\n\n"
                    )
                last_hb = time.monotonic()

            if terminal_status in ("COMPLETED", "PARTIAL", "FAILED", "CANCELLED"):
                # One final query pass in case an event committed concurrently right before terminal status check
                yield (
                    f"event: snapshot\n"
                    f"data: {json.dumps({'job': job_snapshot, 'last_seq': cursor}, ensure_ascii=False)}\n\n"
                )
                break

            now = time.monotonic()
            if now - last_hb >= heartbeat_interval:
                last_hb = now
                yield ": keep-alive\n\n"
                yield (
                    f"event: heartbeat\n"
                    f"data: {json.dumps({'job_id': job_id, 'status': terminal_status, 'last_seq': cursor})}\n\n"
                )

            await asyncio.sleep(0.35)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
