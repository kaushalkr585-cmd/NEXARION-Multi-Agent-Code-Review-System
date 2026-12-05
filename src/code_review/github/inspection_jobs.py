"""Durable, checkpointed background repository inspection job runner and sectioned report generator."""

from __future__ import annotations

import contextvars
import copy
import hashlib
import json
import logging
import random
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from code_review.config import get_settings
from code_review.db.database import get_engine, get_session_factory
from code_review.db.models import (
    Base,
    ConversationRecord,
    ConversationRepositoryContextRecord,
    MessageRecord,
    RepositoryInspectionEventRecord,
    RepositoryInspectionJobRecord,
    UserRecord,
)
from code_review.github.access_guard import GitHubAccessGuard, grant_scope
from code_review.github.auth_resolver import ResolvedGitHubAuth, resolve_user_github_context
from code_review.github.chat_orchestrator import SYNTHESIS_SYSTEM_PROMPT
from code_review.github.discovery import classify_file_layer, detect_technologies, summarize_repository_discovery
from code_review.github.explorer import RepositoryExplorer
from code_review.github.mode_router import ALL_GITHUB_TOOLS, REPO_INSPECTION_SCOPED_TOOLS
from code_review.github.multi_agent_inspector import (
    MultiAgentRepositoryInspector,
    plan_stratified_inspection_files,
)
from code_review.github.security_analyzer import validate_findings_evidence
from code_review.github.service import GitHubService
from code_review.github.verification import CoverageValidationGate, FileVerificationTracker
from code_review.llm.factory import get_llm_client
from code_review.llm.nemotron_client import NemotronClient
from code_review.llm.client import OllamaClient

logger = logging.getLogger(__name__)

STAGE_SEQUENCE: tuple[str, ...] = (
    "discovery",
    "retrieval",
    "inspection",
    "agent_analysis",
    "evidence_validation",
    "report_generation",
    "persistence",
)

# 11 focused report sections (Phase 5)
REPORT_SECTIONS: tuple[tuple[str, str], ...] = (
    ("repository_overview", "1. Repository Overview"),
    ("architecture_assessment", "2. Architecture Assessment"),
    ("frontend_analysis", "3. Frontend Analysis"),
    ("backend_analysis", "4. Backend Analysis"),
    ("database_api_analysis", "5. Database and API Analysis"),
    ("security_audit", "6. Security Audit"),
    ("code_quality_review", "7. Code Quality Review"),
    ("performance_analysis", "8. Performance Analysis"),
    ("infrastructure_review", "9. Infrastructure and Deployment Review"),
    ("production_readiness", "10. Production-Readiness Assessment"),
    ("final_summary", "11. Final Consolidated Summary"),
)

_ACTIVE_WORKERS_LOCK = threading.Lock()
_ACTIVE_WORKERS: dict[str, threading.Thread] = {}
_TABLES_ENSURED = False


def ensure_inspection_tables() -> None:
    """Create inspection job/event tables safely if not yet initialized (e.g. TestClient runs)."""
    global _TABLES_ENSURED
    try:
        engine = get_engine()
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Base.metadata.tables["repository_inspection_jobs"],
                Base.metadata.tables["repository_inspection_events"],
            ],
            checkfirst=True,
        )
        _TABLES_ENSURED = True
    except Exception as exc:
        logger.debug("Could not auto-ensure inspection tables: %s", exc)


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def _now_dt() -> datetime:
    return datetime.now(UTC)


def _log_job_event(
    *,
    job_id: str,
    repository: str,
    branch: str,
    commit_sha: str | None = None,
    stage: str,
    agent_name: str = "",
    provider: str = "",
    model: str = "",
    started_at: str = "",
    completed_at: str = "",
    duration_ms: float | None = None,
    retry_count: int = 0,
    error_type: str | None = None,
    error_message: str | None = None,
    level: int = logging.INFO,
) -> None:
    """Structured stage/section observability log without ever exposing tokens or secrets."""
    payload = {
        "inspection_job_id": job_id,
        "repository": repository,
        "branch": branch,
        "commit_sha": commit_sha or "",
        "current_stage": stage,
        "agent_name": agent_name,
        "provider": provider,
        "model": model,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
        "retry_count": retry_count,
        "error_type": error_type,
        "error_message": (error_message or "")[:300] if error_message else None,
    }
    logger.log(level, "[INSPECTION_JOB] %s", json.dumps(payload, ensure_ascii=False))


def compute_idempotency_key(
    *,
    user_id: str | None,
    conversation_id: str,
    repository_full_name: str,
    branch: str,
    prompt: str,
) -> str:
    raw = f"{user_id or 'anon'}|{conversation_id}|{repository_full_name.lower()}|{branch}|{prompt.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def serialize_job(job: RepositoryInspectionJobRecord, *, include_heavy: bool = False) -> dict[str, Any]:
    """Serialize a persisted inspection job cleanly for REST API & SSE responses."""
    sections = job.report_sections_json or []
    metrics = job.metrics_json or {}
    stage_states = job.stage_states_json or {}
    completed_sections = [s for s in sections if s.get("status") == "COMPLETED"]
    failed_sections = [s for s in sections if s.get("status") == "FAILED"]
    out: dict[str, Any] = {
        "id": job.id,
        "conversation_id": job.conversation_id,
        "message_id": job.message_id,
        "user_id": job.user_id,
        "repository": job.repository_full_name,
        "owner": job.owner,
        "repo": job.repo,
        "branch": job.branch,
        "commit_sha": job.commit_sha,
        "prompt": job.prompt,
        "provider": job.provider,
        "model_name": job.model_name,
        "chat_mode": job.chat_mode,
        "status": job.status,
        "current_stage": job.current_stage,
        "last_completed_checkpoint": job.last_completed_checkpoint,
        "cancel_requested": bool(job.cancel_requested),
        "metrics": {
            "discovered": int(metrics.get("discovered", 0)),
            "retrieved": int(metrics.get("retrieved", 0)),
            "inspected": int(metrics.get("inspected", 0)),
            "analysed": int(metrics.get("analysed", 0)),
            "failed_files": int(metrics.get("failed_files", 0)),
            "completed_agents": list(metrics.get("completed_agents") or []),
            "failed_agents": list(metrics.get("failed_agents") or []),
            "total_report_sections": len(REPORT_SECTIONS),
            "completed_report_sections": len(completed_sections),
            "failed_report_sections": len(failed_sections),
            "current_section": metrics.get("current_section"),
            "stage_timings_ms": metrics.get("stage_timings_ms") or {},
        },
        "stage_states": stage_states,
        "report_sections": [
            {
                "key": s.get("key"),
                "title": s.get("title"),
                "status": s.get("status"),
                "content": s.get("content", ""),
                "duration_ms": s.get("duration_ms"),
                "retry_count": int(s.get("retry_count", 0)),
                "model": s.get("model"),
                "error_type": s.get("error_type"),
                "error_message": s.get("error_message"),
            }
            for s in sections
        ],
        "final_report": job.final_report or "",
        "error_code": job.error_code,
        "error_message": job.error_message,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }
    if include_heavy:
        out["coverage"] = (job.analysis_payload_json or {}).get("coverage") or {}
        out["discovery"] = {
            k: v
            for k, v in (job.discovery_payload_json or {}).items()
            if k in ("detected_layers", "layer_counts", "top_directory_counts", "root_files", "tech_stack_detailed", "manifest_paths", "application_roots")
        }
    return out


def _append_job_event(
    db: Session,
    job: RepositoryInspectionJobRecord,
    event_type: str,
    payload: dict[str, Any],
) -> int:
    last_row = (
        db.query(RepositoryInspectionEventRecord.seq)
        .filter(RepositoryInspectionEventRecord.job_id == job.id)
        .order_by(RepositoryInspectionEventRecord.seq.desc())
        .first()
    )
    next_seq = (int(last_row[0]) + 1) if last_row else 1
    ev = RepositoryInspectionEventRecord(
        job_id=job.id,
        seq=next_seq,
        event_type=event_type,
        payload_json=payload,
    )
    db.add(ev)
    db.commit()
    return next_seq


