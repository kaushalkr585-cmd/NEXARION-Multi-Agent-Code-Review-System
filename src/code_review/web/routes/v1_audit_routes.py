"""Versioned v1 REST and SSE endpoints for automated repository engineering audits."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from code_review.audit.orchestrator import (
    ensure_audit_tables,
    get_audit_job_manager,
    serialize_audit_job,
)
from code_review.db.database import get_db, get_session_factory
from code_review.db.models import RepositoryAuditEventRecord, RepositoryAuditJobRecord, UserRecord
from code_review.github.auth_resolver import resolve_user_github_context
from code_review.web.auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["Repository Audits v1"])


class TriggerAuditRequest(BaseModel):
    branch: str = Field(default="main", min_length=1, max_length=255)
    target_url: str | None = Field(default=None, max_length=512)
    run_build: bool = True
    run_lighthouse: bool = True
    check_online_osv: bool = True
    form_factor: Literal["desktop", "mobile"] = "desktop"
    use_archive_snapshot: bool = True


@router.post("/repositories/{owner}/{repo}/audit", status_code=status.HTTP_202_ACCEPTED)
def start_repository_audit(
    owner: str,
    repo: str,
    payload: TriggerAuditRequest | None = None,
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Create and enqueue a durable background multi-agent audit job for a GitHub repository."""
    ensure_audit_tables()
    body = payload or TriggerAuditRequest()
    resolved = resolve_user_github_context(db, user)
    if resolved.connection_status in ("expired", "revoked"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "GITHUB_AUTH_EXPIRED",
                "message": "Your GitHub authorization has expired or was revoked. Please reconnect GitHub.",
            },
        )

    mgr = get_audit_job_manager()
    job = mgr.create_job(
        db,
        user_id=user.id,
        owner=owner.strip(),
        repo=repo.strip(),
        branch=body.branch.strip() or "main",
        target_url=body.target_url.strip() if body.target_url else None,
        options={
            "run_build": body.run_build,
            "run_lighthouse": body.run_lighthouse,
            "check_online_osv": body.check_online_osv,
            "form_factor": body.form_factor,
            "use_archive_snapshot": body.use_archive_snapshot,
        },
    )
    mgr.dispatch_background(job.id)
    return {
        "audit_id": job.id,
        "job": serialize_audit_job(job),
    }


@router.get("/audits")
def list_audits(
    repository: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """List audit jobs belonging to the authenticated user."""
    ensure_audit_tables()
    mgr = get_audit_job_manager()
    jobs = mgr.list_jobs(db, user_id=user.id, repository=repository, limit=limit)
    return {"items": [serialize_audit_job(j) for j in jobs]}


@router.get("/audits/{audit_id}")
@router.get("/audits/{audit_id}/status")
def get_audit_status(
    audit_id: str,
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Return current lifecycle status, progress, and stage breakdown for an audit job."""
    ensure_audit_tables()
    mgr = get_audit_job_manager()
    job = mgr.get_job(db, audit_id, user_id=user.id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit job not found")
    return {"audit_id": job.id, "job": serialize_audit_job(job)}


@router.get("/audits/{audit_id}/report")
def get_audit_report(
    audit_id: str,
    format: Literal["json", "markdown"] = Query(default="json"),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> Any:
    """Return the complete Pydantic-validated AuditReport JSON or Markdown report."""
    ensure_audit_tables()
    mgr = get_audit_job_manager()
    job = mgr.get_job(db, audit_id, user_id=user.id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit job not found")

    if format == "markdown":
        md = job.summary_markdown or f"# Audit `{job.id}` ({job.status})\n\nReport not generated yet."
        return Response(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="nexarion-audit-{job.owner}-{job.repo}.md"'
            },
        )

    return {
        "audit_id": job.id,
        "status": job.status,
        "job": serialize_audit_job(job, include_report=True),
    }


@router.get("/audits/{audit_id}/logs")
def get_audit_logs(
    audit_id: str,
    after_seq: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Return ordered audit execution event logs."""
    ensure_audit_tables()
    mgr = get_audit_job_manager()
    job = mgr.get_job(db, audit_id, user_id=user.id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit job not found")

    events = (
        db.query(RepositoryAuditEventRecord)
        .filter(
            RepositoryAuditEventRecord.job_id == audit_id,
            RepositoryAuditEventRecord.seq > after_seq,
        )
        .order_by(RepositoryAuditEventRecord.seq.asc())
        .all()
    )
    return {
        "audit_id": audit_id,
        "status": job.status,
        "logs": [
            {
                "seq": ev.seq,
                "event_type": ev.event_type,
                "level": ev.level,
                "message": ev.message,
                "payload": ev.payload_json or {},
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in events
        ],
    }


@router.post("/audits/{audit_id}/cancel")
def cancel_audit(
    audit_id: str,
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Request cancellation of a running or pending audit job."""
    ensure_audit_tables()
    mgr = get_audit_job_manager()
    job = mgr.cancel_job(db, audit_id, user_id=user.id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit job not found")
    return {"audit_id": job.id, "job": serialize_audit_job(job)}


@router.get("/audits/{audit_id}/events")
async def stream_audit_events(
    audit_id: str,
    request: Request,
    after_seq: int = Query(default=0, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    user: UserRecord = Depends(get_current_user),
) -> StreamingResponse:
    """Stream real-time Server-Sent Events for a running audit job."""
    ensure_audit_tables()
    session_factory = get_session_factory()
    start_seq = after_seq
    if start_seq == 0 and last_event_id and last_event_id.isdigit():
        start_seq = int(last_event_id)

    with session_factory() as db:
        mgr = get_audit_job_manager()
        job = mgr.get_job(db, audit_id, user_id=user.id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit job not found")

    async def event_stream():
        cursor = start_seq
        last_hb = time.monotonic()
        heartbeat_interval = 4.0

        while True:
            if await request.is_disconnected():
                break

            with session_factory() as db:
                events = (
                    db.query(RepositoryAuditEventRecord)
                    .filter(
                        RepositoryAuditEventRecord.job_id == audit_id,
                        RepositoryAuditEventRecord.seq > cursor,
                    )
                    .order_by(RepositoryAuditEventRecord.seq.asc())
                    .all()
                )
                row = (
                    db.query(RepositoryAuditJobRecord)
                    .filter(RepositoryAuditJobRecord.id == audit_id)
                    .first()
                )
                terminal_status = row.status if row else "FAILED"
                job_snap = serialize_audit_job(row) if row else None

            if events:
                for ev in events:
                    cursor = ev.seq
                    payload = {
                        "seq": ev.seq,
                        "event_type": ev.event_type,
                        "level": ev.level,
                        "message": ev.message,
                        **(ev.payload_json or {}),
                    }
                    yield (
                        f"id: {ev.seq}\n"
                        f"event: {ev.event_type}\n"
                        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    )
                last_hb = time.monotonic()

            if terminal_status in ("COMPLETED", "PARTIAL", "FAILED", "CANCELLED"):
                yield (
                    f"event: snapshot\n"
                    f"data: {json.dumps({'job': job_snap, 'last_seq': cursor}, ensure_ascii=False)}\n\n"
                )
                break

            now = time.monotonic()
            if now - last_hb >= heartbeat_interval:
                last_hb = now
                yield ": keep-alive\n\n"
                yield (
                    f"event: heartbeat\n"
                    f"data: {json.dumps({'audit_id': audit_id, 'status': terminal_status, 'last_seq': cursor})}\n\n"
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
