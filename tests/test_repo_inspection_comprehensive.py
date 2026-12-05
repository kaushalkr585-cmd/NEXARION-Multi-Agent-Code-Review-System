"""Comprehensive regression suite covering repository discovery, 4-stage verification,
context management, multi-agent stratified inspection, security accuracy,
conversational GitHub intent routing, and multi-architecture generalisation.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from code_review.db.database import Base
from code_review.db.models import GitHubConnectionRecord, UserRecord
from code_review.github.access_guard import GitHubAccessGuard, grant_scope
from code_review.github.chat_orchestrator import GitHubChatOrchestrator
from code_review.github.context_manager import RepositoryContextManager, get_repo_context_manager
from code_review.github.discovery import (
    classify_file_layer,
    detect_technologies,
    discover_manifests,
    summarize_repository_discovery,
)
from code_review.github.explorer import RepositoryExplorer, scan_web_and_node_security
from code_review.github.mode_router import (
    IntentClassifier,
    ToolExecutionRouter,
    UserIntent,
)
from code_review.github.multi_agent_inspector import (
    MultiAgentRepositoryInspector,
    plan_stratified_inspection_files,
)
from code_review.github.security_analyzer import validate_findings_evidence
from code_review.github.service import (
    GitHubRateLimitError,
    GitHubService,
    classify_excluded_path,
)
from code_review.github.verification import (
    CoverageValidationGate,
    FileStage,
    FileVerificationTracker,
    InspectionStatus,
)
from code_review.web.crypto import encrypt_secret


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _make_db_and_user(*, connected: bool = True, expired: bool = False):
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = SessionLocal()
    user = UserRecord(
        id="user-test-1",
        email="dev@nexarion.local",
        name="Dev",
        role="user",
        auth_provider="local",
    )
    db.add(user)
    if connected:
        conn = GitHubConnectionRecord(
            user_id=user.id,
            auth_method="oauth",
            github_username="kaushalkr585-cmd",
            encrypted_access_token=encrypt_secret("gho_test_token_123456"),
            connection_status="expired" if expired else "connected",
        )
        db.add(conn)
    db.commit()
    return db, user


def _make_ragvion_shaped_tree_and_files() -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Build a realistic Ragvion-shaped repo where 1,600 .agents/ files sort BEFORE app files."""
    entries: list[dict[str, Any]] = []
    # Lexicographically first: 1,600 .agents/ skill files
    for i in range(1600):
        entries.append(
            {
                "path": f".agents/skills/skill-{i // 10:03d}/item-{i:04d}.md",
                "type": "blob",
                "size": 300,
                "sha": f"sha_agent_{i}",
            }
        )
    entries.append({"path": ".agents/skills/demo/README.md", "type": "blob", "size": 250, "sha": "sha_ag_readme"})

    files: dict[str, str] = {
        "README.md": (
            "# Ragvion\n\nProduction Full-Stack RAG Platform with FastAPI, ChromaDB, FAISS, React & TypeScript.\n"
        ),
        "Dockerfile": "FROM python:3.11-slim\nCMD [\"uvicorn\", \"app.main:app\"]\n",
        "docker-compose.yml": "services:\n  backend:\n    build: ./backend\n  redis:\n    image: redis:7-alpine\n  postgres:\n    image: postgres:16\n",
        "Caddyfile": "example.com {\n  reverse_proxy frontend:80\n}\n",
        "nginx/nginx.conf": "server {\n  listen 80;\n}\n",
        ".github/workflows/ci.yml": "name: CI\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
        "docs/ARCHITECTURE.md": "# Ragvion Architecture\nFrontend -> Caddy/Nginx -> FastAPI -> ChromaDB & PostgreSQL.\n",
        "scripts/bootstrap.sh": "#!/usr/bin/env bash\necho bootstrapping\n",
        "backend/requirements.txt": "fastapi>=0.115.0\nuvicorn\nchromadb\nfaiss-cpu\nlangchain\npydantic\nsqlalchemy\nalembic\npsycopg2-binary\ntorch\npytest\n",
        "backend/alembic.ini": "[alembic]\nscript_location = alembic\n",
        "backend/app/main.py": (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "app = FastAPI(title='Ragvion API')\n"
            "app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_credentials=True)\n"
        ),
        "backend/app/api/routes_rag.py": (
            "import time\n"
            "from fastapi import APIRouter\n"
            "router = APIRouter()\n"
            "@router.post('/query')\n"
            "async def query_rag(q: str):\n"
            "    time.sleep(0.01)\n"
            "    return {'answer': q}\n"
        ),
        "backend/app/rag/retriever.py": (
            "def retrieve_chunks(query: str):\n"
            "    try:\n"
            "        return [query]\n"
            "    except Exception:\n"
            "        pass\n"
            "    return []\n"
        ),
        "backend/app/db/models.py": "class DocumentChunk:\n    id: int\n",
        "backend/tests/test_rag_pipeline.py": "def test_retrieve_chunks():\n    assert True\n",
        "frontend/package.json": json.dumps(
            {
                "name": "ragvion-frontend",
                "dependencies": {"react": "^18.3.0", "lucide-react": "^0.400.0"},
                "devDependencies": {"vite": "^5.0.0", "typescript": "^5.5.0", "tailwindcss": "^3.4.0"},
            }
        ),
        "frontend/src/App.tsx": (
            "import React from 'react';\n"
            "export function App() {\n"
            "  return <main>Ragvion</main>;\n"
            "}\n"
        ),
        "frontend/src/utils/iconRender.ts": (
            "export function setStaticSvg(el: HTMLElement) {\n"
            "  el.innerHTML = '<svg viewBox=\"0 0 24 24\"></svg>';\n"
            "}\n"
        ),
        "frontend/src/__tests__/App.test.tsx": "test('renders', () => {});\n",
    }

    for path, content in files.items():
        entries.append({"path": path, "type": "blob", "size": len(content), "sha": f"sha_{abs(hash(path))}"})

    # Sort lexicographically just like GitHub's Git Trees API!
    entries.sort(key=lambda e: e["path"])
    return entries, files