def _assemble_consolidated_report(
    *,
    repository: str,
    branch: str,
    commit_sha: str | None,
    sections: list[dict[str, Any]],
    coverage_markdown: str,
    job_status: str,
) -> str:
    """Assemble persisted sections cleanly, explicitly preserving completed work and flagging failed sections."""
    lines = [
        f"# Repository Inspection: {repository}",
        "",
        f"- **Branch:** `{branch}`",
        f"- **Commit:** `{commit_sha or 'HEAD'}`",
        f"- **Inspection Job Status:** `{job_status}`",
        "",
    ]
    for sec in sections:
        title = sec.get("title") or sec.get("key") or "Section"
        sec_status = sec.get("status") or "PENDING"
        content = (sec.get("content") or "").strip()
        if sec_status == "COMPLETED" and content:
            # Strip duplicate section heading if the LLM included one verbatim.
            if not content.lstrip().startswith("#"):
                lines.append(f"## {title}")
                lines.append("")
            lines.append(content)
            lines.append("")
        elif sec_status == "FAILED":
            err_msg = sec.get("error_message") or "Section generation failed."
            lines.append(f"## {title}")
            lines.append("")
            lines.append(
                f"> **Section Failed ({sec.get('error_type') or 'ERROR'}):** {err_msg}  \n"
                "> Previously completed sections are preserved. Use **Retry Failed Stage** to regenerate this section."
            )
            lines.append("")
        elif sec_status == "RUNNING":
            lines.append(f"## {title}")
            lines.append("")
            lines.append("_Generating section..._")
            lines.append("")

    if coverage_markdown:
        lines.append("---")
        lines.append("")
        lines.append(coverage_markdown)
        lines.append("")

    return "\n".join(lines).strip()


def _init_sections_state(existing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    by_key = {str(s.get("key")): copy.deepcopy(s) for s in (existing or []) if s.get("key")}
    ordered: list[dict[str, Any]] = []
    for key, title in REPORT_SECTIONS:
        if key in by_key:
            item = by_key[key]
            item.setdefault("title", title)
            ordered.append(item)
        else:
            ordered.append(
                {
                    "key": key,
                    "title": title,
                    "status": "PENDING",
                    "content": "",
                    "duration_ms": None,
                    "retry_count": 0,
                    "model": None,
                    "error_type": None,
                    "error_message": None,
                }
            )
    return ordered


def _init_stage_states(existing: dict[str, Any] | None = None) -> dict[str, Any]:
    states = copy.deepcopy(existing or {})
    for stage in STAGE_SEQUENCE:
        states.setdefault(
            stage,
            {
                "status": "PENDING",
                "started_at": None,
                "completed_at": None,
                "duration_ms": None,
                "retry_count": 0,
                "error_type": None,
                "error_message": None,
            },
        )
    return states


def _build_section_prompt(
    *,
    section_key: str,
    section_title: str,
    repository: str,
    branch: str,
    commit_sha: str | None,
    user_prompt: str,
    discovery: dict[str, Any],
    overview: dict[str, Any],
    retrieved_files: dict[str, str],
    agent_reports: dict[str, Any],
    findings: list[dict[str, Any]],
    coverage: dict[str, Any],
) -> list[dict[str, str]]:
    """Build a focused, compact prompt slice per report section so each LLM call stays fast and within limits."""
    metrics = coverage.get("metrics") or {}
    by_layer: dict[str, list[str]] = discovery.get("files_by_layer") or {}
    tech_detailed = overview.get("tech_stack_detailed") or {}
    flat_stack = overview.get("tech_stack") or []

    def _pick_files(layer_names: tuple[str, ...], *, extra_keywords: tuple[str, ...] = (), limit_chars: int = 5500) -> str:
        candidates: list[str] = []
        for path in retrieved_files:
            layer = classify_file_layer(path)
            if layer in layer_names or any(kw in path.lower() for kw in extra_keywords):
                candidates.append(path)
        candidates.sort(key=lambda p: (1 if p.lower().startswith((".agents/", ".agent/")) else 0, p))
        blocks: list[str] = []
        used = 0
        for path in candidates:
            snippet = retrieved_files[path][:1400]
            block = f"### `{path}`\n```\n{snippet}\n```"
            if used + len(block) > limit_chars:
                break
            blocks.append(block)
            used += len(block)
        return "\n\n".join(blocks) if blocks else "_No retrieved source excerpts in this category._"

    def _pick_findings(categories: tuple[str, ...] | None = None, limit: int = 12) -> str:
        matched = [
            f
            for f in findings
            if categories is None or str(f.get("category") or "").upper() in categories
        ][:limit]
        if not matched:
            return "_No verified findings in this category._"
        return json.dumps(matched, indent=2)

    base_facts = (
        f"REPOSITORY: `{repository}` | BRANCH: `{branch}` | COMMIT: `{commit_sha or 'HEAD'}`\n"
        f"USER PROMPT: {user_prompt}\n"
        f"COVERAGE METRICS: DISCOVERED={metrics.get('total_discovered', 0)}, "
        f"RETRIEVED={metrics.get('total_retrieved', 0)}, "
        f"INSPECTED={metrics.get('total_inspected', 0)}, "
        f"ANALYSED={metrics.get('total_analysed', 0)}, "
        f"STATUS={coverage.get('status', 'UNKNOWN')}\n"
        f"LAYER COUNTS: {json.dumps(discovery.get('layer_counts') or {})}\n"
    )

    if section_key == "repository_overview":
        body = (
            f"{base_facts}\n"
            f"ROOT FILES: {json.dumps((overview.get('root_files') or [])[:35])}\n"
            f"TOP DIRECTORIES: {json.dumps(overview.get('top_directory_counts') or {})}\n"
            f"TECH STACK: {json.dumps(tech_detailed or flat_stack)}\n"
            f"DOCUMENTATION EXCERPTS:\n{_pick_files(('Documentation',), extra_keywords=('readme',), limit_chars=4500)}\n"
            "Write ONLY the `## 1. Repository Overview` section summarizing purpose, layout, languages, root config files, and verification scope."
        )
    elif section_key == "architecture_assessment":
        body = (
            f"{base_facts}\n"
            f"APPLICATION ROOTS: {json.dumps((agent_reports.get('architecture') or {}).get('application_roots') or [], indent=2)}\n"
            f"ENTRY POINTS: {json.dumps((overview.get('entry_points') or [])[:15])}\n"
            f"ARCHITECTURE REPORT: {json.dumps(agent_reports.get('architecture') or {}, indent=2)[:3500]}\n"
            "Write ONLY `## 2. Architecture Assessment` covering layer separation, entrypoints, request/data flow, and modularity."
        )
    elif section_key == "frontend_analysis":
        body = (
            f"{base_facts}\n"
            f"FRONTEND FILES DISCOVERED ({len(by_layer.get('Frontend', []))}): {json.dumps(sorted(by_layer.get('Frontend', []))[:25])}\n"
            f"FRONTEND STACK: {json.dumps(tech_detailed.get('frontend', []))}\n"
            f"FRONTEND FILES RETRIEVED:\n{_pick_files(('Frontend',), extra_keywords=('package.json', 'vite.config', 'tailwind'), limit_chars=5000)}\n"
            f"FRONTEND FINDINGS: {json.dumps([f for f in findings if classify_file_layer(str(f.get('file', ''))) == 'Frontend'][:10], indent=2)}\n"
            "Write ONLY `## 3. Frontend Analysis`. If zero frontend files exist, state that directly without inventing any."
        )
    elif section_key == "backend_analysis":
        body = (
            f"{base_facts}\n"
            f"BACKEND & AI/ML FILES DISCOVERED: Backend={len(by_layer.get('Backend', []))}, AI/ML={len(by_layer.get('AI/ML', []))}\n"
            f"BACKEND LIST: {json.dumps((sorted(by_layer.get('Backend', [])) + sorted(by_layer.get('AI/ML', [])))[:30])}\n"
            f"BACKEND & AI STACK: {json.dumps({'backend': tech_detailed.get('backend', []), 'ai_and_data': tech_detailed.get('ai_and_data', [])})}\n"
            f"BACKEND EXCERPTS:\n{_pick_files(('Backend', 'AI/ML'), extra_keywords=('requirements', 'pyproject', 'go.mod'), limit_chars=5500)}\n"
            f"BACKEND FINDINGS: {json.dumps([f for f in findings if classify_file_layer(str(f.get('file', ''))) in ('Backend', 'AI/ML')][:10], indent=2)}\n"
            "Write ONLY `## 4. Backend Analysis`. If zero backend files exist, state that directly without inventing any."
        )
    elif section_key == "database_api_analysis":
        body = (
            f"{base_facts}\n"
            f"DATABASE FILES ({len(by_layer.get('Database', []))}): {json.dumps(sorted(by_layer.get('Database', []))[:20])}\n"
            f"API FILES ({len(by_layer.get('API', []))}): {json.dumps(sorted(by_layer.get('API', []))[:20])}\n"
            f"DB/API EXCERPTS:\n{_pick_files(('Database', 'API'), extra_keywords=('alembic', 'schema', 'model', 'route'), limit_chars=5500)}\n"
            "Write ONLY `## 5. Database and API Analysis` covering persistence models, migrations, vector stores, and API surface."
        )
    elif section_key == "security_audit":
        body = (
            f"{base_facts}\n"
            f"SECURITY FINDINGS:\n{_pick_findings(('SECURITY',), limit=16)}\n"
            f"AUTH / MIDDLEWARE / SECURITY EXCERPTS:\n{_pick_files(('API', 'Backend', 'Frontend', 'Infrastructure'), extra_keywords=('auth', 'security', 'cors', 'middleware', 'caddy', 'nginx'), limit_chars=4500)}\n"
            "Write ONLY `## 6. Security Audit`, distinguishing Confirmed vulnerabilities, Potential vulnerabilities, Unsafe coding patterns, and Informational observations with clickable GitHub line links."
        )
    elif section_key == "code_quality_review":
        body = (
            f"{base_facts}\n"
            f"TEST FILES DISCOVERED ({len(by_layer.get('Tests', []))}): {json.dumps(sorted(by_layer.get('Tests', []))[:20])}\n"
            f"CODE QUALITY & BUG RISK FINDINGS:\n{_pick_findings(('CODE_QUALITY', 'BUG_RISK', 'BEST_PRACTICE'), limit=16)}\n"
            "Write ONLY `## 7. Code Quality Review` evaluating maintainability, error handling, typing, and test coverage."
        )
    elif section_key == "performance_analysis":
        body = (
            f"{base_facts}\n"
            f"PERFORMANCE FINDINGS:\n{_pick_findings(('PERFORMANCE',), limit=14)}\n"
            f"ASYNC / PIPELINE / ENTRYPOINT EXCERPTS:\n{_pick_files(('Backend', 'AI/ML', 'API', 'Frontend'), extra_keywords=('main', 'app', 'rag', 'retriev', 'async'), limit_chars=4500)}\n"
            "Write ONLY `## 8. Performance Analysis` examining blocking I/O, query patterns, RAG latency, and bundle/runtime scalability."
        )
    elif section_key == "infrastructure_review":
        body = (
            f"{base_facts}\n"
            f"INFRA FILES ({len(by_layer.get('Infrastructure', []))}): {json.dumps(sorted(by_layer.get('Infrastructure', []))[:25])}\n"
            f"INFRA STACK: {json.dumps(tech_detailed.get('infrastructure', []))}\n"
            f"INFRA EXCERPTS:\n{_pick_files(('Infrastructure', 'Scripts', 'Configuration'), extra_keywords=('dockerfile', 'compose', 'caddy', 'nginx', '.github/workflows'), limit_chars=5500)}\n"
            "Write ONLY `## 9. Infrastructure and Deployment Review` reviewing containers, reverse proxies, CI/CD, and env templates."
        )
    elif section_key == "production_readiness":
        body = (
            f"{base_facts}\n"
            f"MISSING LAYERS: {json.dumps(coverage.get('missing_layers') or [])}\n"
            f"PARTIAL REASONS: {json.dumps(coverage.get('partial_reasons') or [])}\n"
            f"TOTAL VERIFIED FINDINGS: {len(findings)}\n"
            f"TOP CRITICAL/ERROR/WARNING FINDINGS:\n{json.dumps([f for f in findings if str(f.get('severity', '')).upper() in ('CRITICAL', 'ERROR', 'WARNING')][:14], indent=2)}\n"
            "Write ONLY `## 10. Production-Readiness Assessment` with an honest checklist and prioritized Immediate / Short-Term / Long-Term recommendations."
        )
    else:  # final_summary
        body = (
            f"{base_facts}\n"
            f"AGENTS EXECUTED: {json.dumps(coverage.get('metrics', {}).get('coverage_by_layer') or {})}\n"
            f"TOTAL VERIFIED FINDINGS: {len(findings)}\n"
            "Write ONLY `## 11. Final Consolidated Summary`: concise executive synthesis referencing verified layers, key risks, and next actions. Do NOT fabricate any metrics."
        )

    return [
        {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"{body}\n\n"
                "Rules: Start immediately with `## <section title>`. Ground every statement strictly in verified facts above. Keep the section focused, concise, and actionable."
            ),
        },
    ]


