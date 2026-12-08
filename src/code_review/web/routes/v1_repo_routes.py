"""Versioned v1 REST endpoints for repository tree, discovery, commits, and diffs."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from code_review.audit import build_project_intelligence_from_github
from code_review.db.database import get_db
from code_review.db.models import UserRecord
from code_review.github.access_guard import (
    GitHubAccessGuard,
    grant_scope,
    sanitize_audit_text,
)
from code_review.github.auth_resolver import ResolvedGitHubAuth, resolve_user_github_context
from code_review.github.discovery import detect_technologies, summarize_repository_discovery
from code_review.github.service import (
    GitHubAccessDeniedError,
    GitHubApiError,
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubService,
)
from code_review.web.auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/repositories", tags=["Repository Intelligence v1"])


def _translate_github_error(exc: Exception, *, connected: bool) -> HTTPException:
    if isinstance(exc, GitHubAccessDeniedError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "GITHUB_ACCESS_DENIED", "message": sanitize_audit_text(str(exc))},
        )
    if isinstance(exc, GitHubAuthError):
        hint = (
            ""
            if connected
            else " Connect your GitHub account to access private repositories."
        )
        return HTTPException(
            status_code=exc.status_code if exc.status_code in (401, 403) else status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": exc.error_code or "GITHUB_AUTH_ERROR",
                "message": sanitize_audit_text(f"{exc}{hint}"),
            },
        )
    if isinstance(exc, GitHubNotFoundError):
        hint = (
            ""
            if connected
            else " If this repository is private, connect your GitHub account first."
        )
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error_code": "GITHUB_NOT_FOUND",
                "message": sanitize_audit_text(f"{exc}{hint}"),
            },
        )
    if isinstance(exc, GitHubRateLimitError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "error_code": "GITHUB_RATE_LIMIT",
                "message": sanitize_audit_text(str(exc)),
            },
        )
    if isinstance(exc, GitHubApiError):
        code = exc.status_code if 400 <= exc.status_code < 600 else status.HTTP_502_BAD_GATEWAY
        return HTTPException(
            status_code=code,
            detail={
                "error_code": exc.error_code or "GITHUB_API_ERROR",
                "message": sanitize_audit_text(str(exc)),
            },
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={
            "error_code": "GITHUB_UNEXPECTED_ERROR",
            "message": sanitize_audit_text(f"Repository request failed: {exc}"),
        },
    )


def _open_guarded_github_service(
    *,
    db: Session,
    user: UserRecord,
    owner: str,
    repo: str,
    operation: str,
    allowed_operations: set[str],
    reason: str,
) -> tuple[GitHubService, Any, ResolvedGitHubAuth]:
    resolved = resolve_user_github_context(db, user)
    if resolved.connection_status in ("expired", "revoked"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "GITHUB_TOKEN_EXPIRED",
                "message": "Your GitHub authorization has expired or was revoked. Please reconnect GitHub.",
            },
        )
    repo_slug = f"{owner.strip()}/{repo.strip()}"
    try:
        grant = GitHubAccessGuard.authorize_explicit_rest_operation(
            db=db,
            user=user,
            operation=operation,
            allowed_operations=allowed_operations,
            repository=repo_slug,
            require_connected=False,
            reason=reason,
        )
    except GitHubAccessDeniedError as exc:
        raise _translate_github_error(exc, connected=resolved.connected) from exc

    service = GitHubService(
        resolved.token,
        cache_scope=resolved.cache_scope,
        access_grant=grant,
        bound_user=user,
        db=db,
    )
    return service, grant, resolved


@router.get("/{owner}/{repo}/analyze-tree")
def analyze_repository_tree(
    owner: str,
    repo: str,
    branch: str | None = Query(default=None, max_length=255),
    ref: str | None = Query(default=None, max_length=255),
    recursive: bool = Query(default=True),
    max_entries: int = Query(default=5000, ge=1, le=20000),
    include_entries: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Retrieve complete repository tree metadata, layer distribution, and detected stack."""
    service, grant, resolved = _open_guarded_github_service(
        db=db,
        user=user,
        owner=owner,
        repo=repo,
        operation="get_repository_tree",
        allowed_operations={"get_repository_details", "get_repository_tree"},
        reason="v1 REST repository tree analysis",
    )
    with grant_scope(grant):
        try:
            details = service.get_repository_details(owner, repo)
            target_ref = (branch or ref or details.get("default_branch") or "main").strip()
            tree = service.get_repository_tree(
                owner,
                repo,
                ref=target_ref,
                recursive=recursive,
                max_entries=max_entries,
            )
        except Exception as exc:
            raise _translate_github_error(exc, connected=resolved.connected) from exc

    entries = tree.get("entries") or []
    discovery = summarize_repository_discovery(entries)
    blob_paths = discovery["all_blob_paths"]
    tech = detect_technologies(blob_paths)

    return {
        "repository": details.get("full_name") or f"{owner}/{repo}",
        "html_url": details.get("html_url", ""),
        "visibility": details.get("visibility", "public"),
        "default_branch": details.get("default_branch") or "main",
        "branch": tree.get("ref") or target_ref,
        "head_sha": tree.get("sha"),
        "empty": bool(tree.get("empty", False)),
        "tree_truncated": bool(tree.get("truncated", False)),
        "fallback_used": bool(tree.get("fallback_used", False)),
        "total_indexed_files": len(blob_paths),
        "total_unfiltered": int(tree.get("total_unfiltered", len(blob_paths))),
        "excluded_summary": tree.get("excluded_summary", {}),
        "detected_layers": discovery["detected_layers"],
        "layer_counts": discovery["layer_counts"],
        "languages": discovery["languages"],
        "tech_stack": tech.get("flat", []),
        "tech_stack_detailed": tech.get("by_category", {}),
        "application_roots": discovery["application_roots"],
        "manifest_paths": discovery["manifest_paths"],
        "top_level_directories": discovery["top_level_directories"],
        "root_files": discovery["root_files"],
        "entries": entries if include_entries else [],
    }


