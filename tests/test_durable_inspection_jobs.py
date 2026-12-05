"""Regression test suite for durable checkpointed repository inspection jobs (Phase 8 scenarios 1-12)."""

from __future__ import annotations

import json
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from code_review.db.database import Base, get_db
from code_review.db.models import (
    ConversationRecord,
    GitHubConnectionRecord,
    MessageRecord,
    RepositoryInspectionJobRecord,
    UserRecord,
)
from code_review.github.inspection_jobs import (
    REPORT_SECTIONS,
    InspectionJobManager,
    recover_orphaned_inspection_jobs,
)
from code_review.github.service import GitHubService
from code_review.llm.nemotron_client import NemotronTimeoutError
from code_review.web.app import create_app
from code_review.web.auth import create_access_token
from code_review.web.crypto import encrypt_secret
from code_review.web.routes import conversation_routes, inspection_routes


def _make_isolated_env(tmp_path: Path):
    db_path = tmp_path / "jobs_test.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, session_local


class _FakeSectionLLM:
    """Thread-safe fake LLM supporting controlled delays and targeted section failures."""

    def __init__(
        self,
        *,
        fail_section_keywords: set[str] | None = None,
        delay_per_call: float = 0.0,
    ) -> None:
        self.model = "mock-nemotron-120b"
        self.fail_section_keywords = set(fail_section_keywords or ())
        self.delay_per_call = delay_per_call
        self.calls: list[str] = []

    def is_available(self) -> bool:
        return True

    def validate_config(self) -> None:
        return None

    def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        if self.delay_per_call:
            time.sleep(self.delay_per_call)
        user_msg = messages[-1]["content"]
        first_write_line = next(
            (ln for ln in user_msg.splitlines() if "Write ONLY" in ln), user_msg[:80]
        )
        self.calls.append(first_write_line)
        for kw in list(self.fail_section_keywords):
            if kw in first_write_line:
                raise NemotronTimeoutError(f"Simulated LLM timeout on {kw}")
        return f"Verified analysis generated for {first_write_line[:60]}."


class _FakeRepoGitHubService(GitHubService):
    def __init__(self, full_name: str, files: dict[str, str], *, extra_blobs: int = 0) -> None:
        super().__init__(token="gho_mock", cache_scope="job_test_scope")
        self._full_name = full_name
        self._files = files
        self._extra_blobs = extra_blobs
        self.tree_calls = 0
        self.fetch_calls: list[str] = []

    def list_repositories(self, token: str | None = None, *, limit: int = 100) -> list[dict[str, Any]]:
        owner, name = self._full_name.split("/", 1)
        return [
            {
                "id": 77,
                "name": name,
                "full_name": self._full_name,
                "owner": owner,
                "default_branch": "main",
                "private": False,
                "html_url": f"https://github.com/{self._full_name}",
            }
        ]

    def get_repository_details(self, owner: str, repo: str) -> dict[str, Any]:
        return {
            "id": 77,
            "name": repo,
            "full_name": f"{owner}/{repo}",
            "default_branch": "main",
            "visibility": "public",
            "html_url": f"https://github.com/{owner}/{repo}",
        }

    def get_commit_history(self, owner: str, repo: str, *, branch: str | None = None, limit: int = 15) -> list[dict[str, Any]]:
        return [{"sha": "f3e98f3da1c0f129", "message": "head commit"}]

    def get_repository_tree(self, owner: str, repo: str, ref: str | None = None, *, recursive: bool = True, max_entries: int = 5000) -> dict[str, Any]:
        self.tree_calls += 1
        entries = []
        for i in range(self._extra_blobs):
            entries.append({"path": f".agents/skills/s-{i:04d}.md", "type": "blob", "size": 100, "sha": f"ag{i}"})
        for path, content in self._files.items():
            entries.append({"path": path, "type": "blob", "size": len(content), "sha": f"sha_{abs(hash(path))}"})
        entries.sort(key=lambda e: e["path"])
        return {
            "repository": f"{owner}/{repo}",
            "ref": ref or "main",
            "sha": "f3e98f3da1c0f129",
            "truncated": False,
            "empty": False,
            "total_unfiltered": len(entries),
            "entries": entries[:max_entries],
            "excluded_summary": {},
            "excluded_paths": [],
            "fallback_used": False,
        }

    def fetch_file(self, owner: str, repo: str, path: str, ref: str | None = None, *, max_bytes: int = 120_000) -> dict[str, Any]:
        norm = path.replace("\\", "/").strip("/")
        self.fetch_calls.append(norm)
        if norm not in self._files:
            return {"path": norm, "error": "Not found", "content": ""}
        c = self._files[norm][:max_bytes]
        return {
            "path": norm,
            "sha": f"b_{abs(hash(norm))}",
            "size": len(c),
            "line_count": len(c.splitlines()),
            "truncated": False,
            "blocked": False,
            "content": c,
        }


