"""Milestone 2 tests for project intelligence and capability detection."""

from __future__ import annotations

import json
import uuid
from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from code_review.audit import (
    RuntimeEnvironmentCapabilities,
    analyze_project_intelligence,
)
from code_review.db.database import get_db
from code_review.db.models import UserRecord
from code_review.github.explorer import RepositoryExplorer
from code_review.github.service import GitHubService
from code_review.web.app import app
from code_review.web.auth import create_access_token


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    yield from get_db()


@pytest.fixture
def m2_user(db_session: Session) -> UserRecord:
    email = "milestone2_user@nexarion.dev"
    user = db_session.query(UserRecord).filter_by(email=email).first()
    if not user:
        user = UserRecord(
            id=str(uuid.uuid4()),
            email=email,
            name="Milestone Two Tester",
            github_connected=True,
            github_token="ghp_milestone2_secret_token_abc",
        )
        db_session.add(user)
    else:
        user.github_connected = True
        user.github_token = "ghp_milestone2_secret_token_abc"
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def m2_headers(m2_user: UserRecord) -> dict[str, str]:
    token = create_access_token({"sub": m2_user.id, "email": m2_user.email})
    return {"Authorization": f"Bearer {token}"}


class TestProjectIntelligenceDetector:
    def test_fullstack_repo_detection_and_skill_exclusion(self) -> None:
        tree_data = {
            "ref": "main",
            "sha": "commitsha1",
            "entries": [
                {"path": "README.md", "type": "blob"},
                {"path": "Dockerfile", "type": "blob"},
                {"path": ".github/workflows/ci.yml", "type": "blob"},
                {"path": "frontend/package.json", "type": "blob"},
                {"path": "frontend/pnpm-lock.yaml", "type": "blob"},
                {"path": "frontend/vite.config.ts", "type": "blob"},
                {"path": "frontend/src/App.tsx", "type": "blob"},
                {"path": "backend/pyproject.toml", "type": "blob"},
                {"path": "backend/uv.lock", "type": "blob"},
                {"path": "backend/app/main.py", "type": "blob"},
                {"path": "backend/tests/test_api.py", "type": "blob"},
                {"path": ".agents/demo/package.json", "type": "blob"},
            ],
        }
        manifests = {
            "frontend/package.json": json.dumps(
                {
                    "name": "ragvion-ui",
                    "scripts": {"dev": "vite", "build": "tsc -b && vite build", "test": "vitest"},
                    "dependencies": {"react": "^18.3.1", "react-dom": "^18.3.1"},
                    "devDependencies": {"vite": "^6.2.0", "typescript": "^5.7.0"},
                }
            ),
            "backend/pyproject.toml": (
                '[project]\nname = "ragvion-api"\ndependencies = ["fastapi>=0.115", "pytest"]\n'
            ),
            ".agents/demo/package.json": json.dumps(
                {"name": "skill-demo", "dependencies": {"angular": "1.0.0"}}
            ),
        }
        runtime_no_chrome = RuntimeEnvironmentCapabilities(
            node_available=True,
            npm_available=True,
            pnpm_available=True,
            git_available=True,
            chrome_available=False,
            lighthouse_available=False,
        )

        report = analyze_project_intelligence(
            "owner",
            "ragvion",
            tree_data,
            manifests,
            runtime=runtime_no_chrome,
        )

        assert report.architecture_style == "fullstack_split"
        assert report.has_frontend is True
        assert report.has_backend is True
        assert report.has_tests is True
        assert report.has_docker is True
        assert report.has_ci is True
        assert report.total_indexed_files == 12

        roots = {t.root_path: t for t in report.build_targets}
        assert ".agents/demo" not in roots
        assert roots["frontend"].ecosystem == "node"
        assert roots["frontend"].package_manager == "pnpm"
        assert roots["frontend"].framework == "React"
        assert roots["frontend"].bundler == "vite"
        assert roots["frontend"].has_build_script is True
        assert roots["frontend"].has_typecheck_script is True

        assert roots["backend"].ecosystem == "python"
        assert roots["backend"].package_manager == "uv"
        assert roots["backend"].framework == "FastAPI"
        assert roots["backend"].has_test_script is True

        assert report.capabilities.supports_production_build is True
        assert report.capabilities.can_execute_production_build_here is True
        assert report.capabilities.supports_bundle_analysis is True
        assert report.capabilities.supports_lighthouse is True
        assert report.capabilities.can_execute_lighthouse_here is False
        assert "lighthouse" in report.capabilities.unavailable_reasons

    def test_nextjs_with_chrome_and_lighthouse_available(self) -> None:
        tree_data = {
            "ref": "main",
            "sha": "nextsha",
            "entries": [
                {"path": "package.json", "type": "blob"},
                {"path": "yarn.lock", "type": "blob"},
                {"path": "next.config.mjs", "type": "blob"},
                {"path": "src/app/page.tsx", "type": "blob"},
            ],
        }
        manifests = {
            "package.json": json.dumps(
                {
                    "scripts": {"build": "next build", "start": "next start"},
                    "dependencies": {"next": "^15.0.0", "react": "^19.0.0"},
                }
            )
        }
        full_runtime = RuntimeEnvironmentCapabilities(
            node_available=True,
            npm_available=True,
            yarn_available=True,
            chrome_available=True,
            lighthouse_available=True,
            chrome_path="/usr/bin/chromium",
        )
        report = analyze_project_intelligence("org", "web", tree_data, manifests, runtime=full_runtime)

        assert report.architecture_style == "frontend_spa"
        assert report.build_targets[0].bundler == "next"
        assert report.build_targets[0].package_manager == "yarn"
        assert report.capabilities.can_execute_lighthouse_here is True
        assert report.capabilities.unavailable_reasons == {}

    def test_backend_only_repo_disables_frontend_build_and_lighthouse(self) -> None:
        tree_data = {
            "ref": "main",
            "sha": "pysha",
            "entries": [
                {"path": "requirements.txt", "type": "blob"},
                {"path": "app/main.py", "type": "blob"},
            ],
        }
        manifests = {"requirements.txt": "fastapi==0.115.0\nuvicorn==0.30.0\n"}
        report = analyze_project_intelligence("org", "api", tree_data, manifests)

        assert report.architecture_style == "backend_service"
        assert report.has_backend is True
        assert report.has_frontend is False
        assert report.capabilities.supports_production_build is False
        assert report.capabilities.supports_lighthouse is False
        assert report.capabilities.supports_ast_architecture_analysis is True