class _MockGitHubServiceForRepo(GitHubService):
    """Deterministic GitHubService substitute driven by an in-memory repo fixture."""

    def __init__(self, full_name: str, entries: list[dict[str, Any]], files: dict[str, str], *, sha: str = "commit_sha_1"):
        super().__init__(token="gho_mock", cache_scope="mock_scope")
        self._full_name = full_name
        self._entries = entries
        self._files = files
        self._sha = sha
        self.fetch_calls: list[str] = []

    def list_repositories(self, token: str | None = None, *, limit: int = 100) -> list[dict[str, Any]]:
        owner, name = self._full_name.split("/", 1)
        return [
            {
                "id": 101,
                "name": name,
                "full_name": self._full_name,
                "owner": owner,
                "default_branch": "main",
                "private": False,
                "description": "Mock repository",
                "html_url": f"https://github.com/{self._full_name}",
            }
        ]

    def get_repository_details(self, owner: str, repo: str) -> dict[str, Any]:
        return {
            "id": 101,
            "name": repo,
            "full_name": f"{owner}/{repo}",
            "html_url": f"https://github.com/{owner}/{repo}",
            "visibility": "public",
            "default_branch": "main",
            "description": "Test repo fixture",
        }

    def get_commit_history(self, owner: str, repo: str, *, branch: str | None = None, limit: int = 15) -> list[dict[str, Any]]:
        return [{"sha": self._sha, "message": "latest commit"}]

    def get_repository_tree(self, owner: str, repo: str, ref: str | None = None, *, recursive: bool = True, max_entries: int = 5000) -> dict[str, Any]:
        filtered = []
        excluded_summary: dict[str, int] = {}
        excluded_paths: list[dict[str, str]] = []
        for item in self._entries:
            reason = classify_excluded_path(item["path"])
            if reason:
                excluded_summary[reason] = excluded_summary.get(reason, 0) + 1
                excluded_paths.append({"path": item["path"], "reason": reason})
                continue
            filtered.append(item)
        return {
            "repository": f"{owner}/{repo}",
            "ref": ref or "main",
            "sha": self._sha,
            "truncated": False,
            "empty": len(filtered) == 0,
            "total_unfiltered": len(self._entries),
            "entries": filtered[:max_entries],
            "excluded_summary": excluded_summary,
            "excluded_paths": excluded_paths,
            "fallback_used": False,
        }

    def fetch_file(self, owner: str, repo: str, path: str, ref: str | None = None, *, max_bytes: int = 120_000) -> dict[str, Any]:
        norm = path.replace("\\", "/").strip("/")
        self.fetch_calls.append(norm)
        if norm not in self._files:
            return {"path": norm, "error": "Not found", "content": ""}
        content = self._files[norm][:max_bytes]
        return {
            "path": norm,
            "sha": f"blob_{abs(hash(norm))}",
            "size": len(content),
            "line_count": len(content.splitlines()),
            "truncated": len(self._files[norm]) > max_bytes,
            "blocked": False,
            "html_url": f"https://github.com/{owner}/{repo}/blob/{ref or 'main'}/{norm}",
            "content": content,
        }


