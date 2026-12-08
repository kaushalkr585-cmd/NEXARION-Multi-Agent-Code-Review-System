"""Milestone 1 regression & feature tests for robust GitHub retrieval and /api/v1 endpoints."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from code_review.db.database import get_db
from code_review.db.models import UserRecord
from code_review.github.access_guard import GitHubAccessGuard, grant_scope
from code_review.github.cache import get_github_cache
from code_review.github.chat_orchestrator import _format_tool_evidence_for_synthesis
from code_review.github.mode_router import REPO_INSPECTION_SCOPED_TOOLS
from code_review.github.service import (
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubService,
)
from code_review.web.app import app
from code_review.web.auth import create_access_token


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    yield from get_db()


@pytest.fixture(autouse=True)
def clear_github_cache() -> Generator[None, None, None]:
    get_github_cache().clear()
    yield
    get_github_cache().clear()


@pytest.fixture
def m1_user(db_session: Session) -> UserRecord:
    email = "milestone1_user@nexarion.dev"
    user = db_session.query(UserRecord).filter_by(email=email).first()
    if not user:
        user = UserRecord(
            id=str(uuid.uuid4()),
            email=email,
            name="Milestone One Tester",
            github_connected=True,
            github_token="ghp_milestone1_secret_token_xyz",
        )
        db_session.add(user)
    else:
        user.github_connected = True
        user.github_token = "ghp_milestone1_secret_token_xyz"
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def m1_headers(m1_user: UserRecord) -> dict[str, str]:
    token = create_access_token({"sub": m1_user.id, "email": m1_user.email})
    return {"Authorization": f"Bearer {token}"}


def _allow_all_grant(user: UserRecord | None = None) -> Any:
    return GitHubAccessGuard.authorize_explicit_rest_operation(
        db=None,
        user=user,
        operation="get_repository_details",
        allowed_operations={
            "get_repository_details",
            "get_repository_tree",
            "fetch_file",
            "get_commit_history",
            "get_commit_details",
            "compare_commits",
        },
        repository="octo/demo",
        require_connected=False,
        reason="Milestone 1 unit test",
    )


class TestGitHubServiceResilienceAndHashing:
    def test_get_json_retries_transient_502_then_succeeds(self, m1_user: UserRecord) -> None:
        calls: list[int] = []

        class _FakeClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> _FakeClient:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def get(self, url: str, **kwargs: Any) -> httpx.Response:
                calls.append(1)
                if len(calls) < 3:
                    return httpx.Response(502, text="Bad Gateway")
                return httpx.Response(200, json={"ok": True, "attempts": len(calls)})

        svc = GitHubService("tok_test", access_grant=_allow_all_grant(m1_user), bound_user=m1_user)
        with (
            patch("code_review.github.service.httpx.Client", _FakeClient),
            patch("code_review.github.service.time.sleep") as mock_sleep,
        ):
            payload = svc._get_json("https://api.github.com/repos/octo/demo", context_msg="retry")

        assert payload == {"ok": True, "attempts": 3}
        assert len(calls) == 3
        assert mock_sleep.call_count == 2

    def test_get_json_does_not_retry_401_or_404(self, m1_user: UserRecord) -> None:
        calls: list[int] = []

        class _FakeClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> _FakeClient:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def get(self, url: str, **kwargs: Any) -> httpx.Response:
                calls.append(1)
                return httpx.Response(404 if len(calls) == 1 else 401, text="Nope")

        svc = GitHubService("tok_test", access_grant=_allow_all_grant(m1_user), bound_user=m1_user)
        with (
            patch("code_review.github.service.httpx.Client", _FakeClient),
            patch("code_review.github.service.time.sleep") as mock_sleep,
        ):
            with pytest.raises(GitHubNotFoundError):
                svc._get_json("https://api.github.com/repos/octo/missing")
            with pytest.raises(GitHubAuthError):
                svc._get_json("https://api.github.com/repos/octo/unauthorized")

        assert len(calls) == 2
        assert mock_sleep.call_count == 0

    def test_fetch_file_computes_sha256_before_truncation(self, m1_user: UserRecord) -> None:
        raw_text = "const x = 1;\n" * 400
        raw_bytes = raw_text.encode("utf-8")
        expected_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        b64_content = base64.b64encode(raw_bytes).decode("ascii")

        grant = _allow_all_grant(m1_user)
        svc = GitHubService("tok_test", access_grant=grant, bound_user=m1_user)
        with (
            grant_scope(grant),
            patch.object(
                svc,
                "_get_json",
                return_value={
                    "sha": "blobsha123",
                    "size": len(raw_bytes),
                    "encoding": "base64",
                    "content": b64_content,
                    "html_url": "https://github.com/octo/demo/blob/main/src/index.ts",
                },
            ),
        ):
            res = svc.fetch_file("octo", "demo", "src/index.ts", ref="main", max_bytes=3000)

        assert res["truncated"] is True
        assert len(res["content"]) == 3000
        assert res["sha"] == "blobsha123"
        assert res["sha256"] == expected_sha256

    def test_commit_history_pagination_and_contributor_summary(self, m1_user: UserRecord) -> None:
        page1 = [
            {
                "sha": f"aaa{i:04d}",
                "commit": {
                    "message": f"feat: change {i}\n\ndetails",
                    "author": {"name": "Alice", "date": f"2026-12-0{(i % 8) + 1}T10:00:00Z"},
                },
                "author": {"login": "alice-dev"},
                "html_url": f"https://github.com/octo/demo/commit/aaa{i:04d}",
                "parents": [{"sha": "000"}],
            }
            for i in range(100)
        ]
        page2 = [
            {
                "sha": f"bbb{i:04d}",
                "commit": {
                    "message": f"fix: patch {i}",
                    "author": {"name": "Bob", "date": f"2026-11-2{i % 9}T09:00:00Z"},
                },
                "author": {"login": "bob-dev"},
                "html_url": f"https://github.com/octo/demo/commit/bbb{i:04d}",
                "parents": [{"sha": "000"}],
            }
            for i in range(25)
        ]

        captured_params: list[dict[str, Any]] = []

        def _fake_get_json(url: str, *, params: dict[str, Any] | None = None, **kwargs: Any) -> Any:
            captured_params.append(dict(params or {}))
            if (params or {}).get("page") == 1:
                return page1
            return page2

        grant = _allow_all_grant(m1_user)
        svc = GitHubService("tok_test", access_grant=grant, bound_user=m1_user)
        with (
            grant_scope(grant),
            patch.object(svc, "_get_json", side_effect=_fake_get_json),
        ):
            summary = svc.summarize_commit_history("octo", "demo", branch="main", limit=150)

        assert len(captured_params) == 2
        assert captured_params[0]["page"] == 1
        assert captured_params[1]["page"] == 2
        assert summary["total_returned"] == 125
        assert summary["has_more"] is False
        assert summary["contributors"][0]["author"] == "Alice"
        assert summary["contributors"][0]["commit_count"] == 100
        assert summary["contributors"][1]["commit_count"] == 25
        assert summary["date_range"]["latest"] is not None
        assert summary["date_range"]["earliest"] is not None


class TestModeRoutingAndSynthesisWiring:
    def test_compare_commits_allowed_in_repo_inspection_scope(self) -> None:
        assert "compare_commits" in REPO_INSPECTION_SCOPED_TOOLS
        assert "get_commit_history" in REPO_INSPECTION_SCOPED_TOOLS
        assert "get_commit_details" in REPO_INSPECTION_SCOPED_TOOLS

    def test_format_tool_evidence_includes_commit_history_and_compare(self) -> None:
        tool_messages = [
            {
                "role": "tool",
                "name": "get_commit_history",
                "content": json.dumps(
                    [
                        {
                            "sha": "1234567890",
                            "short_sha": "1234567",
                            "author": "Alice",
                            "date": "2026-12-01T00:00:00Z",
                            "message": "perf: optimize bundle chunks",
                        }
                    ]
                ),
            },
            {
                "role": "tool",
                "name": "compare_commits",
                "content": json.dumps({"status": "ahead", "ahead_by": 2, "commits": []}),
            },
        ]
        evidence, _ = _format_tool_evidence_for_synthesis(tool_messages)
        assert "Commit History (1 commits retrieved)" in evidence
        assert "`1234567`" in evidence
        assert "Tool `compare_commits`" in evidence


class TestV1RepositoryEndpoints:
    def test_v1_endpoints_require_auth(self, client: TestClient) -> None:
        resp = client.get("/api/v1/repositories/octo/demo/analyze-tree")
        assert resp.status_code == 401

    def test_v1_analyze_tree_commits_compare_and_file(
        self,
        client: TestClient,
        m1_headers: dict[str, str],
    ) -> None:
        fake_details = {
            "full_name": "octo/demo",
            "default_branch": "main",
            "visibility": "public",
            "html_url": "https://github.com/octo/demo",
        }
        fake_tree = {
            "repository": "octo/demo",
            "ref": "main",
            "sha": "deadbeef123",
            "truncated": False,
            "fallback_used": False,
            "total_unfiltered": 4,
            "excluded_summary": {},
            "entries": [
                {"path": "README.md", "type": "blob", "sha": "s1", "size": 50},
                {"path": "frontend/package.json", "type": "blob", "sha": "s2", "size": 120},
                {"path": "frontend/src/App.tsx", "type": "blob", "sha": "s3", "size": 300},
                {"path": "backend/main.py", "type": "blob", "sha": "s4", "size": 250},
            ],
        }
        fake_commits_summary = {
            "repository": "octo/demo",
            "branch": "main",
            "page": 1,
            "per_page": 30,
            "total_returned": 1,
            "has_more": False,
            "date_range": {"latest": "2026-12-01T12:00:00Z", "earliest": "2026-12-01T12:00:00Z"},
            "contributors": [{"author": "Alice", "author_login": "alice", "commit_count": 1, "latest_commit_date": "2026-12-01T12:00:00Z"}],
            "commits": [{"sha": "abc1234567", "short_sha": "abc1234", "message": "init", "author": "Alice", "date": "2026-12-01T12:00:00Z"}],
        }
        fake_commit_detail = {
            "sha": "abc1234567",
            "message": "init",
            "author": "Alice",
            "stats": {"total": 5, "additions": 5, "deletions": 0},
            "files": [{"filename": "backend/main.py", "status": "added", "additions": 5, "deletions": 0, "patch": "+print('hi')"}],
        }
        fake_compare = {
            "status": "ahead",
            "ahead_by": 1,
            "behind_by": 0,
            "total_commits": 1,
            "commits": [{"sha": "abc1234", "message": "init", "author": "Alice"}],
            "files": [],
        }
        fake_file = {
            "path": "README.md",
            "sha": "s1",
            "sha256": hashlib.sha256(b"# Demo\n").hexdigest(),
            "size": 7,
            "html_url": "https://github.com/octo/demo/blob/main/README.md",
            "line_count": 1,
            "truncated": False,
            "content": "# Demo\n",
        }

        with (
            patch.object(GitHubService, "get_repository_details", return_value=fake_details),
            patch.object(GitHubService, "get_repository_tree", return_value=fake_tree),
            patch.object(GitHubService, "summarize_commit_history", return_value=fake_commits_summary),
            patch.object(GitHubService, "get_commit_details", return_value=fake_commit_detail),
            patch.object(GitHubService, "compare_commits", return_value=fake_compare),
            patch.object(GitHubService, "fetch_file", return_value=fake_file),
        ):
            r_tree = client.get("/api/v1/repositories/octo/demo/analyze-tree", headers=m1_headers)
            assert r_tree.status_code == 200
            tree_body = r_tree.json()
            assert tree_body["repository"] == "octo/demo"
            assert tree_body["total_indexed_files"] == 4
            assert "Backend" in tree_body["detected_layers"]
            assert "Frontend" in tree_body["detected_layers"]
            assert "ghp_milestone1_secret_token_xyz" not in r_tree.text

            r_commits = client.get(
                "/api/v1/repositories/octo/demo/commits?branch=main&limit=30",
                headers=m1_headers,
            )
            assert r_commits.status_code == 200
            assert r_commits.json()["contributors"][0]["author"] == "Alice"

            r_commit_one = client.get(
                "/api/v1/repositories/octo/demo/commits/abc1234567",
                headers=m1_headers,
            )
            assert r_commit_one.status_code == 200
            assert r_commit_one.json()["sha"] == "abc1234567"

            r_compare = client.get(
                "/api/v1/repositories/octo/demo/compare?base=main&head=feature",
                headers=m1_headers,
            )
            assert r_compare.status_code == 200
            assert r_compare.json()["ahead_by"] == 1

            r_file = client.get(
                "/api/v1/repositories/octo/demo/file?path=README.md",
                headers=m1_headers,
            )
            assert r_file.status_code == 200
            assert r_file.json()["sha256"] == fake_file["sha256"]