class TestIntelligenceRestEndpoint:
    def test_intelligence_endpoint_auth_and_response(
        self,
        client: TestClient,
        m2_headers: dict[str, str],
    ) -> None:
        unauth = client.get("/api/v1/repositories/org/app/intelligence")
        assert unauth.status_code == 401

        fake_details = {"full_name": "org/app", "default_branch": "main"}
        fake_tree = {
            "ref": "main",
            "sha": "sha999",
            "entries": [
                {"path": "package.json", "type": "blob"},
                {"path": "package-lock.json", "type": "blob"},
                {"path": "src/main.tsx", "type": "blob"},
            ],
        }
        fake_fetched: dict[str, dict[str, Any]] = {
            "package.json": {
                "path": "package.json",
                "blocked": False,
                "content": json.dumps(
                    {
                        "scripts": {"build": "vite build"},
                        "dependencies": {"react": "^18.3.1"},
                        "devDependencies": {"vite": "^6.2.0"},
                    }
                ),
            }
        }

        with (
            patch.object(GitHubService, "get_repository_details", return_value=fake_details),
            patch.object(GitHubService, "get_repository_tree", return_value=fake_tree),
            patch.object(RepositoryExplorer, "fetch_files_concurrently", return_value=fake_fetched),
        ):
            resp = client.get("/api/v1/repositories/org/app/intelligence", headers=m2_headers)

        assert resp.status_code == 200
        body = resp.json()
        assert body["repository"] == "org/app"
        assert body["architecture_style"] == "frontend_spa"
        assert body["build_targets"][0]["bundler"] == "vite"
        assert "ghp_milestone2_secret_token_abc" not in resp.text