def _invoke_llm_section(
    client: Any,
    payload: list[dict[str, str]],
    *,
    section_timeout_s: float = 45.0,
) -> tuple[str, str, int, Exception | None]:
    """Call existing LLM provider abstraction with bounded retries and exponential backoff.

    Returns (content, effective_model, retry_count, last_error_or_None).
    """
    max_attempts = 3
    retry_count = 0
    last_exc: Exception | None = None
    model_used = str(getattr(client, "model", "") or "")

    for attempt in range(max_attempts):
        try:
            # Prefer non-streaming `.chat(...)` for compact section generation so each section finishes cleanly;
            # fall back to collecting `.stream_chat(...)` when a test/mock only provides `stream_chat`.
            content = ""
            if isinstance(client, NemotronClient):
                content = client.chat(
                    payload,
                    json_format=False,
                    max_tokens=1400,
                    enable_thinking=False,
                )
            elif isinstance(client, OllamaClient):
                content = client.chat(
                    payload,
                    json_format=False,
                    enable_thinking=False,
                )
            elif callable(getattr(client, "chat", None)) and not getattr(client, "_prefer_stream_only", False):
                res = client.chat(payload, json_format=False)
                # If a MagicMock returns another MagicMock instead of a string, try stream_chat next
                if isinstance(res, str) and res.strip():
                    content = res
                elif callable(getattr(client, "stream_chat", None)):
                    content = "".join(str(c) for c in client.stream_chat(payload))
                else:
                    content = str(res or "")
            elif callable(getattr(client, "stream_chat", None)):
                content = "".join(str(c) for c in client.stream_chat(payload))

            meta = getattr(client, "last_call_meta", None)
            if isinstance(meta, dict) and meta.get("effective_model"):
                model_used = str(meta["effective_model"])

            clean = (content or "").strip()
            if not clean:
                raise ValueError("LLM returned empty section content.")
            return clean, model_used, retry_count, None
        except Exception as exc:
            last_exc = exc
            err_lower = str(exc).lower()
            non_retryable = any(tok in err_lower for tok in ("401", "403", "unauthorized", "invalid api key", "api key"))
            if non_retryable or attempt + 1 >= max_attempts:
                break
            retry_count += 1
            backoff = min(4.0, (0.5 * (2 ** attempt)) + random.uniform(0.05, 0.25))
            time.sleep(backoff)

    return "", model_used, retry_count, last_exc