def _sample_fullstack_files() -> dict[str, str]:
    return {
        "README.md": "# Ragvion\nFull stack RAG app.\n",
        "Dockerfile": "FROM python:3.12-slim\n",
        "docker-compose.yml": "services:\n  api:\n    build: ./backend\n",
        "backend/requirements.txt": "fastapi\nuvicorn\nchromadb\npytest\n",
        "backend/app/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
        "backend/app/db/models.py": "class Chunk:\n    id: int\n",
        "backend/tests/test_api.py": "def test_ok():\n    assert True\n",
        "frontend/package.json": json.dumps({"dependencies": {"react": "^18.0.0"}, "devDependencies": {"vite": "^5.0.0", "typescript": "^5.0.0"}}),
        "frontend/src/App.tsx": "export function App() { return <div>Hi</div>; }\n",
        "frontend/src/App.test.tsx": "test('ok', () => {});\n",
    }


def test_01_and_02_small_and_large_repo_jobs_complete_independently_of_http(tmp_path: Path):
    _, sf = _make_isolated_env(tmp_path)
    mgr = InspectionJobManager(session_factory=sf)

    with sf() as db:
        user = UserRecord(id="u1", email="u1@local", name="U1")
        conv = ConversationRecord(id="c1", user_id="u1", title="Inspect", mode="github")
        msg = MessageRecord(id="m1", conversation_id="c1", role="assistant", content="")
        db.add_all([user, conv, msg])
        db.commit()

        # Small repo
        job_small, dup = mgr.create_or_reuse_job(
            db, conversation_id="c1", user_id="u1", owner="org", repo="small",
            branch="main", prompt="Inspect small repo", chat_mode="github", message_id="m1",
        )
        assert dup is False
        assert job_small.status == "PENDING"

    small_svc = _FakeRepoGitHubService("org/small", {
        "README.md": "# Small",
        "app.py": "def hi():\n    return 1\n",
        "test_app.py": "def test_hi():\n    assert True\n",
    })
    llm_small = _FakeSectionLLM()
    res_small = mgr.execute_job(job_small.id, llm_client=llm_small, github_service=small_svc)
    assert res_small["status"] == "COMPLETED"
    assert res_small["metrics"]["completed_report_sections"] == len(REPORT_SECTIONS)
    assert len(llm_small.calls) == len(REPORT_SECTIONS)
    assert "Inspection Coverage Verification" in res_small["final_report"]

    # Large repo (1,600 .agents/ + full-stack app) with delayed LLM simulation
    with sf() as db:
        conv2 = ConversationRecord(id="c2", user_id="u1", title="Ragvion", mode="github")
        msg2 = MessageRecord(id="m2", conversation_id="c2", role="assistant", content="")
        db.add_all([conv2, msg2])
        db.commit()
        job_large, _ = mgr.create_or_reuse_job(
            db, conversation_id="c2", user_id="u1", owner="kaushalkr585-cmd", repo="Ragvion",
            branch="main", prompt="Inspect Ragvion repo", chat_mode="github", message_id="m2",
        )

    large_svc = _FakeRepoGitHubService("kaushalkr585-cmd/Ragvion", _sample_fullstack_files(), extra_blobs=1600)
    llm_large = _FakeSectionLLM()
    res_large = mgr.execute_job(job_large.id, llm_client=llm_large, github_service=large_svc)
    assert res_large["status"] == "COMPLETED"
    assert res_large["metrics"]["discovered"] >= 1610
    assert res_large["metrics"]["analysed"] >= 5
    # Persisted into linked assistant MessageRecord!
    with sf() as db:
        m = db.query(MessageRecord).filter(MessageRecord.id == "m2").first()
        assert m is not None and "Repository Inspection: kaushalkr585-cmd/Ragvion" in m.content