# ---------------------------------------------------------------------------
# 1-12: Discovery, Pagination, Tree Fallback & Tech Stack Tests
# ---------------------------------------------------------------------------


def test_01_to_06_full_discovery_ignores_lexicographic_agents_bias():
    entries, _ = _make_ragvion_shaped_tree_and_files()
    summary = summarize_repository_discovery(entries)

    assert summary["total_blobs"] == len(entries)
    assert "README.md" in summary["root_files"]
    assert "Dockerfile" in summary["root_files"]
    assert "docker-compose.yml" in summary["root_files"]
    assert "Caddyfile" in summary["root_files"]
    for top in (".agents", "backend", "frontend", "docs", "nginx", "scripts", ".github"):
        assert top in summary["top_level_directories"]

    manifests = summary["manifest_paths"]
    # Root and app manifests MUST sort BEFORE .agents/ manifests
    assert manifests.index("README.md") < manifests.index(".agents/skills/demo/README.md")
    assert "backend/requirements.txt" in manifests
    assert "frontend/package.json" in manifests
    assert "backend/alembic.ini" in manifests
    assert ".github/workflows/ci.yml" in manifests
    assert "nginx/nginx.conf" in manifests

    # Layer classifications
    assert "Backend" in summary["detected_layers"]
    assert "Frontend" in summary["detected_layers"]
    assert "AI/ML" in summary["detected_layers"]
    assert "API" in summary["detected_layers"]
    assert "Database" in summary["detected_layers"]
    assert "Infrastructure" in summary["detected_layers"]
    assert "Tests" in summary["detected_layers"]
    assert "Documentation" in summary["detected_layers"]
    assert classify_file_layer(".agents/skills/demo/README.md") == "Agent skills"


def test_07_dynamic_monorepo_roots_without_hardcoding():
    entries = [
        {"path": "apps/portal/package.json", "type": "blob"},
        {"path": "apps/portal/src/Home.tsx", "type": "blob"},
        {"path": "services/auth/go.mod", "type": "blob"},
        {"path": "services/auth/main.go", "type": "blob"},
        {"path": "services/inference/pyproject.toml", "type": "blob"},
        {"path": "services/inference/pipeline.py", "type": "blob"},
        {"path": "deploy/Dockerfile", "type": "blob"},
    ]
    summary = summarize_repository_discovery(entries)
    roots = {r["root"]: r for r in summary["application_roots"]}
    assert "apps/portal" in roots or "apps" in roots
    assert "services/auth" in roots or "services" in roots
    assert "Backend" in summary["detected_layers"]
    assert "Frontend" in summary["detected_layers"]
    assert "Infrastructure" in summary["detected_layers"]


def _auth_grant_ctx(repo_slug: str | None = None):
    grant = GitHubAccessGuard.authorize_chat_turn(
        db=None,
        user=None,
        conversation_id="test-conv",
        mode="github",
        intent="github_repo_inspection",
        is_github_intent=True,
        allow_tools=True,
        allowed_tools={
            "get_user_repositories",
            "get_repository_details",
            "get_repository_tree",
            "explore_repository_overview",
            "fetch_file",
            "fetch_files",
            "get_commit_history",
            "run_security_and_quality_agents",
        },
        explicit_repo=repo_slug,
        auth_connected=True,
        auth_status="connected",
        operation="test_authorized_inspection",
        reason="Test regression grant",
    )
    return grant_scope(grant)