class InspectionJobManager:
    """Coordinates durable background inspection jobs, stage checkpoints, SSE replay, and recovery."""

    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self._session_factory = session_factory or get_session_factory()

    def _get_sf(self) -> sessionmaker[Session]:
        return self._session_factory or get_session_factory()

    def get_job(self, db: Session, job_id: str, *, user_id: str | None = None) -> RepositoryInspectionJobRecord | None:
        q = db.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id)
        if user_id is not None:
            q = q.filter(
                (RepositoryInspectionJobRecord.user_id == user_id)
                | (RepositoryInspectionJobRecord.user_id.is_(None))
            )
        return q.first()

    def list_conversation_jobs(
        self,
        db: Session,
        conversation_id: str,
        *,
        user_id: str | None = None,
    ) -> list[RepositoryInspectionJobRecord]:
        q = db.query(RepositoryInspectionJobRecord).filter(
            RepositoryInspectionJobRecord.conversation_id == conversation_id
        )
        if user_id is not None:
            q = q.filter(
                (RepositoryInspectionJobRecord.user_id == user_id)
                | (RepositoryInspectionJobRecord.user_id.is_(None))
            )
        return q.order_by(RepositoryInspectionJobRecord.created_at.desc()).all()

    def create_or_reuse_job(
        self,
        db: Session,
        *,
        conversation_id: str,
        user_id: str | None,
        owner: str,
        repo: str,
        branch: str = "main",
        prompt: str = "",
        provider: str = "nvidia",
        model_name: str = "",
        chat_mode: str = "normal",
        persist_repo_context: bool = False,
        message_id: str | None = None,
    ) -> tuple[RepositoryInspectionJobRecord, bool]:
        """Create a persisted inspection job or reuse an active PENDING/RUNNING duplicate."""
        ensure_inspection_tables()
        full_name = f"{owner}/{repo}"
        idem_key = compute_idempotency_key(
            user_id=user_id,
            conversation_id=conversation_id,
            repository_full_name=full_name,
            branch=branch,
            prompt=prompt,
        )

        # Prevent duplicate simultaneous inspection jobs on same conversation + repository.
        existing = (
            db.query(RepositoryInspectionJobRecord)
            .filter(
                RepositoryInspectionJobRecord.conversation_id == conversation_id,
                RepositoryInspectionJobRecord.repository_full_name == full_name,
                RepositoryInspectionJobRecord.status.in_(("PENDING", "RUNNING")),
            )
            .order_by(RepositoryInspectionJobRecord.created_at.desc())
            .first()
        )
        if existing is not None:
            return existing, True

        job = RepositoryInspectionJobRecord(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id,
            message_id=message_id,
            user_id=user_id,
            repository_full_name=full_name,
            owner=owner,
            repo=repo,
            branch=branch or "main",
            prompt=prompt,
            provider=provider or "nvidia",
            model_name=model_name or "",
            chat_mode=chat_mode,
            persist_repo_context=bool(persist_repo_context),
            idempotency_key=idem_key,
            status="PENDING",
            current_stage="discovery",
            last_completed_checkpoint="",
            metrics_json={
                "discovered": 0,
                "retrieved": 0,
                "inspected": 0,
                "analysed": 0,
                "failed_files": 0,
                "completed_agents": [],
                "failed_agents": [],
                "total_report_sections": len(REPORT_SECTIONS),
                "completed_report_sections": 0,
                "failed_report_sections": 0,
                "stage_timings_ms": {},
            },
            stage_states_json=_init_stage_states(),
            report_sections_json=_init_sections_state(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        _append_job_event(
            db,
            job,
            "job_created",
            {"job": serialize_job(job)},
        )
        _log_job_event(
            job_id=job.id,
            repository=full_name,
            branch=job.branch,
            stage="PENDING",
            provider=job.provider,
            model=job.model_name,
        )
        return job, False

    def dispatch_background(
        self,
        job_id: str,
        *,
        llm_client: Any = None,
        retry_failed_only: bool = False,
        github_service: GitHubService | None = None,
    ) -> bool:
        """Spawn a background thread running this inspection job independently of any HTTP request."""
        with _ACTIVE_WORKERS_LOCK:
            existing_thread = _ACTIVE_WORKERS.get(job_id)
            if existing_thread is not None and existing_thread.is_alive():
                return False

            def _runner() -> None:
                try:
                    self.execute_job(
                        job_id,
                        llm_client=llm_client,
                        retry_failed_only=retry_failed_only,
                        github_service=github_service,
                    )
                finally:
                    with _ACTIVE_WORKERS_LOCK:
                        _ACTIVE_WORKERS.pop(job_id, None)

            thread = threading.Thread(
                target=contextvars.copy_context().run,
                args=(_runner,),
                name=f"repo-inspect-{job_id[:8]}",
                daemon=True,
            )
            _ACTIVE_WORKERS[job_id] = thread
            thread.start()
            return True

    def cancel_job(self, db: Session, job_id: str, *, user_id: str | None = None) -> RepositoryInspectionJobRecord | None:
        job = self.get_job(db, job_id, user_id=user_id)
        if job is None:
            return None
        job.cancel_requested = True
        if job.status in ("PENDING", "RUNNING"):
            job.status = "CANCELLED"
            job.completed_at = _now_dt()
            if job.final_report:
                self._sync_linked_message(db, job)
            db.commit()
            db.refresh(job)
            _append_job_event(
                db,
                job,
                "job_cancelled",
                {"job": serialize_job(job)},
            )
        return job

    def prepare_resume_or_retry(
        self,
        db: Session,
        job_id: str,
        *,
        user_id: str | None = None,
        retry_failed_only: bool = False,
    ) -> RepositoryInspectionJobRecord | None:
        job = self.get_job(db, job_id, user_id=user_id)
        if job is None:
            return None
        if job.status in ("PENDING", "RUNNING"):
            with _ACTIVE_WORKERS_LOCK:
                t = _ACTIVE_WORKERS.get(job_id)
                if t is not None and t.is_alive():
                    return job
        job.cancel_requested = False
        job.status = "PENDING"
        job.error_code = None
        job.error_message = None

        stage_states = _init_stage_states(job.stage_states_json)
        if retry_failed_only:
            for st_name, st_info in stage_states.items():
                if st_info.get("status") == "FAILED":
                    st_info["status"] = "PENDING"
                    st_info["error_type"] = None
                    st_info["error_message"] = None
            sections = _init_sections_state(job.report_sections_json)
            for sec in sections:
                if sec.get("status") == "FAILED":
                    sec["status"] = "PENDING"
                    sec["error_type"] = None
                    sec["error_message"] = None
            job.report_sections_json = copy.deepcopy(sections)
            # If any report sections need work, ensure report_generation + persistence re-run without redoing discovery/retrieval!
            if stage_states["evidence_validation"].get("status") == "COMPLETED":
                stage_states["report_generation"]["status"] = "PENDING"
                stage_states["persistence"]["status"] = "PENDING"
        job.stage_states_json = copy.deepcopy(stage_states)
        db.commit()
        db.refresh(job)
        _append_job_event(db, job, "job_resumed", {"job": serialize_job(job)})
        return job

    def _sync_linked_message(self, db: Session, job: RepositoryInspectionJobRecord) -> None:
        if not job.message_id:
            return
        msg = db.query(MessageRecord).filter(MessageRecord.id == job.message_id).first()
        if msg is not None and job.final_report:
            msg.content = job.final_report
            conv = db.query(ConversationRecord).filter(ConversationRecord.id == job.conversation_id).first()
            if conv is not None:
                conv.updated_at = _now_dt()

    def execute_job(
        self,
        job_id: str,
        *,
        llm_client: Any = None,
        retry_failed_only: bool = False,
        github_service: GitHubService | None = None,
    ) -> dict[str, Any]:
        """Run or resume a durable checkpointed repository inspection job to completion."""
        sf = self._get_sf()
        settings = get_settings()

        with sf() as db:
            job = db.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
            if job is None:
                return {"error": "Job not found"}
            if job.cancel_requested:
                job.status = "CANCELLED"
                db.commit()
                return serialize_job(job)

            job.status = "RUNNING"
            if not job.started_at:
                job.started_at = _now_dt()
            stage_states = _init_stage_states(job.stage_states_json)
            sections = _init_sections_state(job.report_sections_json)
            job.stage_states_json = stage_states
            job.report_sections_json = sections
            metrics = dict(job.metrics_json or {})
            timings: dict[str, float] = dict(metrics.get("stage_timings_ms") or {})

            user_rec = (
                db.query(UserRecord).filter(UserRecord.id == job.user_id).first()
                if job.user_id
                else None
            )
            auth: ResolvedGitHubAuth = resolve_user_github_context(db, user_rec)
            conversation_id = job.conversation_id
            chat_mode = job.chat_mode
            job_prompt = job.prompt or ""
            owner = job.owner
            repo = job.repo
            branch = job.branch or "main"
            repo_full = job.repository_full_name
            active_provider = (job.provider or settings.llm_provider or "nvidia").lower().strip()
            if llm_client is None:
                llm_client = get_llm_client(
                    provider=active_provider,
                    model=job.model_name or None,
                    timeout=90.0,
                )
            effective_model = str(getattr(llm_client, "model", job.model_name or settings.nvidia_model) or "")
            if not job.model_name:
                job.model_name = effective_model
            db.commit()

            turn_grant = GitHubAccessGuard.authorize_chat_turn(
                db=db,
                user=user_rec,
                conversation_id=conversation_id,
                mode=chat_mode,
                intent="github_repo_inspection",
                is_github_intent=True,
                allow_tools=True,
                allowed_tools=ALL_GITHUB_TOOLS if chat_mode == "github" else REPO_INSPECTION_SCOPED_TOOLS,
                explicit_repo=repo_full,
                auth_connected=auth.connected,
                auth_status=auth.connection_status,
                operation="durable_repository_inspection_job",
                reason=f"Checkpointed inspection job {job_id}",
            )

        if turn_grant is None:
            with sf() as edb:
                j = edb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                if j is not None:
                    j.status = "FAILED"
                    j.error_code = "GITHUB_AUTH_REQUIRED"
                    j.error_message = "GitHub authorization is required to inspect this repository."
                    j.completed_at = _now_dt()
                    edb.commit()
                    edb.refresh(j)
                    snap = serialize_job(j)
                    _append_job_event(edb, j, "job_failed", {"job": snap})
                    return snap
            return {"error": "GitHub authorization required"}
        gh_service = github_service or GitHubService(
            auth.token,
            cache_scope=auth.cache_scope,
            access_grant=turn_grant,
            bound_user=None,
            db=None,
        )
        explorer = RepositoryExplorer(gh_service)

        def _check_cancelled() -> bool:
            with sf() as cdb:
                row = cdb.query(RepositoryInspectionJobRecord.cancel_requested).filter(
                    RepositoryInspectionJobRecord.id == job_id
                ).first()
                return bool(row and row[0])

        def _update_checkpoint(
            *,
            stage: str,
            stage_status: str,
            stage_start_iso: str | None = None,
            stage_duration_ms: float | None = None,
            error_type: str | None = None,
            error_message: str | None = None,
            mark_checkpoint: bool = False,
            extra_event: tuple[str, dict[str, Any]] | None = None,
        ) -> dict[str, Any]:
            with sf() as udb:
                j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                assert j is not None
                st = _init_stage_states(j.stage_states_json)
                rec = st[stage]
                rec["status"] = stage_status
                if stage_start_iso:
                    rec["started_at"] = stage_start_iso
                if stage_status in ("COMPLETED", "PARTIAL", "FAILED"):
                    rec["completed_at"] = _utc_iso()
                if stage_duration_ms is not None:
                    rec["duration_ms"] = round(stage_duration_ms, 2)
                    timings[stage] = round(stage_duration_ms, 2)
                rec["error_type"] = error_type
                rec["error_message"] = error_message
                j.stage_states_json = copy.deepcopy(st)
                j.current_stage = stage
                if mark_checkpoint:
                    j.last_completed_checkpoint = stage
                metrics["stage_timings_ms"] = dict(timings)
                j.metrics_json = copy.deepcopy(metrics)
                self._sync_linked_message(udb, j)
                udb.commit()
                udb.refresh(j)
                snap = serialize_job(j)
                if extra_event:
                    _append_job_event(udb, j, extra_event[0], {**extra_event[1], "job": snap})
                else:
                    _append_job_event(udb, j, "stage_update", {"stage": stage, "stage_status": stage_status, "job": snap})
                return snap

        try:
            with grant_scope(turn_grant):
                # ---------------------------------------------------------------
                # STAGE 1: DISCOVERY
                # ---------------------------------------------------------------
                with sf() as rdb:
                    cur_job = rdb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                    assert cur_job is not None
                    stage_states = _init_stage_states(cur_job.stage_states_json)
                    discovery_payload = dict(cur_job.discovery_payload_json or {})
                    retrieved_files = dict(cur_job.retrieved_files_json or {})
                    analysis_payload = dict(cur_job.analysis_payload_json or {})
                    commit_sha = cur_job.commit_sha

                if stage_states["discovery"].get("status") != "COMPLETED" or not discovery_payload.get("entries"):
                    t_s = time.perf_counter()
                    s_iso = _utc_iso()
                    _update_checkpoint(stage="discovery", stage_status="RUNNING", stage_start_iso=s_iso)
                    try:
                        overview = explorer.explore_overview(owner, repo, ref=branch)
                        branch = overview.get("branch") or branch
                        commit_sha = overview.get("head_sha") or commit_sha
                        tree_res = gh_service.get_repository_tree(owner, repo, ref=branch, max_entries=5000)
                        entries = tree_res.get("entries", [])
                        discovery_summary = summarize_repository_discovery(entries)
                        discovery_payload = {
                            "overview": overview,
                            "entries": entries,
                            "tree_truncated": bool(tree_res.get("truncated", False)),
                            "fallback_used": bool(tree_res.get("fallback_used", False)),
                            "excluded_summary": tree_res.get("excluded_summary") or {},
                            "excluded_paths": tree_res.get("excluded_paths") or [],
                            "detected_layers": discovery_summary["detected_layers"],
                            "layer_counts": discovery_summary["layer_counts"],
                            "files_by_layer": discovery_summary["files_by_layer"],
                            "top_directory_counts": discovery_summary["top_level_directories"],
                            "root_files": discovery_summary["root_files"],
                            "manifest_paths": discovery_summary["manifest_paths"],
                            "application_roots": discovery_summary["application_roots"],
                            "total_blobs": discovery_summary["total_blobs"],
                        }
                        # Save manifests already fetched by overview directly into retrieved_files checkpoint
                        for mp, mcontent in (overview.get("manifests") or {}).items():
                            if mcontent and mp not in retrieved_files:
                                retrieved_files[mp] = mcontent

                        plan = plan_stratified_inspection_files(
                            discovery_summary,
                            prompt=job_prompt,
                            max_total_files=36,
                        )
                        discovery_payload["planned_paths"] = plan["selected_paths"]

                        dur = (time.perf_counter() - t_s) * 1000.0
                        metrics["discovered"] = len([e for e in entries if e.get("type", "blob") == "blob"])
                        with sf() as udb:
                            j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                            assert j is not None
                            j.branch = branch
                            j.commit_sha = commit_sha
                            j.discovery_payload_json = copy.deepcopy(discovery_payload)
                            j.retrieved_files_json = copy.deepcopy(retrieved_files)
                            udb.commit()
                        _update_checkpoint(
                            stage="discovery",
                            stage_status="COMPLETED",
                            stage_start_iso=s_iso,
                            stage_duration_ms=dur,
                            mark_checkpoint=True,
                        )
                        _log_job_event(
                            job_id=job_id, repository=repo_full, branch=branch, commit_sha=commit_sha,
                            stage="discovery", started_at=s_iso, completed_at=_utc_iso(), duration_ms=dur,
                        )
                    except Exception as exc:
                        dur = (time.perf_counter() - t_s) * 1000.0
                        _update_checkpoint(
                            stage="discovery", stage_status="FAILED", stage_start_iso=s_iso,
                            stage_duration_ms=dur, error_type=type(exc).__name__, error_message=str(exc),
                        )
                        raise
                else:
                    metrics["discovered"] = len([e for e in (discovery_payload.get("entries") or []) if e.get("type", "blob") == "blob"])

                if _check_cancelled():
                    return self._finalize_cancelled(sf, job_id)

                # ---------------------------------------------------------------
                # STAGE 2: FILE RETRIEVAL
                # ---------------------------------------------------------------
                overview = discovery_payload.get("overview") or {}
                entries = discovery_payload.get("entries") or []
                planned_paths: list[str] = discovery_payload.get("planned_paths") or []
                failed_file_errors: dict[str, str] = dict(discovery_payload.get("failed_file_errors") or {})

                if stage_states["retrieval"].get("status") != "COMPLETED":
                    t_s = time.perf_counter()
                    s_iso = _utc_iso()
                    _update_checkpoint(stage="retrieval", stage_status="RUNNING", stage_start_iso=s_iso)
                    try:
                        to_fetch = [p for p in planned_paths if p not in retrieved_files]
                        batch_size = 12
                        for idx in range(0, len(to_fetch), batch_size):
                            if _check_cancelled():
                                return self._finalize_cancelled(sf, job_id)
                            batch = to_fetch[idx : idx + batch_size]
                            fetched = explorer.fetch_files_concurrently(
                                owner, repo, batch, ref=branch, max_files=len(batch), max_bytes_per_file=60_000
                            )
                            for p in batch:
                                info = fetched.get(p) or {}
                                if info.get("content") and not info.get("blocked"):
                                    retrieved_files[p] = info["content"]
                                else:
                                    failed_file_errors[p] = str(info.get("error") or info.get("reason") or "unavailable")
                            metrics["retrieved"] = len(retrieved_files)
                            metrics["failed_files"] = len(failed_file_errors)
                            # Persist partial batch retrieval checkpoint
                            with sf() as udb:
                                j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                                assert j is not None
                                j.retrieved_files_json = retrieved_files
                                j.metrics_json = dict(metrics)
                                udb.commit()

                        discovery_payload["failed_file_errors"] = failed_file_errors
                        metrics["retrieved"] = len(retrieved_files)
                        metrics["failed_files"] = len(failed_file_errors)
                        dur = (time.perf_counter() - t_s) * 1000.0
                        with sf() as udb:
                            j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                            assert j is not None
                            j.discovery_payload_json = copy.deepcopy(discovery_payload)
                            j.retrieved_files_json = copy.deepcopy(retrieved_files)
                            udb.commit()
                        _update_checkpoint(
                            stage="retrieval",
                            stage_status="COMPLETED",
                            stage_start_iso=s_iso,
                            stage_duration_ms=dur,
                            mark_checkpoint=True,
                        )
                    except Exception as exc:
                        dur = (time.perf_counter() - t_s) * 1000.0
                        _update_checkpoint(
                            stage="retrieval", stage_status="FAILED", stage_start_iso=s_iso,
                            stage_duration_ms=dur, error_type=type(exc).__name__, error_message=str(exc),
                        )
                        raise
                else:
                    metrics["retrieved"] = len(retrieved_files)
                    metrics["failed_files"] = len(failed_file_errors)

                if _check_cancelled():
                    return self._finalize_cancelled(sf, job_id)

                # Build verification tracker from checkpoints
                tracker = FileVerificationTracker(repo_full, branch, commit_sha)
                tracker.record_discovered(entries)
                tracker.record_excluded(discovery_payload.get("excluded_paths"), discovery_payload.get("excluded_summary"))
                for fp, fcontent in retrieved_files.items():
                    tracker.record_retrieved(fp, content=fcontent)
                for fp, err_reason in failed_file_errors.items():
                    tracker.record_retrieval_failure(fp, err_reason)

                # ---------------------------------------------------------------
                # STAGE 3: SOURCE INSPECTION
                # ---------------------------------------------------------------
                if stage_states["inspection"].get("status") != "COMPLETED":
                    t_s = time.perf_counter()
                    s_iso = _utc_iso()
                    _update_checkpoint(stage="inspection", stage_status="RUNNING", stage_start_iso=s_iso)
                    for fp in retrieved_files:
                        tracker.record_inspected(fp)
                    metrics["inspected"] = tracker.compute_stage_metrics()["total_inspected"]
                    dur = (time.perf_counter() - t_s) * 1000.0
                    _update_checkpoint(
                        stage="inspection",
                        stage_status="COMPLETED",
                        stage_start_iso=s_iso,
                        stage_duration_ms=dur,
                        mark_checkpoint=True,
                    )
                else:
                    for fp in retrieved_files:
                        tracker.record_inspected(fp)
                    metrics["inspected"] = tracker.compute_stage_metrics()["total_inspected"]

                if _check_cancelled():
                    return self._finalize_cancelled(sf, job_id)

                # ---------------------------------------------------------------
                # STAGE 4: SPECIALIST AGENT ANALYSIS (per-agent fault isolation)
                # ---------------------------------------------------------------
                raw_findings: list[dict[str, Any]] = list(analysis_payload.get("raw_findings") or [])
                completed_agents: list[str] = list(analysis_payload.get("completed_agents") or [])
                failed_agents: list[dict[str, str]] = list(analysis_payload.get("failed_agents") or [])
                analysed_map: dict[str, list[str]] = dict(analysis_payload.get("analysed_map") or {})

                if stage_states["agent_analysis"].get("status") != "COMPLETED" or not analysis_payload:
                    t_s = time.perf_counter()
                    s_iso = _utc_iso()
                    _update_checkpoint(stage="agent_analysis", stage_status="RUNNING", stage_start_iso=s_iso)

                    raw_findings = []
                    completed_agents = ["DiscoveryAgent", "ArchitectureAgent", "DocumentationAgent"]
                    failed_agents = []
                    analysed_map = {}

                    # Documentation paths are verified directly by DocumentationAgent
                    for p in retrieved_files:
                        if classify_file_layer(p) == "Documentation":
                            tracker.record_analysed(p, "DocumentationAgent")
                            analysed_map.setdefault(p, []).append("DocumentationAgent")

                    analysis_targets = [p for p in planned_paths if p in retrieved_files]
                    if not analysis_targets:
                        analysis_targets = list(retrieved_files.keys())

                    # Run specialist agent families independently so a single agent failure NEVER aborts others!
                    specialist_groups = ("security", "quality", "performance", "semantic")
                    for spec_agent in specialist_groups:
                        if _check_cancelled():
                            return self._finalize_cancelled(sf, job_id)
                        t_ag = time.perf_counter()
                        try:
                            ag_res = explorer.run_agents_on_files(
                                owner,
                                repo,
                                analysis_targets,
                                ref=branch,
                                agent_ids=[spec_agent],
                                max_files=len(analysis_targets),
                                prefetched_sources=retrieved_files,
                            )
                            for exec_name in ag_res.get("agents_executed") or [spec_agent]:
                                if exec_name not in completed_agents:
                                    completed_agents.append(exec_name)
                            for analyzed_fp in ag_res.get("files_analyzed") or []:
                                tracker.record_analysed(analyzed_fp, spec_agent)
                                lst = analysed_map.setdefault(analyzed_fp, [])
                                if spec_agent not in lst:
                                    lst.append(spec_agent)
                            raw_findings.extend(ag_res.get("findings") or [])
                            _log_job_event(
                                job_id=job_id, repository=repo_full, branch=branch, commit_sha=commit_sha,
                                stage="agent_analysis", agent_name=spec_agent,
                                duration_ms=(time.perf_counter() - t_ag) * 1000.0,
                            )
                        except Exception as ag_exc:
                            err_entry = {
                                "agent": spec_agent,
                                "error_type": type(ag_exc).__name__,
                                "error_message": str(ag_exc),
                            }
                            failed_agents.append(err_entry)
                            _log_job_event(
                                job_id=job_id, repository=repo_full, branch=branch, commit_sha=commit_sha,
                                stage="agent_analysis", agent_name=spec_agent,
                                duration_ms=(time.perf_counter() - t_ag) * 1000.0,
                                error_type=type(ag_exc).__name__, error_message=str(ag_exc),
                                level=logging.WARNING,
                            )

                    metrics["completed_agents"] = completed_agents
                    metrics["failed_agents"] = failed_agents
                    metrics["analysed"] = tracker.compute_stage_metrics()["total_analysed"]
                    analysis_payload = {
                        "raw_findings": raw_findings,
                        "completed_agents": completed_agents,
                        "failed_agents": failed_agents,
                        "analysed_map": analysed_map,
                        "agent_reports": {
                            "architecture": MultiAgentRepositoryInspector._build_architecture_summary(
                                overview, discovery_payload, retrieved_files
                            ),
                            "documentation": MultiAgentRepositoryInspector._build_documentation_summary(
                                overview, retrieved_files
                            ),
                        },
                    }
                    with sf() as udb:
                        j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                        assert j is not None
                        j.analysis_payload_json = copy.deepcopy(analysis_payload)
                        udb.commit()

                    dur = (time.perf_counter() - t_s) * 1000.0
                    st_status = "COMPLETED" if not failed_agents else ("PARTIAL" if len(completed_agents) > 3 else "FAILED")
                    _update_checkpoint(
                        stage="agent_analysis",
                        stage_status=st_status,
                        stage_start_iso=s_iso,
                        stage_duration_ms=dur,
                        error_type=failed_agents[0]["error_type"] if failed_agents else None,
                        error_message="; ".join(f"{a['agent']}: {a['error_message']}" for a in failed_agents) if failed_agents else None,
                        mark_checkpoint=(st_status in ("COMPLETED", "PARTIAL")),
                    )
                else:
                    for fp, agents_lst in analysed_map.items():
                        for ag in agents_lst:
                            tracker.record_analysed(fp, ag)
                    metrics["completed_agents"] = completed_agents
                    metrics["failed_agents"] = failed_agents
                    metrics["analysed"] = tracker.compute_stage_metrics()["total_analysed"]

                if _check_cancelled():
                    return self._finalize_cancelled(sf, job_id)

                # ---------------------------------------------------------------
                # STAGE 5: EVIDENCE VALIDATION & COVERAGE GATE
                # ---------------------------------------------------------------
                if stage_states["evidence_validation"].get("status") != "COMPLETED" or not analysis_payload.get("coverage"):
                    t_s = time.perf_counter()
                    s_iso = _utc_iso()
                    _update_checkpoint(stage="evidence_validation", stage_status="RUNNING", stage_start_iso=s_iso)

                    verified_findings, rejected_findings = validate_findings_evidence(raw_findings, retrieved_files)
                    if "EvidenceValidationAgent" not in completed_agents:
                        completed_agents.append("EvidenceValidationAgent")
                    readme_paths = [p for p in (discovery_payload.get("root_files") or []) if p.lower().startswith("readme")]
                    agent_err_msgs = [f"{a['agent']}: {a['error_message']}" for a in failed_agents]
                    coverage = CoverageValidationGate.validate(
                        tracker,
                        tree_truncated=bool(discovery_payload.get("tree_truncated", False)),
                        fallback_used=bool(discovery_payload.get("fallback_used", False)),
                        readme_paths=readme_paths,
                        agent_errors=agent_err_msgs,
                    )
                    coverage_markdown = CoverageValidationGate.format_coverage_markdown(coverage)
                    analysis_payload["verified_findings"] = verified_findings
                    analysis_payload["rejected_findings"] = rejected_findings
                    analysis_payload["coverage"] = coverage
                    analysis_payload["coverage_markdown"] = coverage_markdown
                    analysis_payload["completed_agents"] = completed_agents
                    metrics["completed_agents"] = completed_agents

                    with sf() as udb:
                        j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                        assert j is not None
                        j.analysis_payload_json = copy.deepcopy(analysis_payload)
                        udb.commit()

                    dur = (time.perf_counter() - t_s) * 1000.0
                    _update_checkpoint(
                        stage="evidence_validation",
                        stage_status="COMPLETED",
                        stage_start_iso=s_iso,
                        stage_duration_ms=dur,
                        mark_checkpoint=True,
                    )
                else:
                    verified_findings = list(analysis_payload.get("verified_findings") or [])
                    coverage = dict(analysis_payload.get("coverage") or {})
                    coverage_markdown = str(analysis_payload.get("coverage_markdown") or "")

                if _check_cancelled():
                    return self._finalize_cancelled(sf, job_id)

                # ---------------------------------------------------------------
                # STAGE 6: SECTIONED REPORT GENERATION (checkpointed per section)
                # ---------------------------------------------------------------
                t_rep = time.perf_counter()
                rep_iso = _utc_iso()
                with sf() as rdb:
                    j = rdb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                    assert j is not None
                    sections = _init_sections_state(j.report_sections_json)
                    j.report_sections_json = sections
                    rdb.commit()

                _update_checkpoint(stage="report_generation", stage_status="RUNNING", stage_start_iso=rep_iso)

                agent_reports = analysis_payload.get("agent_reports") or {}
                any_section_failed = False

                for idx, sec in enumerate(sections):
                    if _check_cancelled():
                        return self._finalize_cancelled(sf, job_id)

                    sec_key = sec["key"]
                    sec_title = sec["title"]
                    if sec.get("status") == "COMPLETED" and (sec.get("content") or "").strip():
                        # Preserve already completed section on resume/retry!
                        continue

                    sec["status"] = "RUNNING"
                    sec["error_type"] = None
                    sec["error_message"] = None
                    metrics["current_section"] = sec_title
                    with sf() as udb:
                        j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                        assert j is not None
                        sections[idx] = sec
                        j.report_sections_json = list(sections)
                        j.metrics_json = dict(metrics)
                        udb.commit()

                    sec_t0 = time.perf_counter()
                    sec_start_iso = _utc_iso()
                    payload = _build_section_prompt(
                        section_key=sec_key,
                        section_title=sec_title,
                        repository=repo_full,
                        branch=branch,
                        commit_sha=commit_sha,
                        user_prompt=job_prompt,
                        discovery=discovery_payload,
                        overview=overview,
                        retrieved_files=retrieved_files,
                        agent_reports=agent_reports,
                        findings=verified_findings,
                        coverage=coverage,
                    )

                    sec_content, sec_model, sec_retries, sec_err = _invoke_llm_section(
                        llm_client,
                        payload,
                    )
                    sec_dur = (time.perf_counter() - sec_t0) * 1000.0
                    sec["duration_ms"] = round(sec_dur, 2)
                    sec["retry_count"] = int(sec.get("retry_count", 0)) + sec_retries
                    sec["model"] = sec_model or effective_model

                    if sec_err is None and sec_content:
                        sec["status"] = "COMPLETED"
                        sec["content"] = sec_content
                        _log_job_event(
                            job_id=job_id, repository=repo_full, branch=branch, commit_sha=commit_sha,
                            stage="report_generation", agent_name=sec_key, provider=active_provider,
                            model=sec["model"], started_at=sec_start_iso, completed_at=_utc_iso(),
                            duration_ms=sec_dur, retry_count=sec["retry_count"],
                        )
                    else:
                        any_section_failed = True
                        sec["status"] = "FAILED"
                        sec["error_type"] = type(sec_err).__name__ if sec_err else "EmptySectionError"
                        sec["error_message"] = str(sec_err) if sec_err else "LLM returned empty content."
                        _log_job_event(
                            job_id=job_id, repository=repo_full, branch=branch, commit_sha=commit_sha,
                            stage="report_generation", agent_name=sec_key, provider=active_provider,
                            model=sec["model"], started_at=sec_start_iso, completed_at=_utc_iso(),
                            duration_ms=sec_dur, retry_count=sec["retry_count"],
                            error_type=sec["error_type"], error_message=sec["error_message"],
                            level=logging.WARNING,
                        )

                    sections[idx] = sec
                    completed_cnt = sum(1 for s in sections if s.get("status") == "COMPLETED")
                    failed_cnt = sum(1 for s in sections if s.get("status") == "FAILED")
                    metrics["completed_report_sections"] = completed_cnt
                    metrics["failed_report_sections"] = failed_cnt

                    provisional_report = _assemble_consolidated_report(
                        repository=repo_full,
                        branch=branch,
                        commit_sha=commit_sha,
                        sections=sections,
                        coverage_markdown=coverage_markdown,
                        job_status="RUNNING",
                    )

                    with sf() as udb:
                        j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                        assert j is not None
                        j.report_sections_json = copy.deepcopy(sections)
                        j.final_report = provisional_report
                        j.metrics_json = copy.deepcopy(metrics)
                        self._sync_linked_message(udb, j)
                        udb.commit()
                        udb.refresh(j)
                        _append_job_event(
                            udb,
                            j,
                            "section_update",
                            {"section": sec, "job": serialize_job(j)},
                        )

                rep_dur = (time.perf_counter() - t_rep) * 1000.0
                metrics["current_section"] = None
                rep_stage_status = "PARTIAL" if any_section_failed else "COMPLETED"
                _update_checkpoint(
                    stage="report_generation",
                    stage_status=rep_stage_status,
                    stage_start_iso=rep_iso,
                    stage_duration_ms=rep_dur,
                    error_type="SectionGenerationError" if any_section_failed else None,
                    error_message=(
                        f"{sum(1 for s in sections if s.get('status') == 'FAILED')} report section(s) failed; completed sections preserved."
                        if any_section_failed
                        else None
                    ),
                    mark_checkpoint=True,
                )

                # ---------------------------------------------------------------
                # STAGE 7: REPORT PERSISTENCE
                # ---------------------------------------------------------------
                t_per = time.perf_counter()
                per_iso = _utc_iso()
                _update_checkpoint(stage="persistence", stage_status="RUNNING", stage_start_iso=per_iso)

                is_partial = (
                    any_section_failed
                    or bool(failed_agents)
                    or coverage.get("status") == "PARTIAL"
                )
                completed_count = sum(1 for s in sections if s.get("status") == "COMPLETED")
                if completed_count == 0 and any_section_failed:
                    terminal_status = "FAILED"
                elif is_partial:
                    terminal_status = "PARTIAL"
                else:
                    terminal_status = "COMPLETED"

                final_report = _assemble_consolidated_report(
                    repository=repo_full,
                    branch=branch,
                    commit_sha=commit_sha,
                    sections=sections,
                    coverage_markdown=coverage_markdown,
                    job_status=terminal_status,
                )

                with sf() as udb:
                    j = udb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                    assert j is not None
                    j.final_report = final_report
                    j.status = terminal_status
                    j.current_stage = "persistence"
                    j.last_completed_checkpoint = "persistence" if terminal_status == "COMPLETED" else j.last_completed_checkpoint
                    j.completed_at = _now_dt()
                    if any_section_failed:
                        failed_titles = [s["title"] for s in sections if s.get("status") == "FAILED"]
                        j.error_code = "PARTIAL_REPORT"
                        j.error_message = (
                            f"Partial report delivered. Failed section(s): {', '.join(failed_titles)}."
                        )
                    elif failed_agents:
                        j.error_code = "PARTIAL_AGENTS"
                        j.error_message = "; ".join(f"{a['agent']}: {a['error_message']}" for a in failed_agents)
                    else:
                        j.error_code = None
                        j.error_message = None

                    per_dur = (time.perf_counter() - t_per) * 1000.0
                    st = _init_stage_states(j.stage_states_json)
                    st["persistence"] = {
                        "status": "COMPLETED",
                        "started_at": per_iso,
                        "completed_at": _utc_iso(),
                        "duration_ms": round(per_dur, 2),
                        "retry_count": 0,
                        "error_type": None,
                        "error_message": None,
                    }
                    j.stage_states_json = copy.deepcopy(st)
                    timings["persistence"] = round(per_dur, 2)
                    metrics["stage_timings_ms"] = dict(timings)
                    j.metrics_json = copy.deepcopy(metrics)

                    self._sync_linked_message(udb, j)

                    if j.persist_repo_context and commit_sha:
                        ctx_rec = (
                            udb.query(ConversationRepositoryContextRecord)
                            .filter(ConversationRepositoryContextRecord.conversation_id == j.conversation_id)
                            .first()
                        )
                        if ctx_rec is None:
                            ctx_rec = ConversationRepositoryContextRecord(
                                conversation_id=j.conversation_id,
                                user_id=j.user_id,
                                repository_full_name=repo_full,
                                default_branch=branch,
                                selected_branch=branch,
                                last_inspected_commit=commit_sha,
                            )
                            udb.add(ctx_rec)
                        else:
                            ctx_rec.repository_full_name = repo_full
                            ctx_rec.default_branch = branch
                            ctx_rec.selected_branch = branch
                            ctx_rec.last_inspected_commit = commit_sha

                    udb.commit()
                    udb.refresh(j)
                    snap = serialize_job(j)
                    _append_job_event(udb, j, f"job_{terminal_status.lower()}", {"job": snap})
                    _log_job_event(
                        job_id=job_id, repository=repo_full, branch=branch, commit_sha=commit_sha,
                        stage=terminal_status, provider=active_provider, model=effective_model,
                        duration_ms=per_dur,
                    )
                    return snap

        except Exception as exc:
            _log_job_event(
                job_id=job_id, repository=repo_full, branch=branch, stage="FAILED",
                provider=active_provider, model=effective_model,
                error_type=type(exc).__name__, error_message=str(exc), level=logging.ERROR,
            )
            with sf() as edb:
                j = edb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
                if j is None:
                    return {"error": str(exc)}
                has_sections = any(s.get("status") == "COMPLETED" for s in (j.report_sections_json or []))
                j.status = "PARTIAL" if has_sections else "FAILED"
                j.error_code = type(exc).__name__
                j.error_message = str(exc)
                j.completed_at = _now_dt()
                self._sync_linked_message(edb, j)
                edb.commit()
                edb.refresh(j)
                snap = serialize_job(j)
                _append_job_event(edb, j, "job_failed", {"job": snap})
                return snap

    def _finalize_cancelled(self, sf: sessionmaker[Session], job_id: str) -> dict[str, Any]:
        with sf() as cdb:
            j = cdb.query(RepositoryInspectionJobRecord).filter(RepositoryInspectionJobRecord.id == job_id).first()
            if j is None:
                return {"error": "Job not found"}
            j.status = "CANCELLED"
            j.completed_at = _now_dt()
            self._sync_linked_message(cdb, j)
            cdb.commit()
            cdb.refresh(j)
            snap = serialize_job(j)
            _append_job_event(cdb, j, "job_cancelled", {"job": snap})
            return snap


def recover_orphaned_inspection_jobs(session_factory: sessionmaker[Session] | None = None) -> int:
    """On backend startup, mark interrupted RUNNING/PENDING jobs as resumable PARTIAL/FAILED without losing checkpoints."""
    ensure_inspection_tables()
    sf = session_factory or get_session_factory()
    recovered = 0
    try:
        with sf() as db:
            orphaned = (
                db.query(RepositoryInspectionJobRecord)
                .filter(RepositoryInspectionJobRecord.status.in_(("RUNNING", "PENDING")))
                .all()
            )
            for j in orphaned:
                ckpt = j.last_completed_checkpoint or "start"
                has_progress = bool(j.last_completed_checkpoint) or any(
                    s.get("status") == "COMPLETED" for s in (j.report_sections_json or [])
                )
                j.status = "PARTIAL" if has_progress else "FAILED"
                j.error_code = "SERVER_RESTARTED"
                j.error_message = (
                    f"Interrupted by server restart during `{j.current_stage}`. "
                    f"Last completed checkpoint: `{ckpt}`. Ready to resume."
                )
                j.completed_at = _now_dt()
                st = _init_stage_states(j.stage_states_json)
                cur = st.get(j.current_stage)
                if cur and cur.get("status") == "RUNNING":
                    cur["status"] = "FAILED"
                    cur["error_type"] = "SERVER_RESTARTED"
                    cur["error_message"] = j.error_message
                    cur["completed_at"] = _utc_iso()
                j.stage_states_json = st
                recovered += 1
                _append_job_event(db, j, "job_interrupted", {"job": serialize_job(j)})
            if recovered:
                db.commit()
    except Exception as exc:
        logger.warning("Failed to recover orphaned inspection jobs: %s", exc)
    return recovered


_global_job_manager = InspectionJobManager()


def get_inspection_job_manager() -> InspectionJobManager:
    return _global_job_manager
