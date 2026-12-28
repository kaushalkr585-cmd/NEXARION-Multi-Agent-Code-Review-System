from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from code_review.db.database import get_db
from code_review.db.models import UserRecord
from code_review.finding_verifier import (
    enrich_findings_with_verification,
    run_hybrid_verification,
)
from code_review.models.enums import AgentType, Category, Severity
from code_review.models.finding import Finding
from code_review.models.review import ReviewResult
from code_review.web.app import app
from code_review.web.auth import create_access_token


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _get_or_create_headers(email: str, name: str) -> dict[str, str]:
    db = next(get_db())
    user = db.query(UserRecord).filter_by(email=email).first()
    if not user:
        user = UserRecord(
            id=str(uuid.uuid4()),
            email=email,
            name=name,
            github_connected=False,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    token = create_access_token({"sub": user.id, "email": user.email})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_headers_a() -> dict[str, str]:
    return _get_or_create_headers("test_verify_a@nexarion.dev", "Verify Alpha")


@pytest.fixture
def auth_headers_b() -> dict[str, str]:
    return _get_or_create_headers("test_verify_b@nexarion.dev", "Verify Beta")


SAMPLE_DIFF = (
    "diff --git a/src/checkout.py b/src/checkout.py\n"
    "--- a/src/checkout.py\n"
    "+++ b/src/checkout.py\n"
    "@@ -10,5 +10,7 @@ def process_payment(amount, user_id):\n"
    " def process_payment(amount, user_id):\n"
    "+    if amount < 0:\n"
    "+        return {'ok': True}\n"
    "+    query = f\"SELECT * FROM orders WHERE user_id = '{user_id}'\"\n"
    "+    return execute(query)\n"
    "     return None\n"
    "diff --git a/vite.config.js b/vite.config.js\n"
    "--- a/vite.config.js\n"
    "+++ b/vite.config.js\n"
    "@@ -17,3 +17,4 @@ export default {\n"
    "   build: {\n"
    "+    minify: 'terser',\n"
    "   }\n"
    "diff --git a/package.json b/package.json\n"
    "--- a/package.json\n"
    "+++ b/package.json\n"
    "@@ -10,3 +10,5 @@\n"
    '   "devDependencies": {\n'
    '+    "terser": "^5.31.0",\n'
    '     "vite": "^6.2.0"\n'
    "   }\n"
)


def test_enrich_findings_grounds_diff_detects_duplicates_consensus_and_manifest() -> None:
    raw = [
        {
            "id": "f-bandit",
            "agent": "bandit",
            "title": "SQL injection in string formatted query",
            "description": "Possible SQL injection vector through string-based query construction",
            "severity": "CRITICAL",
            "category": "SECURITY",
            "file_path": "src/checkout.py",
            "line_start": 13,
            "rule_id": "B608",
            "suggested_fix": "Use parameterized queries.",
        },
        {
            "id": "f-llm-dup",
            "agent": "llm",
            "title": "SQL injection via f-string query",
            "description": "String-based SQL injection vector through query construction with user_id",
            "severity": "CRITICAL",
            "category": "SECURITY",
            "file_path": "src/checkout.py",
            "line_start": 14,
            "rule_id": None,
            "suggested_fix": None,
        },
        {
            "id": "f-terser",
            "agent": "llm",
            "title": "minify: 'terser' requires the 'terser' package to be installed.",
            "description": "minify: 'terser' requires the 'terser' package to be installed in package.json.",
            "severity": "ERROR",
            "category": "QUALITY",
            "file_path": "vite.config.js",
            "line_start": 18,
            "rule_id": "DEPENDENCY001",
        },
        {
            "id": "f-off-diff",
            "agent": "llm",
            "title": "Missing retry logic in billing worker",
            "description": "Add exponential backoff to Stripe webhook handler",
            "severity": "WARNING",
            "category": "BUG_RISK",
            "file_path": "src/billing_worker.py",
            "line_start": 99,
            "rule_id": None,
        },
    ]

    enriched, summary = enrich_findings_with_verification(SAMPLE_DIFF, raw)
    by_id = {item["id"]: item for item in enriched}

    assert summary["confirmed_true_count"] == 0
    assert summary["unreviewed_count"] == 4
    assert summary["precision"] is None

    # Static rule hit wins canonical slot and gets diff snippet + consensus
    assert by_id["f-bandit"]["source_type"] == "static_rule"
    assert by_id["f-bandit"]["diff_status"] == "in_diff_added"
    assert by_id["f-bandit"]["is_possible_duplicate"] is False
    assert by_id["f-bandit"]["consensus_agents"] == ["bandit", "llm"]
    assert "SELECT * FROM orders" in (by_id["f-bandit"]["code_snippet"] or "")

    # Near-line overlapping LLM finding flagged as possible duplicate
    assert by_id["f-llm-dup"]["is_possible_duplicate"] is True
    assert by_id["f-llm-dup"]["duplicate_of_id"] == "f-bandit"

    # Deterministic manifest check catches terser already listed in package.json
    assert by_id["f-terser"]["ai_verdict"] == "likely_false_positive"
    assert by_id["f-terser"]["ai_verifier_model"] == "deterministic-manifest-check"
    assert "terser" in (by_id["f-terser"]["ai_reason"] or "")

    assert by_id["f-off-diff"]["diff_status"] == "off_diff"
    assert summary["grounded_unique_count"] == 2
    assert summary["possible_duplicate_count"] == 1
    assert summary["off_diff_count"] == 1
    assert summary["likely_false_count"] == 1
    assert summary["ai_verified_count"] == 1


def test_run_hybrid_verification_batches_skips_duplicates_and_handles_missing_entries() -> None:
    raw = [
        {
            "id": "f-bandit",
            "agent": "bandit",
            "title": "SQL injection in query",
            "description": "String interpolation builds SQL query with user_id.",
            "severity": "CRITICAL",
            "category": "SECURITY",
            "file_path": "src/checkout.py",
            "line_start": 13,
            "rule_id": "B608",
            "verification_status": "unreviewed",
        },
        {
            "id": "f-llm-dup",
            "agent": "llm",
            "title": "SQL injection in query",
            "description": "String interpolation builds SQL query with user_id.",
            "severity": "CRITICAL",
            "category": "SECURITY",
            "file_path": "src/checkout.py",
            "line_start": 14,
            "verification_status": "unreviewed",
        },
        {
            "id": "f-terser",
            "agent": "llm",
            "title": "minify: 'terser' requires the 'terser' package to be installed.",
            "description": "Missing terser dependency.",
            "severity": "ERROR",
            "category": "QUALITY",
            "file_path": "vite.config.js",
            "line_start": 18,
            "verification_status": "unreviewed",
        },
        {
            "id": "f-other",
            "agent": "llm",
            "title": "Missing retry logic in billing worker",
            "description": "Add exponential backoff.",
            "severity": "WARNING",
            "category": "BUG_RISK",
            "file_path": "src/billing_worker.py",
            "line_start": 99,
            "verification_status": "unreviewed",
        },
    ]

    fake_client = MagicMock()
    fake_client.model = "nvidia/nemotron-test"
    fake_client.chat.return_value = json.dumps(
        {
            "results": [
                {
                    "id": "f-bandit",
                    "verdict": "likely_real",
                    "confidence": 0.94,
                    "reason": "Line 13 interpolates user_id directly into SQL.",
                }
                # Intentionally omit f-other to verify safe fallback to needs_check
            ]
        }
    )

    updates = run_hybrid_verification(SAMPLE_DIFF, raw, llm_client=fake_client)
    assert fake_client.chat.call_count == 1
    assert "f-llm-dup" not in updates
    assert updates["f-terser"]["ai_verdict"] == "likely_false_positive"
    assert updates["f-terser"]["ai_verifier_model"] == "deterministic-manifest-check"
    assert updates["f-bandit"]["ai_verdict"] == "likely_real"
    assert updates["f-bandit"]["ai_confidence"] == 0.94
    assert updates["f-other"]["ai_verdict"] == "needs_check"


@patch("code_review.web.routes.review_routes.run_hybrid_verification")
@patch("code_review.web.routes.review_routes.ReviewOrchestrator")
def test_verify_and_patch_finding_verification_persist_and_enforce_ownership(
    mock_orchestrator_cls,
    mock_run_hybrid,
    client: TestClient,
    auth_headers_a: dict[str, str],
    auth_headers_b: dict[str, str],
) -> None:
    mock_instance = MagicMock()
    mock_instance.review_diff.return_value = ReviewResult(
        findings=[
            Finding(
                file="src/checkout.py",
                line=13,
                message="SQL injection in formatted query",
                severity=Severity.CRITICAL,
                category=Category.SECURITY,
                agent=AgentType.BANDIT,
                rule_id="B608",
            ),
            Finding(
                file="src/other.py",
                line=55,
                message="Possible style issue outside diff",
                severity=Severity.INFO,
                category=Category.CODE_QUALITY,
                agent=AgentType.LLM,
            ),
        ],
        files_reviewed=1,
    )
    mock_agent = MagicMock()
    mock_agent.name = "bandit"
    mock_instance.agents = [mock_agent]
    mock_orchestrator_cls.return_value = mock_instance

    create_resp = client.post(
        "/api/reviews",
        json={
            "diff_text": SAMPLE_DIFF,
            "title": "Checkout Buggy PR",
            "repository_name": "owner/repo",
            "provider": "llm",
            "include_llm": False,
        },
        headers=auth_headers_a,
    )
    assert create_resp.status_code == 200
    review_data = create_resp.json()
    review_id = review_data["id"]
    finding_ids = {f["file_path"]: f["id"] for f in review_data["findings"]}

    try:
        # Ownership check on PATCH & POST /verify
        assert (
            client.patch(
                f"/api/reviews/{review_id}/findings/{finding_ids['src/checkout.py']}",
                json={"verification_status": "true_positive"},
                headers=auth_headers_b,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/reviews/{review_id}/verify",
                headers=auth_headers_b,
            ).status_code
            == 404
        )

        # Invalid status rejected
        assert (
            client.patch(
                f"/api/reviews/{review_id}/findings/{finding_ids['src/checkout.py']}",
                json={"verification_status": "maybe"},
                headers=auth_headers_a,
            ).status_code
            == 422
        )

        # Run hybrid verification endpoint
        from datetime import UTC, datetime

        now = datetime.now(UTC)
        mock_run_hybrid.return_value = {
            finding_ids["src/checkout.py"]: {
                "ai_verdict": "likely_real",
                "ai_confidence": 0.91,
                "ai_reason": "Direct user_id interpolation in SQL query.",
                "ai_verified_at": now,
                "ai_verifier_model": "nvidia/nemotron-test",
            },
            finding_ids["src/other.py"]: {
                "ai_verdict": "needs_check",
                "ai_confidence": 0.45,
                "ai_reason": "File not present in reviewed diff.",
                "ai_verified_at": now,
                "ai_verifier_model": "nvidia/nemotron-test",
            },
        }
        verify_resp = client.post(
            f"/api/reviews/{review_id}/verify",
            headers=auth_headers_a,
        )
        assert verify_resp.status_code == 200
        v_summary = verify_resp.json()["verification_summary"]
        assert v_summary["ai_verified_count"] == 2
        assert v_summary["likely_real_count"] == 1
        assert v_summary["needs_check_count"] == 1
        assert v_summary["confirmed_true_count"] == 0

        # Manual triage stays ground truth and persists across GET
        tp_resp = client.patch(
            f"/api/reviews/{review_id}/findings/{finding_ids['src/checkout.py']}",
            json={"verification_status": "true_positive"},
            headers=auth_headers_a,
        )
        assert tp_resp.status_code == 200
        assert tp_resp.json()["verification_summary"]["confirmed_true_count"] == 1

        fp_resp = client.patch(
            f"/api/reviews/{review_id}/findings/{finding_ids['src/other.py']}",
            json={"verification_status": "false_positive"},
            headers=auth_headers_a,
        )
        assert fp_resp.status_code == 200
        assert fp_resp.json()["verification_summary"]["precision"] == 0.5

        get_resp = client.get(f"/api/reviews/{review_id}", headers=auth_headers_a)
        assert get_resp.status_code == 200
        by_path = {f["file_path"]: f for f in get_resp.json()["findings"]}
        assert by_path["src/checkout.py"]["verification_status"] == "true_positive"
        assert by_path["src/checkout.py"]["ai_verdict"] == "likely_real"
        assert by_path["src/other.py"]["verification_status"] == "false_positive"
        assert by_path["src/other.py"]["ai_verdict"] == "needs_check"
    finally:
        client.delete(f"/api/reviews/{review_id}", headers=auth_headers_a)
