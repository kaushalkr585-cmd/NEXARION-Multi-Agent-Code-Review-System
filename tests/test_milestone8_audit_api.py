"""Milestone 8 tests for multi-agent AuditReport orchestration, error classification, and /api/v1/audits."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from code_review.audit import (
    AuditReport,
    classify_audit_exception,
    execute_repository_audit,
    render_audit_report_markdown,
)
from code_review.db.database import get_db
from code_review.db.models import UserRecord
from code_review.github.access_guard import GitHubAccessGuard, grant_scope
from code_review.github.explorer import RepositoryExplorer
from code_review.github.service import (
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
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


@pytest.fixture
def m8_users(db_session: Session) -> tuple[UserRecord, UserRecord]:
    def _ensure(email: str, name: str) -> UserRecord:
        u = db_session.query(UserRecord).filter_by(email=email).first()
        if not u:
            u = UserRecord(
                id=str(uuid.uuid4()),
                email=email,
                name=name,
                github_connected=True,
                github_token="ghp_milestone8_secret_token_999",
            )
            db_session.add(u)
            db_session.commit()
            db_session.refresh(u)
        return u

    return (
        _ensure("milestone8_a@nexarion.dev", "Audit Owner A"),
        _ensure("milestone8_b@nexarion.dev", "Audit Other B"),
    )


def _headers(user: UserRecord) -> dict[str, str]:
    token = create_access_token({"sub": user.id, "email": user.email})
    return {"Authorization": f"Bearer {token}"}


def _mock_repo_methods():
    raw_leaked_key = "ghp_" + "LeakedSecretToken1234567890AbCdEf"
    details = {"full_name": "octo/ragvion", "default_branch": "main", "visibility": "public"}
    tree = {
        "ref": "main",
        "sha": "deadbeef888",
        "entries": [
            {"path": "README.md", "type": "blob"},
            {"path": "frontend/package.json", "type": "blob"},
            {"path": "frontend/src/App.tsx", "type": "blob"},
            {"path": "backend/app.py", "type": "blob"},
            {"path": "backend/requirements.txt", "type": "blob"},
        ],
    }
    commits = {
        "repository": "octo/ragvion",
        "branch": "main",
        "page": 1,
        "per_page": 60,
        "total_returned": 2,
        "has_more": False,
        "date_range": {"latest": "2026-12-07T00:00:00Z", "earliest": "2026-12-01T00:00:00Z"},
        "contributors": [{"author": "Kaushal", "commit_count": 2}],
        "commits": [
            {"sha": "111222333", "short_sha": "1112223", "message": "feat: add backend", "author": "Kaushal"},
            {"sha": "444555666", "short_sha": "4445556", "message": "init frontend", "author": "Kaushal"},
        ],
    }
    fetched_files: dict[str, dict[str, Any]] = {
        "README.md": {"path": "README.md", "blocked": False, "content": "# Ragvion"},
        "frontend/package.json": {
            "path": "frontend/package.json",
            "blocked": False,
            "content": json.dumps(
                {
                    "scripts": {"build": "vite build"},
                    "dependencies": {"react": "^18.3.1", "moment": "^2.30.0"},
                    "devDependencies": {"vite": "^6.2.0"},
                }
            ),
        },
        "frontend/src/App.tsx": {
            "path": "frontend/src/App.tsx",
            "blocked": False,
            "content": "import moment from 'moment';\nexport function App() { try { return moment().format(); } catch (e) {} }\n",
        },
        "backend/app.py": {
            "path": "backend/app.py",
            "blocked": False,
            "content": (
                f'GH_KEY = "{raw_leaked_key}"\n'
                "app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_credentials=True)\n"
            ),
        },
        "backend/requirements.txt": {
            "path": "backend/requirements.txt",
            "blocked": False,
            "content": "fastapi==0.115.0\n",
        },
    }
    return details, tree, commits, fetched_files, raw_leaked_key


class TestAuditOrchestratorUnit:
    def test_execute_repository_audit_end_to_end_without_secret_leak(
        self, m8_users: tuple[UserRecord, UserRecord]
    ) -> None:
        user_a, _ = m8_users
        details, tree, commits, fetched_files, raw_leaked_key = _mock_repo_methods()

        grant = GitHubAccessGuard.authorize_explicit_rest_operation(
            db=None,
            user=user_a,
            operation="get_repository_tree",
            allowed_operations={"get_repository_details", "get_repository_tree", "get_commit_history", "fetch_file"},
            repository="octo/ragvion",
            require_connected=False,
            reason="M8 unit test",
        )
        svc = GitHubService("tok_m8", access_grant=grant, bound_user=user_a)

        with (
            grant_scope(grant),
            patch.object(GitHubService, "get_repository_details", return_value=details),
            patch.object(GitHubService, "get_repository_tree", return_value=tree),
            patch.object(GitHubService, "summarize_commit_history", return_value=commits),
            patch.object(RepositoryExplorer, "fetch_files_concurrently", return_value=fetched_files),
        ):
            report = execute_repository_audit(
                service=svc,
                owner="octo",
                repo="ragvion",
                branch="main",
                run_build=False,
                run_lighthouse=False,
                check_online_osv=False,
                use_archive_snapshot=False,
            )

        assert isinstance(report, AuditReport)
        assert report.repository == "octo/ragvion"
        assert report.commits.total_returned == 2
        assert report.intelligence.architecture_style == "fullstack_split"
        assert report.security is not None and report.security.critical_count >= 1
        assert report.bundle is not None and report.bundle.heavy_dependencies_detected
        assert report.architecture is not None and report.architecture.files_analyzed == 2

        dumped_json = report.model_dump_json()
        md = render_audit_report_markdown(report)
        assert raw_leaked_key not in dumped_json
        assert raw_leaked_key not in md
        assert "# Nexarion Engineering Audit Report: `octo/ragvion`" in md

    def test_error_category_mapping(self) -> None:
        assert classify_audit_exception(GitHubRateLimitError("429"), has_github_token=True)[0] == "GITHUB_RATE_LIMIT"
        assert classify_audit_exception(GitHubAuthError("401"), has_github_token=False)[0] == "MISSING_GITHUB_TOKEN"
        assert classify_audit_exception(GitHubAuthError("401", error_code="GITHUB_TOKEN_EXPIRED"), has_github_token=True)[0] == "GITHUB_AUTH_EXPIRED"
        assert classify_audit_exception(GitHubNotFoundError("404"), has_github_token=True)[0] == "REPO_NOT_FOUND"


class TestAuditV1RestApiLifecycle:
    def test_trigger_status_report_logs_and_user_isolation(
        self,
        client: TestClient,
        m8_users: tuple[UserRecord, UserRecord],
    ) -> None:
        user_a, user_b = m8_users
        headers_a = _headers(user_a)
        headers_b = _headers(user_b)

        unauth = client.post("/api/v1/repositories/octo/ragvion/audit")
        assert unauth.status_code == 401

        details, tree, commits, fetched_files, raw_leaked_key = _mock_repo_methods()

        with (
            patch.object(GitHubService, "get_repository_details", return_value=details),
            patch.object(GitHubService, "get_repository_tree", return_value=tree),
            patch.object(GitHubService, "summarize_commit_history", return_value=commits),
            patch.object(RepositoryExplorer, "fetch_files_concurrently", return_value=fetched_files),
        ):
            r_start = client.post(
                "/api/v1/repositories/octo/ragvion/audit",
                headers=headers_a,
                json={
                    "branch": "main",
                    "run_build": False,
                    "run_lighthouse": False,
                    "check_online_osv": False,
                    "use_archive_snapshot": False,
                },
            )
            assert r_start.status_code == 202
            audit_id = r_start.json()["audit_id"]

            # Wait up to 8s for background thread completion
            terminal = None
            for _ in range(80):
                r_st = client.get(f"/api/v1/audits/{audit_id}/status", headers=headers_a)
                assert r_st.status_code == 200
                st_val = r_st.json()["job"]["status"]
                if st_val in ("COMPLETED", "PARTIAL", "FAILED", "CANCELLED"):
                    terminal = r_st.json()["job"]
                    break
                time.sleep(0.1)

        assert terminal is not None
        assert terminal["status"] in ("COMPLETED", "PARTIAL")
        assert terminal["progress_percent"] == 100

        r_report = client.get(f"/api/v1/audits/{audit_id}/report", headers=headers_a)
        assert r_report.status_code == 200
        rep_body = r_report.json()
        assert rep_body["job"]["report"]["repository"] == "octo/ragvion"
        assert raw_leaked_key not in r_report.text

        r_md = client.get(f"/api/v1/audits/{audit_id}/report?format=markdown", headers=headers_a)
        assert r_md.status_code == 200
        assert "# Nexarion Engineering Audit Report" in r_md.text

        r_logs = client.get(f"/api/v1/audits/{audit_id}/logs", headers=headers_a)
        assert r_logs.status_code == 200
        assert len(r_logs.json()["logs"]) >= 3

        r_list = client.get("/api/v1/audits", headers=headers_a)
        assert r_list.status_code == 200
        assert any(item["id"] == audit_id for item in r_list.json()["items"])

        # Cross-user access denied (404)
        assert client.get(f"/api/v1/audits/{audit_id}/status", headers=headers_b).status_code == 404
        assert client.post(f"/api/v1/audits/{audit_id}/cancel", headers=headers_b).status_code == 404
