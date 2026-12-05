"""Read-only live integration verification against https://github.com/kaushalkr585-cmd/Ragvion
at branch `main`, commit `f3e98f3da1c0f129bd92ac5982711baeaa956a65`.

Skips cleanly only if outbound GitHub API is unreachable or rate-limited; never modifies Ragvion.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from code_review.db.database import Base
from code_review.db.models import UserRecord
from code_review.github.access_guard import GitHubAccessGuard, grant_scope
from code_review.github.chat_orchestrator import GitHubChatOrchestrator
from code_review.github.context_manager import get_repo_context_manager
from code_review.github.explorer import RepositoryExplorer
from code_review.github.multi_agent_inspector import MultiAgentRepositoryInspector
from code_review.github.service import GitHubApiError, GitHubRateLimitError, GitHubService

RAGVION_OWNER = "kaushalkr585-cmd"
RAGVION_REPO = "Ragvion"
RAGVION_COMMIT = "f3e98f3da1c0f129bd92ac5982711baeaa956a65"


def _can_reach_ragvion() -> tuple[bool, str]:
    token = os.environ.get("GITHUB_TOKEN") or None
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Nexarion-Verification"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = httpx.get(
            f"https://api.github.com/repos/{RAGVION_OWNER}/{RAGVION_REPO}",
            headers=headers,
            timeout=10.0,
        )
        if r.status_code == 200:
            return True, ""
        return False, f"GitHub API returned HTTP {r.status_code}"
    except Exception as exc:
        return False, f"Network unreachable: {exc}"


def test_live_read_only_ragvion_complete_inspection():
    ok, reason = _can_reach_ragvion()
    if not ok:
        pytest.skip(f"Live Ragvion check skipped: {reason}")

    get_repo_context_manager().clear()
    svc = GitHubService(token=os.environ.get("GITHUB_TOKEN") or None, cache_scope="live_ragvion")
    explorer = RepositoryExplorer(svc)
    inspector = MultiAgentRepositoryInspector(explorer, cache_scope="live_ragvion")

    grant = GitHubAccessGuard.authorize_chat_turn(
        db=None,
        user=None,
        conversation_id="live-ragvion",
        mode="github",
        intent="github_repo_inspection",
        is_github_intent=True,
        allow_tools=True,
        allowed_tools={
            "get_repository_details",
            "get_repository_tree",
            "explore_repository_overview",
            "fetch_file",
            "fetch_files",
            "get_commit_history",
            "run_security_and_quality_agents",
        },
        explicit_repo=f"{RAGVION_OWNER}/{RAGVION_REPO}",
        auth_connected=False,
        auth_status="public",
        operation="live_read_only_verification",
        reason="Read-only Ragvion verification",
    )

    try:
        with grant_scope(grant):
            report = inspector.inspect_repository(
                RAGVION_OWNER,
                RAGVION_REPO,
                ref=RAGVION_COMMIT,
                prompt="Inspect my Ragvion repository.",
                max_files=36,
            )
    except (GitHubRateLimitError, GitHubApiError) as exc:
        pytest.skip(f"Live Ragvion test skipped due to API limit/error: {exc}")

    overview = report["overview"]
    discovery = report["discovery"]
    coverage = report["coverage"]
    metrics = coverage["metrics"]

    # Verify full repository discovery beyond .agents/
    top_dirs = overview["top_directory_counts"]
    for d in (".agents", "backend", "frontend", "docs", "scripts", "nginx", ".github"):
        assert d in top_dirs, f"Expected directory {d} missing from {list(top_dirs.keys())}"

    root_files = overview["root_files"]
    for rf in ("README.md", "Dockerfile", "docker-compose.yml", "Caddyfile"):
        assert rf in root_files, f"Expected root file {rf} missing from {root_files}"

    # Verify nested manifests & tech stack include BOTH backend Python/RAG & frontend React/TS
    assert "backend/requirements.txt" in overview["manifest_paths"]
    assert "frontend/package.json" in overview["manifest_paths"]
    flat_stack = set(overview["tech_stack"])
    assert "Python" in flat_stack
    assert "React" in flat_stack
    assert "Docker" in flat_stack

    # Verify four-stage metrics & multi-layer retrieved/analysed coverage
    if metrics["total_retrieved"] == 0 and any(
        "rate limit" in (f.get("error") or "").lower()
        for f in (metrics.get("failed_files") or [])
    ):
        pytest.skip("Live Ragvion test skipped due to anonymous GitHub API 60/hr rate limit")
    print(f"\n[LIVE RAGVION DEBUG] failed_sample={metrics.get('failed_files', [])[:3]}")
    assert metrics["total_discovered"] > 1500
    assert metrics["total_retrieved"] >= 20
    assert metrics["total_inspected"] >= 20
    assert metrics["total_analysed"] >= 15

    analysed_paths = set(metrics["analysed_files"])
    assert any(p.startswith("backend/") and p.endswith(".py") for p in analysed_paths), "Backend Python files were not analysed"
    assert any(p.startswith("frontend/") for p in analysed_paths), "Frontend files were not analysed"
    assert any("test" in p.lower() for p in analysed_paths), "Test files were not analysed"
    assert "README.md" in metrics["inspected_files"]
    assert coverage["status"] == "COMPLETE", f"Expected COMPLETE, got {coverage['status']}: {coverage['partial_reasons']}"
    print(
        f"\n[LIVE RAGVION] status={coverage['status']} "
        f"discovered={metrics['total_discovered']} retrieved={metrics['total_retrieved']} "
        f"inspected={metrics['total_inspected']} analysed={metrics['total_analysed']} "
        f"failed={metrics['total_failed']} findings={len(report['findings'])} "
        f"stack={overview['tech_stack']} layers={list(metrics['coverage_by_layer'].keys())}"
    )

    # Verify end-to-end GitHubChatOrchestrator flow in Normal Mode via explicit URL
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = SessionLocal()
    user = UserRecord(id="live-u", email="live@local", name="Live", role="user", auth_provider="local")
    db.add(user)
    db.commit()

    class _CapturingLLM:
        def stream_chat(self, payload: list[dict[str, str]], **kwargs: Any):
            user_msg = payload[-1]["content"]
            # Assert the LLM actually receives BOTH backend & frontend & README context!
            assert "backend/requirements.txt" in user_msg
            assert "frontend/package.json" in user_msg
            assert "README.md" in user_msg
            assert "Inspection Coverage Verification" in user_msg
            yield f"# Repository Inspection: {RAGVION_OWNER}/{RAGVION_REPO}\nLive inspection verified."

    orch = GitHubChatOrchestrator(db, user, "live-conv", _CapturingLLM(), "System", chat_mode="github")
    events = list(
        orch.run_stream(
            prompt=f"Inspect https://github.com/{RAGVION_OWNER}/{RAGVION_REPO} repository and read README.md",
            history=[{"role": "user", "content": f"Inspect https://github.com/{RAGVION_OWNER}/{RAGVION_REPO}"}],
        )
    )
    meta = next(e for e in events if e.get("type") == "meta")
    assert meta["coverage_status"] == "COMPLETE"
    text_out = "".join(e["chunk"] for e in events if e.get("type") == "token")
    assert "Inspection Coverage Verification" in text_out
