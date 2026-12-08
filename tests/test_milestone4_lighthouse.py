"""Milestone 4 tests for Lighthouse runtime runner, SSRF guard, ephemeral server, and LHR parser."""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from unittest.mock import patch

from code_review.audit import (
    EphemeralStaticPreviewServer,
    RuntimeEnvironmentCapabilities,
    audit_frontend_runtime_performance,
    parse_lighthouse_json,
    run_lighthouse_on_url,
    validate_external_audit_url,
)
from code_review.audit.sandbox import CommandExecutionResult


class TestSSRFAndPreviewServer:
    def test_validate_external_url_blocks_internal_hosts(self) -> None:
        assert validate_external_audit_url("http://127.0.0.1:8000")[0] is False
        assert validate_external_audit_url("http://169.254.169.254/latest/meta-data")[0] is False
        assert validate_external_audit_url("http://localhost:3000")[0] is False
        assert validate_external_audit_url("file:///etc/passwd")[0] is False
        assert validate_external_audit_url("https://93.184.216.34/")[0] is True

    def test_ephemeral_static_server_serves_spa_routes(self, tmp_path: Path) -> None:
        dist = tmp_path / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text("<html><body>NEXARION SPA</body></html>", encoding="utf-8")
        (dist / "assets" / "app.js").write_text("console.log(1);", encoding="utf-8")

        with EphemeralStaticPreviewServer(dist) as srv:
            assert srv.port > 0
            with urllib.request.urlopen(srv.url, timeout=5) as resp:
                assert resp.status == 200
                assert b"NEXARION SPA" in resp.read()
            # Clean SPA history route falls back to index.html
            with urllib.request.urlopen(f"{srv.url}audits/123", timeout=5) as spa_resp:
                assert spa_resp.status == 200
                assert b"NEXARION SPA" in spa_resp.read()


class TestLighthouseRunnerAndParser:
    def test_unavailable_never_fabricates_scores(self, tmp_path: Path) -> None:
        rt_no_chrome = RuntimeEnvironmentCapabilities(chrome_available=False, lighthouse_available=False)
        res = run_lighthouse_on_url(
            "https://93.184.216.34/",
            source_mode="external_url",
            runtime=rt_no_chrome,
        )
        assert res.status == "UNAVAILABLE"
        assert res.scores.performance is None
        assert res.metrics.largest_contentful_paint_ms is None
        assert "Chrome" in (res.reason or "")

        dist = tmp_path / "dist"
        dist.mkdir()
        res_static = audit_frontend_runtime_performance(static_output_dir=dist, runtime=rt_no_chrome)
        assert res_static.status == "UNAVAILABLE"
        assert res_static.scores.performance is None

    def test_parse_lighthouse_json_extracts_vitals_and_opportunities(self) -> None:
        sample_lhr = {
            "categories": {
                "performance": {"score": 0.84},
                "accessibility": {"score": 0.96},
                "best-practices": {"score": 1.0},
                "seo": {"score": 0.92},
            },
            "audits": {
                "first-contentful-paint": {"numericValue": 920.5},
                "largest-contentful-paint": {"numericValue": 1850.2},
                "total-blocking-time": {"numericValue": 110.0},
                "cumulative-layout-shift": {"numericValue": 0.025},
                "speed-index": {"numericValue": 1410.0},
                "interactive": {"numericValue": 2100.0},
                "interaction-to-next-paint": {"numericValue": 85.0},
                "server-response-time": {"numericValue": 45.2},
                "unused-javascript": {
                    "title": "Reduce unused JavaScript",
                    "description": "Remove dead code from vendor chunks.",
                    "score": 0.35,
                    "displayValue": "Potential savings of 180 KiB",
                    "details": {
                        "type": "opportunity",
                        "overallSavingsMs": 640.0,
                        "overallSavingsBytes": 184320,
                    },
                },
                "render-blocking-resources": {
                    "title": "Eliminate render-blocking resources",
                    "score": 0.72,
                    "details": {
                        "type": "opportunity",
                        "overallSavingsMs": 220.0,
                        "overallSavingsBytes": 24000,
                    },
                },
                "uses-long-cache-ttl": {
                    "title": "Serve static assets with an efficient cache policy",
                    "score": 0.5,
                    "displayValue": "3 resources found",
                    "details": {"type": "table"},
                },
            },
            "runWarnings": ["The page may not be loading as expected because test warning."],
        }
        parsed = parse_lighthouse_json(
            sample_lhr,
            target_url="http://127.0.0.1:4173/",
            source_mode="ephemeral_static_server",
        )
        assert parsed.status == "COMPLETED"
        assert parsed.scores.performance == 84.0
        assert parsed.scores.accessibility == 96.0
        assert parsed.scores.best_practices == 100.0
        assert parsed.scores.seo == 92.0
        assert parsed.metrics.first_contentful_paint_ms == 920.5
        assert parsed.metrics.largest_contentful_paint_ms == 1850.2
        assert parsed.metrics.cumulative_layout_shift == 0.025
        assert parsed.metrics.time_to_first_byte_ms == 45.2
        assert parsed.opportunities[0].id == "unused-javascript"
        assert parsed.opportunities[0].severity == "high"
        assert parsed.opportunities[0].savings_bytes == 184320
        assert parsed.diagnostics[0]["id"] == "uses-long-cache-ttl"

    def test_end_to_end_static_preview_with_mocked_lighthouse_cli(self, tmp_path: Path) -> None:
        dist = tmp_path / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<html><body>OK</body></html>", encoding="utf-8")

        fake_rt = RuntimeEnvironmentCapabilities(
            chrome_available=True,
            lighthouse_available=True,
            chrome_path="/usr/bin/chromium",
        )

        def _fake_cmd(args: list[str], **kwargs: object) -> CommandExecutionResult:
            out_arg = next(a for a in args if a.startswith("--output-path="))
            out_file = Path(out_arg.split("=", 1)[1])
            out_file.write_text(
                json.dumps(
                    {
                        "categories": {
                            "performance": {"score": 0.91},
                            "accessibility": {"score": 0.95},
                            "best-practices": {"score": 0.92},
                            "seo": {"score": 0.90},
                        },
                        "audits": {
                            "largest-contentful-paint": {"numericValue": 1200.0},
                        },
                    }
                ),
                encoding="utf-8",
            )
            return CommandExecutionResult(
                command="lighthouse",
                cwd=str(kwargs.get("cwd", "")),
                exit_code=0,
                timed_out=False,
                duration_ms=250,
                stdout="",
                stderr="",
            )

        with (
            patch.dict(os.environ, {"LIGHTHOUSE_BIN": "/usr/local/bin/lighthouse"}, clear=False),
            patch("code_review.audit.lighthouse_runner.run_sandboxed_command", side_effect=_fake_cmd),
        ):
            res = audit_frontend_runtime_performance(static_output_dir=dist, runtime=fake_rt)

        assert res.status == "COMPLETED"
        assert res.source_mode == "ephemeral_static_server"
        assert res.scores.performance == 91.0
        assert res.metrics.largest_contentful_paint_ms == 1200.0
