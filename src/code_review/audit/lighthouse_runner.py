"""Lighthouse runtime performance runner, ephemeral static server, and LHR parser."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import shutil
import socket
import threading
import time
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Literal

from code_review.audit.intelligence import probe_runtime_capabilities
from code_review.audit.models import (
    CoreWebVitals,
    LighthouseAuditResult,
    LighthouseOpportunity,
    LighthouseScores,
    RuntimeEnvironmentCapabilities,
)
from code_review.audit.sandbox import IsolatedAuditWorkspace, run_sandboxed_command

logger = logging.getLogger(__name__)


def validate_external_audit_url(raw_url: str) -> tuple[bool, str | None]:
    """Validate an external target URL with SSRF protection against private/metadata hosts."""
    clean = (raw_url or "").strip()
    if not clean:
        return False, "Target URL is empty."
    try:
        parsed = urllib.parse.urlparse(clean)
    except Exception:
        return False, "Invalid URL syntax."

    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False, "Only http:// or https:// URLs with a valid host are allowed."

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "URL hostname is missing."
    if hostname in {"localhost", "localhost.localdomain", "metadata.google.internal"} or hostname.endswith(".local"):
        return False, f"Blocked restricted hostname '{hostname}' for SSRF safety."

    try:
        ip_obj = ipaddress.ip_address(hostname)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            return False, f"Blocked private or link-local IP address '{hostname}'."
    except ValueError:
        try:
            infos = socket.getaddrinfo(hostname, None)
            for info in infos:
                addr_ip = ipaddress.ip_address(info[4][0])
                if addr_ip.is_private or addr_ip.is_loopback or addr_ip.is_link_local or addr_ip.is_reserved:
                    return False, f"Host '{hostname}' resolved to restricted internal IP '{addr_ip}'."
        except socket.gaierror:
            # Allow offline or DNS-mocked tests/environments to proceed to runner/error handling if DNS fails cleanly
            pass

    return True, None


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    """Static file handler confined to directory with SPA index.html fallback and no directory listing."""

    def log_message(self, format: str, *args: Any) -> None:
        return None

    def list_directory(self, path: str | os.PathLike[str]) -> Any:
        self.send_error(403, "Directory listing disabled")
        return None

    def send_head(self) -> Any:
        translated = self.translate_path(self.path)
        if not os.path.exists(translated):
            base_dir = Path(self.directory or ".")
            if (base_dir / "index.html").is_file() and not Path(urllib.parse.urlparse(self.path).path).suffix:
                self.path = "/index.html"
        return super().send_head()


class EphemeralStaticPreviewServer:
    """Serves a static build directory on 127.0.0.1 with an ephemeral OS-assigned port."""

    def __init__(self, static_dir: Path) -> None:
        self.static_dir = static_dir.resolve()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0
        self.url: str = ""

    def __enter__(self) -> EphemeralStaticPreviewServer:
        handler_cls = partial(_QuietStaticHandler, directory=str(self.static_dir))
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = int(self._server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}/"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None


def _round_score(raw_score: Any) -> float | None:
    if raw_score is None:
        return None
    try:
        return round(max(0.0, min(1.0, float(raw_score))) * 100.0, 1)
    except (TypeError, ValueError):
        return None


def _numeric_audit(audits: dict[str, Any], key: str) -> float | None:
    entry = audits.get(key)
    if not isinstance(entry, dict):
        return None
    val = entry.get("numericValue")
    if val is None:
        return None
    try:
        return round(float(val), 3)
    except (TypeError, ValueError):
        return None


def parse_lighthouse_json(
    lhr: dict[str, Any],
    *,
    target_url: str,
    source_mode: Literal["ephemeral_static_server", "external_url", "none"],
    form_factor: Literal["mobile", "desktop"] = "desktop",
    duration_ms: int = 0,
) -> LighthouseAuditResult:
    """Parse an authentic Lighthouse LHR JSON payload into structured scores, vitals, and opportunities."""
    categories = lhr.get("categories") if isinstance(lhr.get("categories"), dict) else {}
    audits = lhr.get("audits") if isinstance(lhr.get("audits"), dict) else {}

    scores = LighthouseScores(
        performance=_round_score((categories.get("performance") or {}).get("score")),
        accessibility=_round_score((categories.get("accessibility") or {}).get("score")),
        best_practices=_round_score((categories.get("best-practices") or {}).get("score")),
        seo=_round_score((categories.get("seo") or {}).get("score")),
    )

    metrics = CoreWebVitals(
        first_contentful_paint_ms=_numeric_audit(audits, "first-contentful-paint"),
        largest_contentful_paint_ms=_numeric_audit(audits, "largest-contentful-paint"),
        total_blocking_time_ms=_numeric_audit(audits, "total-blocking-time"),
        cumulative_layout_shift=_numeric_audit(audits, "cumulative-layout-shift"),
        speed_index_ms=_numeric_audit(audits, "speed-index"),
        interactive_ms=_numeric_audit(audits, "interactive"),
        interaction_to_next_paint_ms=_numeric_audit(audits, "interaction-to-next-paint"),
        time_to_first_byte_ms=_numeric_audit(audits, "server-response-time"),
    )

    opportunities: list[LighthouseOpportunity] = []
    diagnostics: list[dict[str, Any]] = []

    for audit_id, entry in audits.items():
        if not isinstance(entry, dict):
            continue
        score = entry.get("score")
        details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
        detail_type = details.get("type")
        if score is not None and isinstance(score, (int, float)) and score >= 0.9:
            continue

        if detail_type == "opportunity" or (
            isinstance(details.get("overallSavingsMs"), (int, float))
            or isinstance(details.get("overallSavingsBytes"), (int, float))
        ):
            sav_ms = details.get("overallSavingsMs")
            sav_bytes = details.get("overallSavingsBytes")
            sev: Literal["high", "medium", "low"] = "low"
            if (isinstance(sav_ms, (int, float)) and sav_ms >= 500) or (
                isinstance(sav_bytes, (int, float)) and sav_bytes >= 150_000
            ) or (isinstance(score, (int, float)) and score < 0.5):
                sev = "high"
            elif (isinstance(sav_ms, (int, float)) and sav_ms >= 150) or (
                isinstance(sav_bytes, (int, float)) and sav_bytes >= 40_000
            ):
                sev = "medium"

            opportunities.append(
                LighthouseOpportunity(
                    id=audit_id,
                    title=str(entry.get("title") or audit_id),
                    description=str(entry.get("description") or "")[:400],
                    display_value=str(entry.get("displayValue")) if entry.get("displayValue") else None,
                    score=round(float(score), 2) if isinstance(score, (int, float)) else None,
                    savings_ms=round(float(sav_ms), 1) if isinstance(sav_ms, (int, float)) else None,
                    savings_bytes=int(sav_bytes) if isinstance(sav_bytes, (int, float)) else None,
                    severity=sev,
                )
            )
        elif score is not None and isinstance(score, (int, float)) and score < 0.9 and entry.get("title"):
            diagnostics.append(
                {
                    "id": audit_id,
                    "title": str(entry.get("title")),
                    "score": round(float(score), 2),
                    "display_value": entry.get("displayValue"),
                }
            )

    opportunities.sort(
        key=lambda o: (-(o.savings_ms or 0.0), -(o.savings_bytes or 0), o.score or 1.0, o.id)
    )
    run_warnings = [str(w) for w in (lhr.get("runWarnings") or [])[:10] if w]

    return LighthouseAuditResult(
        status="COMPLETED",
        target_url=target_url,
        source_mode=source_mode,
        form_factor=form_factor,
        scores=scores,
        metrics=metrics,
        opportunities=opportunities[:20],
        diagnostics=diagnostics[:20],
        runtime_warnings=run_warnings,
        duration_ms=duration_ms,
    )


def run_lighthouse_on_url(
    url: str,
    *,
    source_mode: Literal["ephemeral_static_server", "external_url"],
    form_factor: Literal["mobile", "desktop"] = "desktop",
    runtime: RuntimeEnvironmentCapabilities | None = None,
    timeout_seconds: int = 120,
) -> LighthouseAuditResult:
    """Execute Lighthouse CLI against a URL if headless Chrome & Lighthouse exist; never fabricates."""
    rt = runtime or probe_runtime_capabilities()
    if not rt.chrome_available or not rt.chrome_path:
        return LighthouseAuditResult(
            status="UNAVAILABLE",
            target_url=url,
            source_mode=source_mode,
            form_factor=form_factor,
            reason="Headless Chrome/Chromium is not installed in the current runtime environment.",
        )

    lighthouse_bin = (os.environ.get("LIGHTHOUSE_BIN") or "").strip() or shutil.which("lighthouse")
    if not lighthouse_bin:
        return LighthouseAuditResult(
            status="UNAVAILABLE",
            target_url=url,
            source_mode=source_mode,
            form_factor=form_factor,
            reason="Lighthouse CLI binary (`lighthouse`) is not installed in the current runtime environment.",
        )

    if source_mode == "external_url":
        valid_url, err_msg = validate_external_audit_url(url)
        if not valid_url:
            return LighthouseAuditResult(
                status="FAILED",
                target_url=url,
                source_mode=source_mode,
                form_factor=form_factor,
                reason=err_msg,
            )

    started = time.perf_counter()
    with IsolatedAuditWorkspace(prefix="nexarion_lh_") as ws:
        out_path = ws.base_dir / "lighthouse_report.json"
        chrome_flags = "--headless=new --no-sandbox --disable-gpu --disable-dev-shm-usage"
        cmd = [
            lighthouse_bin,
            url,
            "--output=json",
            f"--output-path={out_path}",
            "--quiet",
            "--no-enable-error-reporting",
            f"--chrome-flags={chrome_flags}",
            "--only-categories=performance,accessibility,best-practices,seo",
        ]
        if form_factor == "desktop":
            cmd.append("--preset=desktop")

        res = run_sandboxed_command(
            cmd,
            cwd=ws.base_dir,
            sandbox_root=ws.base_dir,
            timeout_seconds=timeout_seconds,
            extra_env={"CHROME_PATH": rt.chrome_path},
        )
        duration_ms = int((time.perf_counter() - started) * 1000)

        if res.timed_out:
            return LighthouseAuditResult(
                status="TIMEOUT",
                target_url=url,
                source_mode=source_mode,
                form_factor=form_factor,
                reason=f"Lighthouse timed out after {timeout_seconds}s.",
                duration_ms=duration_ms,
            )

        if not out_path.is_file():
            return LighthouseAuditResult(
                status="FAILED",
                target_url=url,
                source_mode=source_mode,
                form_factor=form_factor,
                reason=res.combined_output[:500] or f"Lighthouse failed (exit code {res.exit_code}).",
                duration_ms=duration_ms,
            )

        try:
            lhr = json.loads(out_path.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(lhr, dict):
                raise ValueError("Lighthouse JSON root is not an object.")
        except Exception as exc:
            return LighthouseAuditResult(
                status="FAILED",
                target_url=url,
                source_mode=source_mode,
                form_factor=form_factor,
                reason=f"Failed parsing Lighthouse JSON output: {exc}",
                duration_ms=duration_ms,
            )

        return parse_lighthouse_json(
            lhr,
            target_url=url,
            source_mode=source_mode,
            form_factor=form_factor,
            duration_ms=duration_ms,
        )


def audit_frontend_runtime_performance(
    *,
    static_output_dir: Path | None = None,
    external_url: str | None = None,
    form_factor: Literal["mobile", "desktop"] = "desktop",
    runtime: RuntimeEnvironmentCapabilities | None = None,
) -> LighthouseAuditResult:
    """Run Lighthouse against either an external preview URL or a locally served static build directory."""
    rt = runtime or probe_runtime_capabilities()
    if external_url:
        return run_lighthouse_on_url(
            external_url,
            source_mode="external_url",
            form_factor=form_factor,
            runtime=rt,
        )

    if static_output_dir is not None and static_output_dir.is_dir():
        if not rt.chrome_available or not rt.lighthouse_available:
            return LighthouseAuditResult(
                status="UNAVAILABLE",
                source_mode="ephemeral_static_server",
                form_factor=form_factor,
                reason=(
                    "Headless Chrome/Chromium is not installed in the current runtime environment."
                    if not rt.chrome_available
                    else "Lighthouse CLI binary (`lighthouse`) is not installed in the current runtime environment."
                ),
            )
        with EphemeralStaticPreviewServer(static_output_dir) as srv:
            return run_lighthouse_on_url(
                srv.url,
                source_mode="ephemeral_static_server",
                form_factor=form_factor,
                runtime=rt,
            )

    return LighthouseAuditResult(
        status="SKIPPED",
        source_mode="none",
        form_factor=form_factor,
        reason="No static build output directory or live preview URL was available to audit.",
    )