def test_03_09_10_12_llm_section_timeout_preserves_partial_and_retries_only_failed_section(tmp_path: Path):
    _, sf = _make_isolated_env(tmp_path)
    mgr = InspectionJobManager(session_factory=sf)

    with sf() as db:
        user = UserRecord(id="u1", email="u1@local", name="U1")
        conn = GitHubConnectionRecord(
            user_id="u1",
            auth_method="oauth",
            github_username="kaushalkr585-cmd",
            encrypted_access_token=encrypt_secret("gho_mock"),
            connection_status="connected",
        )
        conv = ConversationRecord(id="c1", user_id="u1", title="Test", mode="normal")
        msg = MessageRecord(id="m1", conversation_id="c1", role="assistant", content="")
        db.add_all([user, conn, conv, msg])
        db.commit()
        job, _ = mgr.create_or_reuse_job(
            db, conversation_id="c1", user_id="u1", owner="kaushalkr585-cmd", repo="Ragvion",
            branch="main", prompt="Inspect Ragvion", chat_mode="normal", message_id="m1",
        )

    gh_svc = _FakeRepoGitHubService("kaushalkr585-cmd/Ragvion", _sample_fullstack_files(), extra_blobs=50)
    # Fail ONLY Section 6 (Security Audit) during initial run!
    llm_timeout = _FakeSectionLLM(fail_section_keywords={"6. Security Audit"})
    with patch("code_review.github.inspection_jobs.time.sleep", return_value=None):
        partial_res = mgr.execute_job(job.id, llm_client=llm_timeout, github_service=gh_svc)

    assert partial_res["status"] == "PARTIAL"
    assert partial_res["metrics"]["completed_report_sections"] == 10
    assert partial_res["metrics"]["failed_report_sections"] == 1
    assert "Section Failed" in partial_res["final_report"]
    assert "Backend Analysis" in partial_res["final_report"]  # Completed sections preserved!
    tree_calls_before = gh_svc.tree_calls
    fetch_calls_before = len(gh_svc.fetch_calls)

    # Now Scenario 9 & 10: Retry Failed Stage regenerates ONLY Security Audit and makes ZERO repeat GitHub calls!
    with sf() as db:
        mgr.prepare_resume_or_retry(db, job.id, user_id="u1", retry_failed_only=True)
    llm_healthy = _FakeSectionLLM()
    resumed = mgr.execute_job(job.id, llm_client=llm_healthy, github_service=gh_svc, retry_failed_only=True)

    assert resumed["status"] == "COMPLETED"
    assert resumed["metrics"]["completed_report_sections"] == 11
    assert resumed["metrics"]["failed_report_sections"] == 0
    assert len(llm_healthy.calls) == 1  # ONLY the failed section ran!
    assert "6. Security Audit" in llm_healthy.calls[0]
    assert gh_svc.tree_calls == tree_calls_before  # ZERO repeated GitHub discovery!
    assert len(gh_svc.fetch_calls) == fetch_calls_before  # ZERO repeated file downloads!


def test_04_and_05_single_agent_failure_preserves_other_specialist_agents(tmp_path: Path):
    _, sf = _make_isolated_env(tmp_path)
    mgr = InspectionJobManager(session_factory=sf)

    with sf() as db:
        conv = ConversationRecord(id="c1", user_id=None, title="AgentFail", mode="github")
        db.add(conv)
        db.commit()
        job, _ = mgr.create_or_reuse_job(
            db, conversation_id="c1", user_id=None, owner="o", repo="r",
            branch="main", prompt="Inspect o/r", chat_mode="github",
        )

    gh_svc = _FakeRepoGitHubService("o/r", _sample_fullstack_files())
    llm = _FakeSectionLLM()

    orig_run = __import__("code_review.github.explorer", fromlist=["RepositoryExplorer"]).RepositoryExplorer.run_agents_on_files

    def flaky_run(self, owner, repo, paths, *, ref=None, agent_ids=None, **kw):
        if agent_ids == ["quality"]:
            raise RuntimeError("Simulated Ruff crash")
        return orig_run(self, owner, repo, paths, ref=ref, agent_ids=agent_ids, **kw)

    with patch("code_review.github.explorer.RepositoryExplorer.run_agents_on_files", flaky_run):
        res = mgr.execute_job(job.id, llm_client=llm, github_service=gh_svc)

    assert res["status"] == "PARTIAL"
    assert len(res["metrics"]["failed_agents"]) == 1
    assert res["metrics"]["failed_agents"][0]["agent"] == "quality"
    assert len(res["metrics"]["completed_agents"]) >= 5
    assert res["metrics"]["completed_report_sections"] == 11


