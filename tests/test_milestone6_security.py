"""Milestone 6 tests for secret redaction, dependency CVE auditing, and security posture checks."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import httpx

from code_review.audit import (
    extract_dependencies_from_manifests,
    redact_secret_value,
    run_security_audit,
    scan_files_for_secrets,
)


class TestRedactedSecretScanner:
    def test_detects_secrets_and_never_leaks_raw_values(self) -> None:
        raw_gh = "ghp_" + "AbCdEf1234567890XyZaBcDeF123456"
        raw_aws = "AKIA1234567890ABCDEF"
        raw_db = "postgresql://admin:SuperSecretPass99@db.example.com:5432/prod"
        files = {
            "src/config.py": (
                f'GITHUB_PAT = "{raw_gh}"\n'
                f'AWS_ID = "{raw_aws}"\n'
                f'DB_URI = "{raw_db}"\n'
                'ENV_TOKEN = os.environ.get("API_KEY")\n'
            ),
            ".env.example": 'API_KEY="placeholder_not_real_secret_value"\n',
        }

        findings = scan_files_for_secrets(files)
        assert len(findings) == 3
        serialized = json.dumps([f.model_dump() for f in findings])
        assert raw_gh not in serialized
        assert raw_aws not in serialized
        assert "SuperSecretPass99" not in serialized
        assert "[REDACTED_CREDS]" in serialized
        assert "...****..." in serialized

    def test_redact_secret_value_helpers(self) -> None:
        assert redact_secret_value("-----BEGIN RSA PRIVATE KEY-----") == "[REDACTED_PRIVATE_KEY]"
        assert redact_secret_value("short") == "[REDACTED_SECRET]"
        masked = redact_secret_value("nvapi-abcdefghijklmnopqrstuvwxyz")
        assert masked.startswith("nvap")
        assert masked.endswith("yz")
        assert "ghijkl" not in masked


class TestDependencyAndPostureAudit:
    def test_extracts_dependencies_and_queries_osv(self) -> None:
        files = {
            "frontend/package.json": json.dumps(
                {"dependencies": {"lodash": "^4.17.20", "react": "^18.3.1"}}
            ),
            "backend/requirements.txt": "fastapi==0.115.0\nrequests==2.31.0\n",
            "backend/Dockerfile": "FROM python:3.12-slim\nCOPY .env /app/.env\nCMD [\"python\", \"app.py\"]\n",
            "backend/app.py": (
                "app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_credentials=True)\n"
                "import httpx\nhttpx.get('https://api.example.com', verify=False)\n"
            ),
        }

        deps = extract_dependencies_from_manifests(files)
        dep_names = {(d.ecosystem, d.name, d.version) for d in deps}
        assert ("npm", "lodash", "4.17.20") in dep_names
        assert ("PyPI", "requests", "2.31.0") in dep_names

        fake_osv_resp = httpx.Response(
            200,
            json={
                "results": [
                    {
                        "vulns": [
                            {
                                "id": "GHSA-xxxx-yyyy-zzzz",
                                "aliases": ["CVE-2021-23337"],
                                "summary": "Command injection in lodash template",
                                "database_specific": {"severity": "HIGH"},
                                "affected": [
                                    {"ranges": [{"events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}]}
                                ],
                            }
                        ]
                    },
                    {"vulns": []},
                    {"vulns": []},
                    {"vulns": []},
                ]
            },
        )

        class _FakeClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> _FakeClient:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                return fake_osv_resp

        with patch("code_review.audit.security_audit.httpx.Client", _FakeClient):
            report = run_security_audit(files, check_online_osv=True)

        assert report.status == "COMPLETED"
        assert report.dependencies_checked == 4
        assert len(report.vulnerability_findings) == 1
        assert report.vulnerability_findings[0].advisory_id == "CVE-2021-23337"
        assert report.vulnerability_findings[0].fixed_version == "4.17.21"

        posture_rules = {f.rule_id for f in report.posture_findings}
        assert {"SEC-DOCKER001", "SEC-DOCKER002", "SEC-CORS001", "SEC-TLS001"} <= posture_rules

    def test_osv_offline_gracefully_marks_partial(self) -> None:
        files = {"requirements.txt": "fastapi==0.115.0\n"}

        class _FailClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> _FailClient:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                raise httpx.ConnectError("offline")

        with patch("code_review.audit.security_audit.httpx.Client", _FailClient):
            report = run_security_audit(files, check_online_osv=True)

        assert report.status == "PARTIAL"
        assert report.dependency_audit_source == "osv_unavailable"
        assert report.notes
