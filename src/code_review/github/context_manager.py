"""Commit-bound RepositoryContextManager for cross-turn and multi-agent sharing."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from code_review.github.discovery import classify_file_layer
from code_review.github.verification import FileVerificationTracker, InspectionStatus


@dataclass
class RepositoryContext:
    """Shared verified state for a single (cache_scope, repository, branch, commit_sha)."""

    cache_scope: str
    repository: str
    branch: str
    commit_sha: str | None
    overview: dict[str, Any] = field(default_factory=dict)
    tree_entries: list[dict[str, Any]] = field(default_factory=list)
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    manifests: dict[str, str] = field(default_factory=dict)
    failed_files: dict[str, str] = field(default_factory=dict)
    skipped_files: dict[str, str] = field(default_factory=dict)
    tracker: FileVerificationTracker | None = None
    inspection_status: InspectionStatus = InspectionStatus.DISCOVERING
    agent_reports: dict[str, dict[str, Any]] = field(default_factory=dict)
    validated_findings: list[dict[str, Any]] = field(default_factory=list)
    coverage_validation: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def ensure_tracker(self) -> FileVerificationTracker:
        if self.tracker is None:
            self.tracker = FileVerificationTracker(
                self.repository,
                self.branch,
                self.commit_sha,
            )
        return self.tracker

    def store_retrieved_file(
        self,
        path: str,
        *,
        content: str,
        blob_sha: str = "",
        size: int | None = None,
        truncated: bool = False,
    ) -> None:
        norm = path.replace("\\", "/").strip("/")
        self.files[norm] = {
            "path": norm,
            "content": content,
            "sha": blob_sha,
            "size": size if size is not None else len(content),
            "truncated": bool(truncated),
            "layer": classify_file_layer(norm),
        }
        self.ensure_tracker().record_retrieved(
            norm,
            content=content,
            blob_sha=blob_sha,
            size=size,
            truncated=truncated,
        )
        self.updated_at = time.time()

    def store_failed_file(self, path: str, reason: str) -> None:
        norm = path.replace("\\", "/").strip("/")
        self.failed_files[norm] = reason
        self.ensure_tracker().record_retrieval_failure(norm, reason)
        self.updated_at = time.time()

    def mark_inspected(self, path: str) -> bool:
        self.updated_at = time.time()
        return self.ensure_tracker().record_inspected(path)

    def mark_analysed(self, path: str, agent_id: str) -> bool:
        self.updated_at = time.time()
        return self.ensure_tracker().record_analysed(path, agent_id)


class RepositoryContextManager:
    """Thread-safe LRU cache of commit-bound RepositoryContext objects.

    Keyed strictly by `(cache_scope, owner/repo, branch, commit_sha)` so user/auth
    boundaries are never crossed and any new commit automatically invalidates stale
    file contents on the previous commit.
    """

    def __init__(self, max_contexts: int = 32, ttl_seconds: float = 1800.0) -> None:
        self._lock = threading.RLock()
        self._max_contexts = max_contexts
        self._ttl_seconds = ttl_seconds
        self._contexts: OrderedDict[tuple[str, str, str, str], RepositoryContext] = OrderedDict()

    @staticmethod
    def _normalize_key(
        cache_scope: str | None,
        repository: str,
        branch: str,
        commit_sha: str | None,
    ) -> tuple[str, str, str, str]:
        return (
            str(cache_scope or "public"),
            repository.strip().lower(),
            (branch or "main").strip(),
            (commit_sha or "HEAD").strip(),
        )

    def get_context(
        self,
        *,
        cache_scope: str | None,
        repository: str,
        branch: str,
        commit_sha: str | None = None,
    ) -> RepositoryContext | None:
        key = self._normalize_key(cache_scope, repository, branch, commit_sha)
        now = time.time()
        with self._lock:
            ctx = self._contexts.get(key)
            if ctx is None:
                return None
            if (now - ctx.updated_at) > self._ttl_seconds:
                self._contexts.pop(key, None)
                return None
            self._contexts.move_to_end(key)
            return ctx

    def get_or_create(
        self,
        *,
        cache_scope: str | None,
        repository: str,
        branch: str,
        commit_sha: str | None = None,
    ) -> RepositoryContext:
        key = self._normalize_key(cache_scope, repository, branch, commit_sha)
        now = time.time()
        with self._lock:
            existing = self._contexts.get(key)
            if existing is not None and (now - existing.updated_at) <= self._ttl_seconds:
                self._contexts.move_to_end(key)
                return existing

            # Commit changed for same (scope, repo, branch): drop superseded commit snapshots.
            if commit_sha:
                stale_keys = [
                    k
                    for k in self._contexts
                    if k[0] == key[0] and k[1] == key[1] and k[2] == key[2] and k[3] != key[3]
                ]
                for sk in stale_keys:
                    self._contexts.pop(sk, None)

            ctx = RepositoryContext(
                cache_scope=key[0],
                repository=repository.strip(),
                branch=key[2],
                commit_sha=commit_sha,
            )
            ctx.ensure_tracker()
            self._contexts[key] = ctx
            while len(self._contexts) > self._max_contexts:
                self._contexts.popitem(last=False)
            return ctx

    def invalidate_repo(self, repository: str, *, cache_scope: str | None = None) -> int:
        repo_norm = repository.strip().lower()
        with self._lock:
            keys = [
                k
                for k in self._contexts
                if k[1] == repo_norm and (cache_scope is None or k[0] == str(cache_scope))
            ]
            for k in keys:
                self._contexts.pop(k, None)
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._contexts.clear()


_global_repo_context_manager = RepositoryContextManager()


def get_repo_context_manager() -> RepositoryContextManager:
    """Return the shared process-wide commit-bound RepositoryContextManager."""
    return _global_repo_context_manager
