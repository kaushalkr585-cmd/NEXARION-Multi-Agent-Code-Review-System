from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from code_review.db.database import get_db
from code_review.db.models import UserRecord
from code_review.finding_verifier import enrich_findings_with_verification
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
)


def test_enrich_findings_grounds_diff_detects_duplicates_and_consensus() -> None:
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

    # Unreviewed findings are never auto-marked confirmed true
    assert summary["confirmed_true_count"] == 0
    assert summary["unreviewed_count"] == 3
    assert summary["precision"] is None

    # Static rule hit on changed line wins canonical slot and gets diff snippet + consensus
    assert by_id["f-bandit"]["source_type"] == "static_rule"
    assert by_id["f-bandit"]["diff_status"] == "in_diff_added"
    assert by_id["f-bandit"]["is_possible_duplicate"] is False
    assert by_id["f-bandit"]["consensus_agents"] == ["bandit", "llm"]
    assert "SELECT * FROM orders" in (by_id["f-bandit"]["code_snippet"] or "")

    # Near-line overlapping LLM finding is flagged as possible duplicate
    assert by_id["f-llm-dup"]["is_possible_duplicate"] is True
    assert by_id["f-llm-dup"]["duplicate_of_id"] == "f-bandit"
    assert by_id["f-llm-dup"]["source_type"] == "llm"

    # Unrelated missing file is marked off_diff
    assert by_id["f-off-diff"]["diff_status"] == "off_diff"
    assert by_id["f-off-diff"]["code_snippet"] is None

    assert summary["grounded_unique_count"] == 1
    assert summary["possible_duplicate_count"] == 1
    assert summary["off_diff_count"] == 1


@patch("code_review.web.routes.review_routes.ReviewOrchestrator")
def test_patch_finding_verification_persists_and_enforces_ownership(
    mock_orchestrator_cls,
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
    assert review_data["verification_summary"]["confirmed_true_count"] == 0
    assert review_data["verification_summary"]["grounded_unique_count"] == 1
    assert review_data["verification_summary"]["off_diff_count"] == 1

    # Another user cannot mutate someone else's finding
    forbidden = client.patch(
        f"/api/reviews/{review_id}/findings/{finding_ids['src/checkout.py']}",
        json={"verification_status": "true_positive"},
        headers=auth_headers_b,
    )
    assert forbidden.status_code == 404

    # Invalid status is rejected with 422
    invalid = client.patch(
        f"/api/reviews/{review_id}/findings/{finding_ids['src/checkout.py']}",
        json={"verification_status": "maybe"},
        headers=auth_headers_a,
    )
    assert invalid.status_code == 422

    # Mark first finding as true_positive and second as false_positive
    tp_resp = client.patch(
        f"/api/reviews/{review_id}/findings/{finding_ids['src/checkout.py']}",
        json={"verification_status": "true_positive"},
        headers=auth_headers_a,
    )
    assert tp_resp.status_code == 200
    assert tp_resp.json()["verification_summary"]["confirmed_true_count"] == 1
    assert tp_resp.json()["verification_summary"]["precision"] == 1.0

    fp_resp = client.patch(
        f"/api/reviews/{review_id}/findings/{finding_ids['src/other.py']}",
        json={"verification_status": "false_positive"},
        headers=auth_headers_a,
    )
    assert fp_resp.status_code == 200
    summary = fp_resp.json()["verification_summary"]
    assert summary["confirmed_true_count"] == 1
    assert summary["false_positive_count"] == 1
    assert summary["unreviewed_count"] == 0
    assert summary["precision"] == 0.5

    # Persisted across GET /api/reviews/{review_id}
    try:
        get_resp = client.get(f"/api/reviews/{review_id}", headers=auth_headers_a)
        assert get_resp.status_code == 200
        fetched = get_resp.json()
        statuses = {f["file_path"]: f["verification_status"] for f in fetched["findings"]}
        assert statuses["src/checkout.py"] == "true_positive"
        assert statuses["src/other.py"] == "false_positive"
        assert fetched["verification_summary"]["precision"] == 0.5
    finally:
        client.delete(f"/api/reviews/{review_id}", headers=auth_headers_a)