def test_08_and_09_tree_subtree_fallback_dedup_and_excluded_reasons():
    svc = GitHubService(token="gho_test", cache_scope="test_fallback")
    root_tree = {
        "sha": "root_sha",
        "truncated": True,
        "tree": [{"path": ".agents", "type": "tree", "sha": "sub_agents"}],
    }
    calls: list[str] = []

    def fake_get_json(url: str, *, params=None, **kwargs):
        calls.append(url)
        if params == {"recursive": "1"}:
            return root_tree
        if url.endswith("/root_sha"):
            return {
                "sha": "root_sha",
                "tree": [
                    {"path": "node_modules", "type": "tree", "sha": "nm_sha"},
                    {"path": "backend", "type": "tree", "sha": "be_sha"},
                    {"path": "README.md", "type": "blob", "sha": "rm_sha", "size": 50},
                    {"path": ".env.local", "type": "blob", "sha": "env_sha", "size": 10},
                    {"path": ".env.production.example", "type": "blob", "sha": "env_ex_sha", "size": 10},
                ],
            }
        if url.endswith("/be_sha"):
            return {
                "sha": "be_sha",
                "tree": [
                    {"path": "main.py", "type": "blob", "sha": "m_sha", "size": 100},
                    {"path": "main.py", "type": "blob", "sha": "m_sha", "size": 100},  # dup
                ],
            }
        return {"tree": []}

    with _auth_grant_ctx("acme/mono"):
        with patch.object(svc, "get_repository_details", return_value={"default_branch": "main"}):
            with patch.object(svc, "_get_json", side_effect=fake_get_json):
                res = svc.get_repository_tree("acme", "mono", ref="main")

    paths = [e["path"] for e in res["entries"]]
    assert res["fallback_used"] is True
    assert "README.md" in paths
    assert "backend/main.py" in paths
    assert ".env.production.example" in paths
    assert ".env.local" not in paths
    assert paths.count("backend/main.py") == 1
    assert res["excluded_summary"].get("sensitive_file", 0) >= 1
    assert any("node_modules" in u for u in calls) is False


def test_10_and_11_paginated_repositories_and_429_rate_limit():
    svc = GitHubService(token="gho_test", cache_scope="test_paginated")

    page1 = [{"id": i, "name": f"repo-{i}", "full_name": f"u/repo-{i}", "owner": {"login": "u"}} for i in range(100)]
    page2 = [{"id": 100, "name": "Ragvion", "full_name": "u/Ragvion", "owner": {"login": "u"}}]

    mock_resp1 = MagicMock(status_code=200)
    mock_resp1.json.return_value = page1
    mock_resp2 = MagicMock(status_code=200)
    mock_resp2.json.return_value = page2

    with _auth_grant_ctx():
        with patch("code_review.github.service.httpx.Client") as mock_client_cls:
            client_inst = mock_client_cls.return_value.__enter__.return_value
            client_inst.get.side_effect = [mock_resp1, mock_resp2]
            repos = svc.list_repositories(limit=150)

    assert len(repos) == 101
    assert repos[-1]["name"] == "Ragvion"

    # 429 error check
    resp_429 = httpx.Response(429, headers={"Retry-After": "30"}, text="rate limit")
    with pytest.raises(GitHubRateLimitError):
        svc._handle_http_error(resp_429, "list tree")


def test_12_evidence_backed_nested_tech_stack():
    entries, files = _make_ragvion_shaped_tree_and_files()
    paths = [e["path"] for e in entries]
    manifests = {
        k: files[k]
        for k in ("README.md", "Dockerfile", "docker-compose.yml", "Caddyfile", "backend/requirements.txt", "frontend/package.json")
    }
    tech = detect_technologies(paths, manifests)
    flat = set(tech["flat"])
    for expected in ("Python", "FastAPI", "ChromaDB", "FAISS", "LangChain", "PyTorch", "SQLAlchemy", "PostgreSQL", "Redis", "React", "TypeScript", "Vite", "Tailwind CSS", "Docker", "Docker Compose", "Caddy", "Nginx"):
        assert expected in flat, f"Missing expected tech {expected} in {flat}"
    # Verify evidence paths exist
    ai_names = {item["name"]: item["evidence"] for item in tech["by_category"]["ai_and_data"]}
    assert "backend/requirements.txt" in ai_names["ChromaDB"]


# ---------------------------------------------------------------------------
# 13-20: Four-Stage Verification & Context Manager Tests
# ---------------------------------------------------------------------------