@router.get("/{owner}/{repo}/commits")
def list_repository_commits(
    owner: str,
    repo: str,
    branch: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=30, ge=1, le=250),
    page: int = Query(default=1, ge=1),
    per_page: int | None = Query(default=None, ge=1, le=100),
    author: str | None = Query(default=None, max_length=255),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Retrieve paginated commit history and contributor summary for a repository."""
    service, grant, resolved = _open_guarded_github_service(
        db=db,
        user=user,
        owner=owner,
        repo=repo,
        operation="get_commit_history",
        allowed_operations={"get_commit_history"},
        reason="v1 REST repository commit history",
    )
    with grant_scope(grant):
        try:
            return service.summarize_commit_history(
                owner,
                repo,
                branch=branch,
                limit=limit,
                page=page,
                per_page=per_page,
                author=author,
            )
        except Exception as exc:
            raise _translate_github_error(exc, connected=resolved.connected) from exc


@router.get("/{owner}/{repo}/commits/{sha}")
def get_repository_commit(
    owner: str,
    repo: str,
    sha: str,
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Retrieve commit metadata, diff stats, and redacted file patches for a specific SHA."""
    service, grant, resolved = _open_guarded_github_service(
        db=db,
        user=user,
        owner=owner,
        repo=repo,
        operation="get_commit_details",
        allowed_operations={"get_commit_details"},
        reason="v1 REST repository commit details",
    )
    with grant_scope(grant):
        try:
            return service.get_commit_details(owner, repo, sha)
        except Exception as exc:
            raise _translate_github_error(exc, connected=resolved.connected) from exc


@router.get("/{owner}/{repo}/compare")
def compare_repository_commits(
    owner: str,
    repo: str,
    base: str = Query(..., min_length=1, max_length=255),
    head: str = Query(..., min_length=1, max_length=255),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Compare two commits, branches, or tags in a repository."""
    service, grant, resolved = _open_guarded_github_service(
        db=db,
        user=user,
        owner=owner,
        repo=repo,
        operation="compare_commits",
        allowed_operations={"compare_commits"},
        reason="v1 REST repository commit compare",
    )
    with grant_scope(grant):
        try:
            return service.compare_commits(owner, repo, base, head)
        except Exception as exc:
            raise _translate_github_error(exc, connected=resolved.connected) from exc


@router.get("/{owner}/{repo}/file")
def get_repository_file(
    owner: str,
    repo: str,
    path: str = Query(..., min_length=1, max_length=512),
    ref: str | None = Query(default=None, max_length=255),
    max_bytes: int = Query(default=120000, ge=1024, le=204800),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Retrieve a single non-sensitive repository file with SHA-256 content digest."""
    service, grant, resolved = _open_guarded_github_service(
        db=db,
        user=user,
        owner=owner,
        repo=repo,
        operation="fetch_file",
        allowed_operations={"fetch_file"},
        reason="v1 REST repository file fetch",
    )
    with grant_scope(grant):
        try:
            return service.fetch_file(owner, repo, path, ref=ref, max_bytes=max_bytes)
        except Exception as exc:
            raise _translate_github_error(exc, connected=resolved.connected) from exc


@router.get("/{owner}/{repo}/intelligence")
def get_repository_intelligence(
    owner: str,
    repo: str,
    branch: str | None = Query(default=None, max_length=255),
    ref: str | None = Query(default=None, max_length=255),
    db: Session = Depends(get_db),
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    """Detect repository ecosystems, build targets, frameworks, and audit capabilities."""
    service, grant, resolved = _open_guarded_github_service(
        db=db,
        user=user,
        owner=owner,
        repo=repo,
        operation="get_repository_tree",
        allowed_operations={"get_repository_details", "get_repository_tree", "fetch_file"},
        reason="v1 REST project intelligence & capability matrix",
    )
    target_ref = (branch or ref or "").strip() or None
    with grant_scope(grant):
        try:
            report = build_project_intelligence_from_github(service, owner, repo, ref=target_ref)
            return report.model_dump()
        except Exception as exc:
            raise _translate_github_error(exc, connected=resolved.connected) from exc