def test_08_backend_restart_recovery_preserves_checkpoints_and_resumes(tmp_path: Path):
    _, sf = _make_isolated_env(tmp_path)
    mgr = InspectionJobManager(session_factory=sf)

    with sf() as db:
        conv = ConversationRecord(id="c1", user_id=None, title="RestartTest", mode="github")
        db.add(conv)
        db.commit()
        job = RepositoryInspectionJobRecord(
            id=str(uuid.uuid4()),
            conversation_id="c1",
            owner="o",
            repo="r",
            repository_full_name="o/r",
            branch="main",
            commit_sha="abc1234",
            prompt="Inspect o/r",
            chat_mode="github",
            idempotency_key="k1",
            status="RUNNING",
            current_stage="report_generation",
            last_completed_checkpoint="evidence_validation",
            discovery_payload_json={
                "overview": {"repository": "o/r", "branch": "main", "head_sha": "abc1234", "tech_stack": ["Python"], "root_files": ["README.md"], "top_directory_counts": {"<root>": 2}, "entry_points": []},
                "entries": [{"path": "README.md", "type": "blob", "size": 10}],
                "planned_paths": ["README.md"],
                "detected_layers": ["Documentation"],
                "layer_counts": {"Documentation": 1},
                "files_by_layer": {"Documentation": ["README.md"]},
                "root_files": ["README.md"],
            },
            retrieved_files_json={"README.md": "# Hi"},
            analysis_payload_json={
                "completed_agents": ["DiscoveryAgent"],
                "failed_agents": [],
                "verified_findings": [],
                "coverage": {"status": "COMPLETE", "metrics": {"total_discovered": 1, "total_retrieved": 1, "total_inspected": 1, "total_analysed": 1}},
                "coverage_markdown": "### Inspection Coverage Verification (`COMPLETE`)",
                "agent_reports": {"architecture": {}, "documentation": {}},
            },
            stage_states_json={
                "discovery": {"status": "COMPLETED"},
                "retrieval": {"status": "COMPLETED"},
                "inspection": {"status": "COMPLETED"},
                "agent_analysis": {"status": "COMPLETED"},
                "evidence_validation": {"status": "COMPLETED"},
                "report_generation": {"status": "RUNNING"},
                "persistence": {"status": "PENDING"},
            },
            report_sections_json=[
                {"key": REPORT_SECTIONS[0][0], "title": REPORT_SECTIONS[0][1], "status": "COMPLETED", "content": "## 1. Repository Overview\nAlready persisted!"}
            ],
        )
        db.add(job)
        db.commit()
        jid = job.id

    recovered = recover_orphaned_inspection_jobs(session_factory=sf)
    assert recovered == 1

    with sf() as db:
        j = db.query(RepositoryInspectionJobRecord).filter_by(id=jid).first()
        assert j is not None
        assert j.status == "PARTIAL"
        assert j.error_code == "SERVER_RESTARTED"
        mgr.prepare_resume_or_retry(db, jid, retry_failed_only=False)

    gh_svc = _FakeRepoGitHubService("o/r", {"README.md": "# Hi"})
    llm = _FakeSectionLLM()
    res = mgr.execute_job(jid, llm_client=llm, github_service=gh_svc)
    assert res["status"] == "COMPLETED"
    assert gh_svc.tree_calls == 0  # Skipped discovery checkpoint!
    assert len(llm.calls) == 10  # Section 1 preserved, generated remaining 10!