def test_13_to_18_four_stage_verification_and_coverage_gate():
    tracker = FileVerificationTracker("owner/repo", "main", "sha1")
    tracker.record_discovered(
        [
            {"path": "backend/main.py", "type": "blob", "size": 100},
            {"path": "backend/test_app.py", "type": "blob", "size": 50},
            {"path": "frontend/App.tsx", "type": "blob", "size": 100},
            {"path": "README.md", "type": "blob", "size": 50},
        ]
    )
    # Cannot inspect/analyse unretrieved file
    assert tracker.record_inspected("backend/main.py") is False
    assert tracker.record_analysed("backend/main.py", "Bandit") is False

    # Inspecting only frontend + README leaves Backend & Tests unanalysed -> PARTIAL!
    tracker.record_retrieved("frontend/App.tsx", content="export const App = () => null;")
    tracker.record_inspected("frontend/App.tsx")
    tracker.record_analysed("frontend/App.tsx", "WebSecurity")
    tracker.record_retrieved("README.md", content="# Title")
    tracker.record_inspected("README.md")

    partial_val = CoverageValidationGate.validate(tracker, readme_paths=["README.md"])
    assert partial_val["status"] == "PARTIAL"
    assert "Backend" in partial_val["missing_layers"]
    assert "Tests" in partial_val["missing_layers"]
    m = partial_val["metrics"]
    assert m["total_discovered"] == 4
    assert m["total_retrieved"] == 2
    assert m["total_inspected"] == 2
    assert m["total_analysed"] == 1  # README inspected only, NOT analysed

    # Now retrieve & analyse backend + test -> COMPLETE
    tracker.record_retrieved("backend/main.py", content="x = 1")
    tracker.record_analysed("backend/main.py", "Ruff")
    tracker.record_retrieved("backend/test_app.py", content="def test_x(): assert True")
    tracker.record_analysed("backend/test_app.py", "Ruff")
    complete_val = CoverageValidationGate.validate(tracker, readme_paths=["README.md"])
    assert complete_val["status"] == "COMPLETE"
    assert complete_val["inspection_status"] == InspectionStatus.FULLY_INSPECTED.value

    # Zero retrieved -> FAILED
    empty_tracker = FileVerificationTracker("owner/empty", "main", "sha0")
    empty_tracker.record_discovered([{"path": "README.md", "type": "blob"}])
    failed_val = CoverageValidationGate.validate(empty_tracker)
    assert failed_val["status"] == "FAILED"


def test_19_and_20_context_manager_commit_invalidation_and_scope_isolation():
    mgr = RepositoryContextManager()
    ctx1 = mgr.get_or_create(cache_scope="user:A", repository="o/r", branch="main", commit_sha="sha_old")
    ctx1.store_retrieved_file("backend/app.py", content="v1")

    # Cross-user scope isolation
    assert mgr.get_context(cache_scope="user:B", repository="o/r", branch="main", commit_sha="sha_old") is None
    # Same user, same commit reuses context
    reused = mgr.get_context(cache_scope="user:A", repository="o/r", branch="main", commit_sha="sha_old")
    assert reused is ctx1
    assert "backend/app.py" in reused.files

    # New commit invalidates old commit snapshot automatically
    ctx2 = mgr.get_or_create(cache_scope="user:A", repository="o/r", branch="main", commit_sha="sha_new")
    assert ctx2 is not ctx1
    assert mgr.get_context(cache_scope="user:A", repository="o/r", branch="main", commit_sha="sha_old") is None


# ---------------------------------------------------------------------------
# 21-25: Multi-Agent Stratified Distribution & Evidence Validation Tests
# ---------------------------------------------------------------------------


def test_21_to_25_multi_agent_inspector_covers_all_layers_without_12_cap():
    get_repo_context_manager().clear()
    entries, files = _make_ragvion_shaped_tree_and_files()
    svc = _MockGitHubServiceForRepo("kaushalkr585-cmd/Ragvion", entries, files, sha="f3e98f3da1c0")
    explorer = RepositoryExplorer(svc)
    inspector = MultiAgentRepositoryInspector(explorer, cache_scope="mock_scope")

    events: list[tuple[str, str]] = []
    with _auth_grant_ctx("kaushalkr585-cmd/Ragvion"):
        report = inspector.inspect_repository(
            "kaushalkr585-cmd",
            "Ragvion",
            ref="main",
            prompt="Inspect Ragvion repository",
            max_files=36,
            progress_cb=lambda st, dt: events.append((st, dt)),
        )

    stages = [s for s, _ in events]
    for expected_stage in ("connecting", "discovering", "detecting_layers", "retrieving", "building_context", "running_agents", "validating_findings", "validating_coverage", "finalizing"):
        assert expected_stage in stages

    coverage = report["coverage"]
    assert coverage["status"] == "COMPLETE"
    metrics = coverage["metrics"]
    assert metrics["total_discovered"] == len(entries)
    assert metrics["total_retrieved"] > 12  # No 12-file frontend ceiling!
    assert "backend/app/main.py" in metrics["analysed_files"]
    assert "backend/app/rag/retriever.py" in metrics["analysed_files"]
    assert "backend/tests/test_rag_pipeline.py" in metrics["analysed_files"]
    assert "frontend/src/App.tsx" in metrics["analysed_files"]
    assert "README.md" in metrics["inspected_files"]

    # Real backend findings verified & false-positive static SVG suppressed from ERROR XSS
    finding_rules = {(f["file"], f["rule_id"]): f for f in report["findings"]}
    assert ("backend/app/main.py", "SEC-PY001") in finding_rules
    assert ("backend/app/api/routes_rag.py", "PERF-PY001") in finding_rules
    assert ("backend/app/rag/retriever.py", "REL-PY001") in finding_rules
    if ("frontend/src/utils/iconRender.ts", "SEC-JS002") in finding_rules:
        assert finding_rules[("frontend/src/utils/iconRender.ts", "SEC-JS002")]["severity"] == "INFO"

    # Evidence validation rejects hallucinated file paths
    valid, rejected = validate_findings_evidence(
        [{"file": "nonexistent/file.py", "line": 10, "message": "hallucinated"}],
        report["retrieved_sources"],
    )
    assert len(valid) == 0 and len(rejected) == 1
    assert "Inspection Coverage Verification" in report["coverage_markdown"]


# ---------------------------------------------------------------------------
# 26-34: Conversational GitHub Intent, Auth & Generalisation Tests
# ---------------------------------------------------------------------------


def test_26_to_32_conversational_intent_routing_fixes_bug_b():
    db, user = _make_db_and_user(connected=True)

    # Exact Bug B prompts in Normal Mode (new conversation!)
    for prompt in (
        "Inspect Ragvion repository and read the README file.",
        "Inspect my Ragvion repository.",
        "Review Ragvion repo",
    ):
        plan = ToolExecutionRouter.plan_chat_request(
            prompt=prompt,
            requested_mode="normal",
            db=db,
            user=user,
        )
        assert plan.intent == UserIntent.GITHUB_REPO_INSPECTION
        assert plan.use_github_orchestrator is True
        assert plan.allow_github_tools is True
        assert plan.persist_repo_context is False  # mode isolation preserved!

    # Known connected repo short name via ConversationRepositoryContextRecord or cache
    intent_known = IntentClassifier.classify(
        "Explain Ragvion architecture and backend services",
        mode="normal",
        known_repo_names=["kaushalkr585-cmd/Ragvion"],
    )
    assert intent_known == UserIntent.GITHUB_REPO_INSPECTION

    # Educational / generic non-GitHub prompts must NEVER activate GitHub tools
    for non_gh in (
        "What is a pull request?",
        "Explain GitHub OAuth",
        "Explain microservice architecture",
    ):
        plan = ToolExecutionRouter.plan_chat_request(
            prompt=non_gh,
            requested_mode="normal",
            db=db,
            user=user,
        )
        assert plan.use_github_orchestrator is False
        assert plan.allow_github_tools is False

    # Disconnected user asking to inspect Ragvion repo gets clear reconnect guidance
    db2, user2 = _make_db_and_user(connected=False)
    fake_llm = MagicMock()
    orch = GitHubChatOrchestrator(db2, user2, "conv-2", fake_llm, "System", chat_mode="normal")
    events = list(orch.run_stream(prompt="Inspect Ragvion repository and read the README file.", history=[{"role": "user", "content": "Inspect Ragvion repository and read the README file."}]))
    text = "".join(e["chunk"] for e in events if e.get("type") == "token")
    assert "Connect GitHub" in text
    assert "filesystem" not in text.lower()