def test_06_07_11_api_endpoints_duplicate_prevention_sse_reconnect_and_chat_integration(tmp_path: Path):
    _, sf = _make_isolated_env(tmp_path)
    app = create_app()

    def override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db

    with sf() as db:
        user = UserRecord(id="api-u1", email="api@local", name="ApiUser")
        conv = ConversationRecord(id="api-conv1", user_id="api-u1", title="Ragvion Chat", mode="github")
        conn = GitHubConnectionRecord(
            user_id="api-u1",
            auth_method="oauth",
            github_username="kaushalkr585-cmd",
            encrypted_access_token=encrypt_secret("gho_secret_token"),
            connection_status="connected",
        )
        db.add_all([user, conv, conn])
        db.commit()

    token = create_access_token({"sub": "api-u1", "email": "api@local", "role": "user"})
    headers = {"Authorization": f"Bearer {token}"}
    mgr = InspectionJobManager(session_factory=sf)

    fake_svc = _FakeRepoGitHubService("kaushalkr585-cmd/Ragvion", _sample_fullstack_files(), extra_blobs=40)
    fake_llm = _FakeSectionLLM()

    with ExitStack() as stack:
        stack.enter_context(patch("code_review.db.database.get_session_factory", return_value=sf))
        stack.enter_context(patch.object(conversation_routes, "get_session_factory", return_value=sf))
        stack.enter_context(patch.object(inspection_routes, "get_session_factory", return_value=sf))
        stack.enter_context(patch.object(inspection_routes, "get_inspection_job_manager", return_value=mgr))
        stack.enter_context(patch.object(conversation_routes, "get_inspection_job_manager", return_value=mgr))
        stack.enter_context(patch("code_review.github.inspection_jobs.GitHubService", return_value=fake_svc))
        stack.enter_context(patch.object(inspection_routes, "GitHubService", return_value=fake_svc))
        stack.enter_context(patch("code_review.github.inspection_jobs.get_llm_client", return_value=fake_llm))
        stack.enter_context(patch.object(conversation_routes, "get_llm_client", return_value=fake_llm))
        stack.enter_context(patch("code_review.web.routes.conversation_routes.GitHubService", return_value=fake_svc, create=True))

        with TestClient(app) as client:
            # Scenario 11: Duplicate POST /api/inspections/jobs prevents creating duplicate simultaneous jobs
            with patch.object(mgr, "dispatch_background", return_value=True):
                r1 = client.post(
                    "/api/inspections/jobs",
                    json={"conversation_id": "api-conv1", "repository": "kaushalkr585-cmd/Ragvion", "prompt": "Inspect Ragvion"},
                    headers=headers,
                )
                r2 = client.post(
                    "/api/inspections/jobs",
                    json={"conversation_id": "api-conv1", "repository": "kaushalkr585-cmd/Ragvion", "prompt": "Inspect Ragvion"},
                    headers=headers,
                )
            assert r1.status_code == 202
            assert r1.json()["deduplicated"] is False
            assert r2.status_code == 202
            assert r2.json()["deduplicated"] is True
            assert r1.json()["job"]["id"] == r2.json()["job"]["id"]
            job_id = r1.json()["job"]["id"]

            # Execute job synchronously for deterministic replay & refresh assertions
            mgr.execute_job(job_id, llm_client=fake_llm, github_service=fake_svc)

            # Scenario 6: Browser refresh recovery via GET /api/inspections/conversations/{id}/jobs & GET /jobs/{id}
            list_res = client.get("/api/inspections/conversations/api-conv1/jobs", headers=headers)
            assert list_res.status_code == 200
            assert len(list_res.json()["jobs"]) == 1
            assert list_res.json()["jobs"][0]["status"] == "COMPLETED"

            detail_res = client.get(f"/api/inspections/jobs/{job_id}", headers=headers)
            assert detail_res.status_code == 200
            assert detail_res.json()["job"]["metrics"]["completed_report_sections"] == 11

            # Scenario 7: SSE replay from after_seq / Last-Event-ID
            sse_res = client.get(f"/api/inspections/jobs/{job_id}/events?after_seq=1", headers=headers)
            assert sse_res.status_code == 200
            assert "event: section_update" in sse_res.text
            assert "event: snapshot" in sse_res.text

            # Scenario 12: End-to-end chat SSE endpoint delegates full-repo inspection to durable background job!
            conv2_res = client.post("/api/conversations", json={"title": "Chat Inspect", "mode": "github"}, headers=headers)
            conv2_id = conv2_res.json()["id"]
            stream_res = client.post(
                f"/api/conversations/{conv2_id}/messages/stream",
                json={"content": "Inspect https://github.com/kaushalkr585-cmd/Ragvion repository", "mode": "github"},
                headers=headers,
            )
            assert stream_res.status_code == 200
            assert "event: inspection_job" in stream_res.text
            assert "event: token" in stream_res.text
            assert "event: done" in stream_res.text
            assert "NEXARION couldn't get a response in time" not in stream_res.text