def test_33_and_34_full_orchestration_ragvion_shape_and_generalisation_repos():
    get_repo_context_manager().clear()
    db, user = _make_db_and_user(connected=True)

    # Archetype A: Ragvion-shaped repo (1,600 .agents/ + backend + frontend + docs + infra)
    entries_r, files_r = _make_ragvion_shaped_tree_and_files()
    svc_r = _MockGitHubServiceForRepo("kaushalkr585-cmd/Ragvion", entries_r, files_r, sha="f3e98f3da1c0")

    fake_llm = MagicMock()
    fake_llm.stream_chat.side_effect = lambda payload, **kw: iter(
        ["# Repository Inspection: kaushalkr585-cmd/Ragvion\n\nBackend FastAPI + ChromaDB and React Frontend inspected."]
    )

    with patch("code_review.github.chat_orchestrator.GitHubService", return_value=svc_r):
        orch = GitHubChatOrchestrator(db, user, "conv-r", fake_llm, "Base", chat_mode="normal")
        events = list(
            orch.run_stream(
                prompt="Inspect my Ragvion repository.",
                history=[{"role": "user", "content": "Inspect my Ragvion repository."}],
            )
        )

    meta = next(e for e in events if e.get("type") == "meta")
    output = "".join(e["chunk"] for e in events if e.get("type") == "token")
    assert meta["repository"] == "kaushalkr585-cmd/Ragvion"
    assert meta["coverage_status"] == "COMPLETE"
    assert "Inspection Coverage Verification" in output
    assert "Backend" in output

    # Archetype B: Frontend-only SPA repo
    get_repo_context_manager().clear()
    fe_files = {
        "README.md": "# Frontend SPA",
        "package.json": json.dumps({"dependencies": {"react": "^18.0.0"}, "devDependencies": {"vite": "^5.0.0", "vitest": "^1.0.0"}}),
        "src/App.tsx": "export const App = () => <div>Hi</div>;\n",
        "src/App.test.tsx": "test('ok', () => {});\n",
    }
    fe_entries = [{"path": p, "type": "blob", "size": len(c), "sha": p} for p, c in fe_files.items()]
    inspector_fe = MultiAgentRepositoryInspector(RepositoryExplorer(_MockGitHubServiceForRepo("org/spa", fe_entries, fe_files)), cache_scope="fe")
    with _auth_grant_ctx("org/spa"):
        res_fe = inspector_fe.inspect_repository("org", "spa")
    assert res_fe["coverage"]["status"] == "COMPLETE"
    assert "React" in res_fe["overview"]["tech_stack"]

    # Archetype C: Backend-only Python service repo
    get_repo_context_manager().clear()
    be_files = {
        "README.md": "# Python API",
        "pyproject.toml": "[project]\ndependencies = ['fastapi', 'sqlalchemy', 'pytest']\n",
        "app/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
        "app/models.py": "class User:\n    pass\n",
        "tests/test_api.py": "def test_health(): assert True\n",
    }
    be_entries = [{"path": p, "type": "blob", "size": len(c), "sha": p} for p, c in be_files.items()]
    inspector_be = MultiAgentRepositoryInspector(RepositoryExplorer(_MockGitHubServiceForRepo("org/pyapi", be_entries, be_files)), cache_scope="be")
    with _auth_grant_ctx("org/pyapi"):
        res_be = inspector_be.inspect_repository("org", "pyapi")
    assert res_be["coverage"]["status"] == "COMPLETE"
    assert "FastAPI" in res_be["overview"]["tech_stack"]


# ---------------------------------------------------------------------------
# 35-39: Context-Aware Security Accuracy Tests
# ---------------------------------------------------------------------------


def test_35_to_39_xss_taint_awareness_vs_static_literals_and_sanitization():
    files = {
        "src/staticIcon.ts": "el.innerHTML = '<svg><circle r=\"5\" /></svg>';\n",
        "src/numericCounter.ts": "el.innerHTML = `<span>${Number(count)}</span>`;\n",
        "src/sanitized.ts": "el.innerHTML = DOMPurify.sanitize(userHtml);\n",
        "src/realXss.ts": "el.innerHTML = req.query.bio;\n",
    }
    findings = scan_web_and_node_security(files)
    by_file = {f.file: f for f in findings}

    assert "src/sanitized.ts" not in by_file
    assert by_file["src/realXss.ts"].severity.value.upper() == "ERROR"
    assert "Confirmed vulnerability" in by_file["src/realXss.ts"].message
    assert by_file["src/staticIcon.ts"].severity.value.upper() == "INFO"
    assert "Informational observation" in by_file["src/staticIcon.ts"].message
    assert by_file["src/numericCounter.ts"].severity.value.upper() == "INFO"
