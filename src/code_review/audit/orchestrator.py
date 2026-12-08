"""Multi-agent Pydantic v2 repository audit orchestrator and durable background job manager."""

from __future__ import annotations

import concurrent.futures
import contextvars
import logging
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy.orm import Session

from code_review.audit.architecture_audit import run_architecture_audit
from code_review.audit.build_runner import execute_repository_builds_in_workspace
from code_review.audit.bundle_analyzer import analyze_repository_bundles
from code_review.audit.intelligence import (
    analyze_project_intelligence,
    probe_runtime_capabilities,
)
from code_review.audit.lighthouse_runner import audit_frontend_runtime_performance
from code_review.audit.models import (
    ArchitectureAuditReport,
    AuditErrorCategory,
    AuditErrorRecord,
    AuditFindingItem,
    AuditReport,
    BundleAnalysisReport,
    CommitHistorySnapshot,
    LighthouseAuditResult,
    ProjectIntelligenceReport,
    RepositoryBuildSummary,
    SecurityAuditReport,
)
from code_review.audit.sandbox import IsolatedAuditWorkspace
from code_review.audit.security_audit import run_security_audit
from code_review.db.database import get_engine, get_session_factory
from code_review.db.models import (
    Base,
    RepositoryAuditEventRecord,
    RepositoryAuditJobRecord,
    UserRecord,
)
from code_review.github.access_guard import GitHubAccessGuard, grant_scope, sanitize_audit_text
from code_review.github.auth_resolver import resolve_user_github_context
from code_review.github.discovery import summarize_repository_discovery
from code_review.github.explorer import RepositoryExplorer
from code_review.github.multi_agent_inspector import plan_stratified_inspection_files
from code_review.github.service import (
    GitHubApiError,
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubService,
    is_sensitive_repo_path,
)

logger = logging.getLogger(__name__)

AUDIT_STAGES: tuple[str, ...] = (
    "github_retrieval",
    "project_intelligence",
    "production_build",
    "lighthouse_performance",
    "bundle_analysis",
    "security_audit",
    "architecture_quality",
)

STAGE_PROGRESS_PCT: dict[str, int] = {
    "github_retrieval": 15,
    "project_intelligence": 30,
    "production_build": 50,
    "lighthouse_performance": 65,
    "bundle_analysis": 75,
    "security_audit": 88,
    "architecture_quality": 96,
}

_AUDIT_WORKERS_LOCK = threading.Lock()
_AUDIT_WORKERS: dict[str, threading.Thread] = {}
_AUDIT_TABLES_ENSURED = False

_SOURCE_READ_EXTS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".txt",
}


def ensure_audit_tables() -> None:
    global _AUDIT_TABLES_ENSURED
    if _AUDIT_TABLES_ENSURED:
        return
    try:
        engine = get_engine()
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Base.metadata.tables["repository_audit_jobs"],
                Base.metadata.tables["repository_audit_events"],
            ],
            checkfirst=True,
        )
        _AUDIT_TABLES_ENSURED = True
    except Exception as exc:
        logger.debug("Could not auto-ensure audit tables: %s", exc)


def classify_audit_exception(exc: Exception, *, has_github_token: bool) -> tuple[AuditErrorCategory, str]:
    """Map exceptions into explicit AuditErrorCategory codes with actionable user guidance."""
    if isinstance(exc, GitHubRateLimitError):
        return (
            "GITHUB_RATE_LIMIT",
            "Wait for GitHub API rate limit reset or authenticate with a GitHub App/OAuth token.",
        )
    if isinstance(exc, GitHubAuthError):
        if exc.error_code == "GITHUB_TOKEN_EXPIRED" or has_github_token:
            return (
                "GITHUB_AUTH_EXPIRED",
                "Reconnect your GitHub account in Settings or Pull Requests.",
            )
        return (
            "MISSING_GITHUB_TOKEN",
            "Connect your GitHub account to authorize access to private or gated repositories.",
        )
    if isinstance(exc, GitHubNotFoundError):
        return (
            "REPO_NOT_FOUND",
            "Verify owner/repo spelling, branch name, and repository visibility/permissions.",
        )
    if isinstance(exc, TimeoutError):
        return ("TOOL_TIMEOUT", "Increase timeout or re-run audit on a smaller workspace scope.")
    if isinstance(exc, GitHubApiError):
        if exc.error_code == "GITHUB_TIMEOUT":
            return ("TOOL_TIMEOUT", "GitHub API request timed out; retry the audit.")
        if exc.status_code in (401, 403):
            return ("GITHUB_AUTH_EXPIRED", "Verify GitHub authorization scopes and reconnect.")
        return ("NETWORK_FAILURE", "Check outbound network connectivity and GitHub API status.")
    return ("INTERNAL_ERROR", "Inspect audit logs for failure details and retry.")


def render_audit_report_markdown(report: AuditReport) -> str:
    """Render a strict, metrics-grounded Markdown engineering audit report."""
    lines: list[str] = [
        f"# Nexarion Engineering Audit Report: `{report.repository}`",
        "",
        f"- **Audit ID:** `{report.audit_id}`",
        f"- **Branch:** `{report.branch}`"
        + (f" (`{report.head_sha[:7]}`)" if report.head_sha else ""),
        f"- **Status:** **{report.status}**",
        f"- **Generated:** {report.generated_at}",
        f"- **Architecture Style:** `{report.intelligence.architecture_style}`",
        f"- **Detected Stack:** {', '.join(report.intelligence.tech_stack) or 'None detected'}",
        "",
        "## Executive Summary",
        report.executive_summary or "Audit completed.",
        "",
    ]

    if report.commits.total_returned > 0:
        lines.extend(
            [
                "## Commit History Snapshot",
                f"- **Commits Analyzed:** {report.commits.total_returned}",
                f"- **Contributors:** {len(report.commits.contributors)}",
                "",
            ]
        )

    if report.build is not None:
        lines.extend(
            [
                "## Production Build Execution",
                f"- **Overall Build Status:** `{report.build.overall_status}`",
                f"- **Isolation Mode:** `{report.build.sandbox_isolation}`",
            ]
        )
        for t in report.build.targets:
            extra = f" — `{t.skipped_reason}`" if t.skipped_reason else f" — `{t.total_artifacts}` artifacts ({t.total_size_bytes // 1024} KB)"
            lines.append(f"- Target `{t.root_path}` ({t.package_manager}): **{t.status}**{extra}")
        lines.append("")

    if report.lighthouse is not None:
        lh = report.lighthouse
        lines.extend(
            [
                "## Lighthouse Runtime Performance",
                f"- **Lighthouse Status:** `{lh.status}`"
                + (f" ({lh.reason})" if lh.reason else ""),
            ]
        )
        if lh.status == "COMPLETED":
            lines.append(
                f"- **Scores:** Performance `{lh.scores.performance}`, Accessibility `{lh.scores.accessibility}`, "
                f"Best Practices `{lh.scores.best_practices}`, SEO `{lh.scores.seo}`"
            )
            lines.append(
                f"- **Web Vitals:** LCP `{lh.metrics.largest_contentful_paint_ms}` ms, "
                f"FCP `{lh.metrics.first_contentful_paint_ms}` ms, "
                f"TBT `{lh.metrics.total_blocking_time_ms}` ms, "
                f"CLS `{lh.metrics.cumulative_layout_shift}`"
            )
        lines.append("")

    if report.bundle is not None:
        b = report.bundle
        lines.extend(
            [
                "## Bundle Footprint Analysis",
                f"- **Status:** `{b.status}` (`{b.measurement_mode}`)",
                f"- **Total JS:** {b.total_js_bytes // 1024} KB raw / {b.total_js_gzip_bytes // 1024} KB gzip",
                f"- **Code Splitting Detected:** {b.code_splitting_detected}",
                "",
            ]
        )

    if report.security is not None:
        s = report.security
        lines.extend(
            [
                "## Security & Dependency Audit",
                f"- **Files Scanned:** {s.files_scanned} | **Dependencies Checked:** {s.dependencies_checked} (`{s.dependency_audit_source}`)",
                f"- **Severity Counts:** Critical `{s.critical_count}`, High `{s.high_count}`, Medium `{s.medium_count}`, Low `{s.low_count}`",
                "",
            ]
        )

    if report.architecture is not None:
        a = report.architecture
        lines.extend(
            [
                "## Architecture & Code Quality",
                f"- **Source Files Analyzed:** {a.files_analyzed} ({a.total_lines_of_code} LOC)",
                f"- **Circular Dependencies:** {a.circular_dependencies_count} | **Duplication Clusters:** {a.duplication_clusters} | **Avg Complexity:** {a.average_complexity}",
                "",
            ]
        )

    if report.unified_findings:
        lines.append(f"## Prioritized Findings ({len(report.unified_findings)})")
        for item in report.unified_findings[:35]:
            loc = f"`{item.file_path}:{item.line}`" if item.file_path and item.line else (f"`{item.file_path}`" if item.file_path else "repo")
            lines.append(f"- **[{item.severity.upper()} | {item.domain}]** `{item.rule_id}` ({loc}): {item.title} — _{item.recommendation}_")
        lines.append("")

    if report.recommendations:
        lines.append("## Actionable Engineering Recommendations")
        for idx, rec in enumerate(report.recommendations[:15], start=1):
            lines.append(f"{idx}. {rec}")
        lines.append("")

    if report.errors:
        lines.append("## Stage Errors & Warnings")
        for err in report.errors:
            lines.append(f"- **[{err.category}]** ({err.stage}): {err.message} — _{err.action_hint}_")
        lines.append("")

    return "\n".join(lines).strip()


def _read_source_files_from_workspace(repo_dir: Path, max_files: int = 160) -> dict[str, str]:
    files_map: dict[str, str] = {}
    ignored_dirs = {"node_modules", ".git", ".venv", "venv", "dist", "build", ".next", "coverage", "__pycache__"}
    for fp in repo_dir.rglob("*"):
        if not fp.is_file():
            continue
        rel = fp.relative_to(repo_dir).as_posix()
        if any(seg in ignored_dirs for seg in rel.split("/")):
            continue
        if is_sensitive_repo_path(rel):
            continue
        if fp.suffix.lower() not in _SOURCE_READ_EXTS and not PurePosixPath(rel.lower()).name.startswith(("dockerfile", "caddyfile")):
            continue
        try:
            if fp.stat().st_size > 150_000:
                continue
            files_map[rel] = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if len(files_map) >= max_files:
            break
    return files_map


def _unify_findings(
    *,
    lighthouse: LighthouseAuditResult | None,
    bundle: BundleAnalysisReport | None,
    security: SecurityAuditReport | None,
    architecture: ArchitectureAuditReport | None,
) -> list[AuditFindingItem]:
    items: list[AuditFindingItem] = []
    idx = 0

    if security:
        for sf in security.secret_findings:
            idx += 1
            items.append(
                AuditFindingItem(
                    id=f"audit-{idx}",
                    domain="security",
                    severity=sf.severity,
                    rule_id=sf.rule_id,
                    title=f"Exposed secret ({sf.secret_type})",
                    detail=f"Detected masked credential pattern in `{sf.file_path}:{sf.line}`: `{sf.redacted_preview}`",
                    file_path=sf.file_path,
                    line=sf.line,
                    recommendation=sf.recommendation,
                )
            )
        for vf in security.vulnerability_findings:
            idx += 1
            items.append(
                AuditFindingItem(
                    id=f"audit-{idx}",
                    domain="security",
                    severity=vf.severity,
                    rule_id=vf.advisory_id,
                    title=f"Vulnerable dependency `{vf.package_name}@{vf.installed_version}`",
                    detail=vf.summary,
                    file_path=vf.manifest_path,
                    recommendation=(
                        f"Upgrade `{vf.package_name}` to `{vf.fixed_version}` or newer."
                        if vf.fixed_version
                        else f"Review advisory `{vf.advisory_id}` and patch or replace `{vf.package_name}`."
                    ),
                )
            )
        for pf in security.posture_findings:
            idx += 1
            items.append(
                AuditFindingItem(
                    id=f"audit-{idx}",
                    domain="security",
                    severity=pf.severity,
                    rule_id=pf.rule_id,
                    title=pf.title,
                    detail=pf.detail,
                    file_path=pf.file_path,
                    line=pf.line,
                    recommendation=pf.recommendation,
                )
            )

    if lighthouse and lighthouse.status == "COMPLETED":
        for opp in lighthouse.opportunities:
            idx += 1
            items.append(
                AuditFindingItem(
                    id=f"audit-{idx}",
                    domain="performance",
                    severity=opp.severity,
                    rule_id=f"LH-{opp.id}",
                    title=opp.title,
                    detail=opp.display_value or opp.description or opp.title,
                    file_path=lighthouse.target_url,
                    recommendation=opp.description or f"Address Lighthouse opportunity `{opp.id}`.",
                )
            )

    if bundle:
        for bf in bundle.findings:
            idx += 1
            items.append(
                AuditFindingItem(
                    id=f"audit-{idx}",
                    domain="bundle",
                    severity=bf.severity,
                    rule_id=bf.rule_id,
                    title=bf.title,
                    detail=bf.detail,
                    file_path=bf.file_path,
                    recommendation=bf.recommendation,
                )
            )

    if architecture:
        for af in architecture.findings:
            idx += 1
            items.append(
                AuditFindingItem(
                    id=f"audit-{idx}",
                    domain="architecture",
                    severity=af.severity,
                    rule_id=af.rule_id,
                    title=af.title,
                    detail=af.detail,
                    file_path=af.file_path,
                    line=af.line,
                    recommendation=af.recommendation,
                )
            )

    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    items.sort(key=lambda it: (sev_rank.get(it.severity, 4), it.domain, it.file_path or "", it.line or 0))
    return items[:200]


def execute_repository_audit(
    *,
    service: GitHubService,
    owner: str,
    repo: str,
    branch: str | None = None,
    audit_id: str | None = None,
    target_url: str | None = None,
    run_build: bool = True,
    run_lighthouse: bool = True,
    check_online_osv: bool = True,
    form_factor: str = "desktop",
    use_archive_snapshot: bool = True,
    progress_callback: Callable[[str, str, int, str, dict[str, Any] | None], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> AuditReport:
    """Execute the end-to-end 7-stage multi-agent engineering audit synchronously."""
    aid = audit_id or str(uuid.uuid4())
    started_all = time.perf_counter()
    stage_timings: dict[str, int] = {}
    errors: list[AuditErrorRecord] = []

    def _emit(stage: str, level: str, message: str, payload: dict[str, Any] | None = None) -> None:
        if progress_callback:
            progress_callback(stage, level, STAGE_PROGRESS_PCT.get(stage, 0), message, payload)

    def _check_cancel() -> bool:
        return bool(is_cancelled and is_cancelled())

    # Stage 1: GitHub Retrieval (details, full tree, paginated commit history)
    t0 = time.perf_counter()
    _emit("github_retrieval", "info", f"Retrieving repository metadata, file tree, and commit history for {owner}/{repo}...", None)
    details = service.get_repository_details(owner, repo)
    target_branch = (branch or details.get("default_branch") or "main").strip()
    tree_data = service.get_repository_tree(owner, repo, ref=target_branch, recursive=True)
    commits_summary = service.summarize_commit_history(owner, repo, branch=target_branch, limit=60)
    commits_snapshot = CommitHistorySnapshot(
        total_returned=int(commits_summary.get("total_returned", 0)),
        latest_sha=(commits_summary.get("commits") or [{}])[0].get("sha") if commits_summary.get("commits") else None,
        date_range=commits_summary.get("date_range") or {},
        contributors=commits_summary.get("contributors") or [],
        recent_commits=(commits_summary.get("commits") or [])[:20],
    )
    stage_timings["github_retrieval"] = int((time.perf_counter() - t0) * 1000)

    # Fetch manifests cleanly via RepositoryExplorer for accurate ProjectIntelligence even if build is skipped
    entries = tree_data.get("entries") or []
    discovery = summarize_repository_discovery(entries)
    explorer = RepositoryExplorer(service)
    manifest_candidates = [
        p
        for p in discovery["manifest_paths"]
        if not p.lower().startswith((".agents/", ".agent/", ".claude/", ".cursor/"))
    ][:15]
    manifest_contents: dict[str, str] = {}
    if manifest_candidates:
        fetched_manifests = explorer.fetch_files_concurrently(
            owner,
            repo,
            manifest_candidates,
            ref=target_branch,
            max_files=15,
            max_bytes_per_file=40_000,
        )
        for p, item in fetched_manifests.items():
            if not item.get("blocked") and item.get("content"):
                manifest_contents[p] = str(item["content"])

    # Stage 2: Project Intelligence
    t1 = time.perf_counter()
    runtime = probe_runtime_capabilities()
    intelligence: ProjectIntelligenceReport = analyze_project_intelligence(
        owner,
        repo,
        tree_data,
        manifest_contents,
        branch=target_branch,
        runtime=runtime,
    )
    stage_timings["project_intelligence"] = int((time.perf_counter() - t1) * 1000)
    _emit(
        "project_intelligence",
        "info",
        f"Detected `{intelligence.architecture_style}` architecture ({', '.join(intelligence.tech_stack[:6]) or 'generic stack'}).",
        {"architecture_style": intelligence.architecture_style, "tech_stack": intelligence.tech_stack},
    )

    if _check_cancel():
        return AuditReport(
            audit_id=aid,
            repository=f"{owner}/{repo}",
            branch=target_branch,
            head_sha=tree_data.get("sha"),
            status="CANCELLED",
            generated_at=datetime.now(UTC).isoformat(),
            duration_ms=int((time.perf_counter() - started_all) * 1000),
            intelligence=intelligence,
            commits=commits_snapshot,
            executive_summary="Audit cancelled by user before build and deep static stages.",
            stage_timings_ms=stage_timings,
        )

    workspace: IsolatedAuditWorkspace | None = None
    files_map: dict[str, str] = dict(manifest_contents)
    build_summary: RepositoryBuildSummary | None = None
    lighthouse_res: LighthouseAuditResult | None = None

    try:
        # Optionally materialize full tarball into sandbox when build/deep scan runs and archive works
        if use_archive_snapshot and (run_build or intelligence.capabilities.can_execute_production_build_here):
            try:
                workspace = IsolatedAuditWorkspace(retain_dir=True)
                workspace.materialize_from_github(service, owner, repo, ref=tree_data.get("sha") or target_branch)
                ws_files = _read_source_files_from_workspace(workspace.repo_dir)
                if ws_files:
                    files_map.update(ws_files)
            except Exception as arch_exc:
                logger.debug("Archive snapshot unavailable (%s); falling back to stratified API file fetch.", arch_exc)
                if workspace is not None:
                    workspace.cleanup()
                    workspace = None

        # If workspace wasn't materialized (e.g. run_build=False or unit test), fetch stratified source files via API
        if len(files_map) <= len(manifest_contents) and discovery["total_blobs"] > 0:
            plan = plan_stratified_inspection_files(discovery, max_total_files=36)
            strat_paths = [p for p in plan.get("selected_paths", []) if p not in files_map][:32]
            if strat_paths:
                fetched_src = explorer.fetch_files_concurrently(
                    owner,
                    repo,
                    strat_paths,
                    ref=target_branch,
                    max_files=32,
                    max_bytes_per_file=45_000,
                )
                for p, item in fetched_src.items():
                    if not item.get("blocked") and item.get("content"):
                        files_map[p] = str(item["content"])

        # Stage 3: Isolated Production Build
        t2 = time.perf_counter()
        _emit("production_build", "info", "Evaluating isolated production build targets...", None)
        if not run_build:
            build_summary = RepositoryBuildSummary(
                repository=f"{owner}/{repo}",
                branch=target_branch,
                head_sha=tree_data.get("sha"),
                overall_status="SKIPPED",
                notes=["Production build execution disabled in audit options."],
            )
        elif workspace is not None:
            build_summary = execute_repository_builds_in_workspace(workspace, intelligence)
            if build_summary.overall_status == "FAILED":
                errors.append(
                    AuditErrorRecord(
                        category="BUILD_FAILED",
                        stage="production_build",
                        message="One or more production build targets failed.",
                        recoverable=True,
                        action_hint="Inspect build logs in the build section to fix dependency or compiler errors.",
                    )
                )
        else:
            build_summary = RepositoryBuildSummary(
                repository=f"{owner}/{repo}",
                branch=target_branch,
                head_sha=tree_data.get("sha"),
                overall_status="SKIPPED",
                notes=["Sandbox tarball snapshot was not materialized; production build skipped."],
            )
        stage_timings["production_build"] = int((time.perf_counter() - t2) * 1000)

        # Stage 4: Lighthouse Runtime Performance
        t3 = time.perf_counter()
        _emit("lighthouse_performance", "info", "Checking runtime web performance & Lighthouse capabilities...", None)
        static_output_path: Path | None = None
        if workspace is not None and build_summary:
            for t_res in build_summary.targets:
                if t_res.status == "SUCCESS" and t_res.output_dir:
                    base_target = workspace.repo_dir if t_res.root_path == "." else (workspace.repo_dir / t_res.root_path)
                    cand_dir = (base_target / t_res.output_dir).resolve()
                    if cand_dir.is_dir():
                        static_output_path = cand_dir
                        break

        if not run_lighthouse:
            lighthouse_res = LighthouseAuditResult(
                status="SKIPPED",
                reason="Lighthouse auditing disabled in request options.",
            )
        else:
            ff = "mobile" if form_factor == "mobile" else "desktop"
            lighthouse_res = audit_frontend_runtime_performance(
                static_output_dir=static_output_path,
                external_url=target_url,
                form_factor=ff,  # type: ignore[arg-type]
                runtime=runtime,
            )
            if lighthouse_res.status == "UNAVAILABLE":
                errors.append(
                    AuditErrorRecord(
                        category="CHROME_OR_LIGHTHOUSE_UNAVAILABLE",
                        stage="lighthouse_performance",
                        message=lighthouse_res.reason or "Headless Chrome/Lighthouse unavailable.",
                        recoverable=True,
                        action_hint="Install Chromium + Lighthouse CLI in the worker environment to capture Web Vitals.",
                    )
                )
        stage_timings["lighthouse_performance"] = int((time.perf_counter() - t3) * 1000)

        # Stage 5: JS Bundle Analysis
        t4 = time.perf_counter()
        _emit("bundle_analysis", "info", "Analyzing JavaScript bundle artifacts, splitting, and dependencies...", None)
        bundle_report = analyze_repository_bundles(
            intelligence,
            build_summary=build_summary,
            manifest_contents=manifest_contents,
            source_files=files_map,
            workspace_repo_dir=workspace.repo_dir if workspace else None,
        )
        stage_timings["bundle_analysis"] = int((time.perf_counter() - t4) * 1000)
    finally:
        if workspace is not None:
            workspace.cleanup()

    if _check_cancel():
        return AuditReport(
            audit_id=aid,
            repository=f"{owner}/{repo}",
            branch=target_branch,
            head_sha=tree_data.get("sha"),
            status="CANCELLED",
            generated_at=datetime.now(UTC).isoformat(),
            duration_ms=int((time.perf_counter() - started_all) * 1000),
            intelligence=intelligence,
            commits=commits_snapshot,
            build=build_summary,
            lighthouse=lighthouse_res,
            bundle=bundle_report,
            errors=errors,
            executive_summary="Audit cancelled before security and AST architecture stages.",
            stage_timings_ms=stage_timings,
        )

    # Stages 6 & 7: Run Security Audit & AST Architecture Audit concurrently via specialized passes
    _emit("security_audit", "info", "Running security scanner (secrets, OSV CVEs, SAST posture) and AST architecture analysis in parallel...", None)
    t5 = time.perf_counter()
    security_report: SecurityAuditReport
    arch_report: ArchitectureAuditReport

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        sec_fut = pool.submit(
            contextvars.copy_context().run,
            run_security_audit,
            files_map,
            manifest_contents=manifest_contents,
            check_online_osv=check_online_osv,
        )
        arch_fut = pool.submit(
            contextvars.copy_context().run,
            run_architecture_audit,
            files_map,
        )
        security_report = sec_fut.result()
        arch_report = arch_fut.result()

    elapsed_parallel = int((time.perf_counter() - t5) * 1000)
    stage_timings["security_audit"] = elapsed_parallel
    stage_timings["architecture_quality"] = elapsed_parallel
    _emit("architecture_quality", "info", f"Completed AST & quality inspection across {arch_report.files_analyzed} source files.", None)

    unified = _unify_findings(
        lighthouse=lighthouse_res,
        bundle=bundle_report,
        security=security_report,
        architecture=arch_report,
    )

    recommendations: list[str] = []
    seen_recs: set[str] = set()
    for item in unified:
        if item.recommendation and item.recommendation not in seen_recs:
            seen_recs.add(item.recommendation)
            recommendations.append(item.recommendation)
        if len(recommendations) >= 12:
            break

    has_partial = bool(errors) or security_report.status == "PARTIAL" or (bundle_report and bundle_report.status == "PARTIAL")
    overall_status = "PARTIAL" if has_partial else "COMPLETED"

    crit_count = sum(1 for f in unified if f.severity == "critical")
    high_count = sum(1 for f in unified if f.severity == "high")
    exec_summary = (
        f"Inspected `{owner}/{repo}` (`{target_branch}`, {intelligence.total_indexed_files} indexed files, "
        f"style `{intelligence.architecture_style}`). Identified {len(unified)} total findings "
        f"({crit_count} critical, {high_count} high). "
        f"Build status: `{build_summary.overall_status if build_summary else 'SKIPPED'}`; "
        f"Lighthouse status: `{lighthouse_res.status if lighthouse_res else 'SKIPPED'}`; "
        f"Bundle mode: `{bundle_report.measurement_mode}`."
    )

    return AuditReport(
        audit_id=aid,
        repository=f"{owner}/{repo}",
        branch=target_branch,
        head_sha=tree_data.get("sha"),
        status=overall_status,  # type: ignore[arg-type]
        generated_at=datetime.now(UTC).isoformat(),
        duration_ms=int((time.perf_counter() - started_all) * 1000),
        intelligence=intelligence,
        commits=commits_snapshot,
        build=build_summary,
        lighthouse=lighthouse_res,
        bundle=bundle_report,
        security=security_report,
        architecture=arch_report,
        unified_findings=unified,
        executive_summary=exec_summary,
        recommendations=recommendations,
        errors=errors,
        stage_timings_ms=stage_timings,
    )


def serialize_audit_job(job: RepositoryAuditJobRecord, *, include_report: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": job.id,
        "user_id": job.user_id,
        "repository": job.repository_full_name,
        "owner": job.owner,
        "repo": job.repo,
        "branch": job.branch,
        "head_sha": job.head_sha,
        "target_url": job.target_url,
        "options": job.options_json or {},
        "status": job.status,
        "current_stage": job.current_stage,
        "progress_percent": int(job.progress_percent or 0),
        "cancel_requested": bool(job.cancel_requested),
        "stage_states": job.stage_states_json or {},
        "error_category": job.error_category,
        "error_message": job.error_message,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }
    if include_report:
        out["report"] = job.report_json or None
        out["summary_markdown"] = job.summary_markdown or ""
    return out


def _append_audit_event(
    db: Session,
    job: RepositoryAuditJobRecord,
    *,
    event_type: str,
    level: str,
    message: str,
    payload: dict[str, Any] | None = None,
) -> int:
    last_row = (
        db.query(RepositoryAuditEventRecord.seq)
        .filter(RepositoryAuditEventRecord.job_id == job.id)
        .order_by(RepositoryAuditEventRecord.seq.desc())
        .first()
    )
    next_seq = (int(last_row[0]) + 1) if last_row else 1
    ev = RepositoryAuditEventRecord(
        job_id=job.id,
        seq=next_seq,
        event_type=event_type,
        level=level,
        message=sanitize_audit_text(message, max_len=1000),
        payload_json=payload or {},
    )
    db.add(ev)
    db.commit()
    return next_seq


class AuditJobManager:
    """Durable background job manager for multi-stage repository engineering audits."""

    def create_job(
        self,
        db: Session,
        *,
        user_id: str | None,
        owner: str,
        repo: str,
        branch: str = "main",
        target_url: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> RepositoryAuditJobRecord:
        ensure_audit_tables()
        stage_states = {st: {"status": "PENDING"} for st in AUDIT_STAGES}
        job = RepositoryAuditJobRecord(
            user_id=user_id,
            repository_full_name=f"{owner}/{repo}",
            owner=owner,
            repo=repo,
            branch=branch,
            target_url=target_url,
            options_json=options or {},
            status="PENDING",
            current_stage="github_retrieval",
            progress_percent=0,
            stage_states_json=stage_states,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        _append_audit_event(
            db,
            job,
            event_type="created",
            level="info",
            message=f"Created audit job `{job.id}` for `{owner}/{repo}` ({branch}).",
            payload={"job_id": job.id, "repository": f"{owner}/{repo}", "branch": branch},
        )
        return job

    def get_job(self, db: Session, job_id: str, *, user_id: str | None = None) -> RepositoryAuditJobRecord | None:
        ensure_audit_tables()
        q = db.query(RepositoryAuditJobRecord).filter(RepositoryAuditJobRecord.id == job_id)
        if user_id is not None:
            q = q.filter(
                (RepositoryAuditJobRecord.user_id == user_id) | (RepositoryAuditJobRecord.user_id.is_(None))
            )
        return q.first()

    def list_jobs(
        self,
        db: Session,
        *,
        user_id: str | None = None,
        repository: str | None = None,
        limit: int = 20,
    ) -> list[RepositoryAuditJobRecord]:
        ensure_audit_tables()
        q = db.query(RepositoryAuditJobRecord)
        if user_id is not None:
            q = q.filter(
                (RepositoryAuditJobRecord.user_id == user_id) | (RepositoryAuditJobRecord.user_id.is_(None))
            )
        if repository:
            q = q.filter(RepositoryAuditJobRecord.repository_full_name == repository.strip())
        return q.order_by(RepositoryAuditJobRecord.created_at.desc()).limit(min(100, max(1, limit))).all()

    def cancel_job(
        self,
        db: Session,
        job_id: str,
        *,
        user_id: str | None = None,
    ) -> RepositoryAuditJobRecord | None:
        job = self.get_job(db, job_id, user_id=user_id)
        if job is None:
            return None
        if job.status in ("COMPLETED", "PARTIAL", "FAILED", "CANCELLED"):
            return job
        job.cancel_requested = True
        if job.status == "PENDING":
            job.status = "CANCELLED"
            job.completed_at = datetime.now(UTC)
        db.commit()
        db.refresh(job)
        _append_audit_event(
            db,
            job,
            event_type="cancel_requested",
            level="warning",
            message="Cancellation requested for audit job.",
            payload={"job_id": job.id, "status": job.status},
        )
        return job

    def dispatch_background(self, job_id: str) -> None:
        with _AUDIT_WORKERS_LOCK:
            existing = _AUDIT_WORKERS.get(job_id)
            if existing and existing.is_alive():
                return

            def _runner() -> None:
                try:
                    self._execute_job_worker(job_id)
                finally:
                    with _AUDIT_WORKERS_LOCK:
                        _AUDIT_WORKERS.pop(job_id, None)

            thread = threading.Thread(target=_runner, name=f"audit-job-{job_id[:8]}", daemon=True)
            _AUDIT_WORKERS[job_id] = thread
            thread.start()

    def _execute_job_worker(self, job_id: str) -> None:
        session_factory = get_session_factory()
        with session_factory() as db:
            job = db.query(RepositoryAuditJobRecord).filter(RepositoryAuditJobRecord.id == job_id).first()
            if not job or job.cancel_requested or job.status == "CANCELLED":
                return

            user = (
                db.query(UserRecord).filter(UserRecord.id == job.user_id).first()
                if job.user_id
                else None
            )
            resolved = resolve_user_github_context(db, user)
            has_token = bool(resolved.token)

            job.status = "RUNNING"
            job.started_at = datetime.now(UTC)
            db.commit()

            try:
                grant = GitHubAccessGuard.authorize_explicit_rest_operation(
                    db=db,
                    user=user,
                    operation="get_repository_tree",
                    allowed_operations={
                        "get_repository_details",
                        "get_repository_tree",
                        "get_commit_history",
                        "fetch_file",
                        "download_repository_archive",
                    },
                    repository=job.repository_full_name,
                    require_connected=False,
                    reason=f"Background multi-agent audit job {job.id}",
                )
                gh_service = GitHubService(
                    resolved.token,
                    cache_scope=resolved.cache_scope,
                    access_grant=grant,
                    bound_user=user,
                    db=db,
                )

                opts = job.options_json or {}

                def _on_progress(
                    stage: str,
                    level: str,
                    pct: int,
                    msg: str,
                    payload: dict[str, Any] | None,
                ) -> None:
                    db.refresh(job)
                    stages = dict(job.stage_states_json or {})
                    # Mark earlier stages completed cleanly
                    seen_cur = False
                    for st in AUDIT_STAGES:
                        if st == stage:
                            stages[st] = {"status": "RUNNING", "message": msg}
                            seen_cur = True
                        elif not seen_cur and stages.get(st, {}).get("status") != "FAILED":
                            stages[st] = {"status": "COMPLETED"}
                    job.current_stage = stage
                    job.progress_percent = pct
                    job.stage_states_json = stages
                    db.commit()
                    _append_audit_event(
                        db,
                        job,
                        event_type="progress",
                        level=level,
                        message=msg,
                        payload={"stage": stage, "progress_percent": pct, **(payload or {})},
                    )

                def _is_cancelled() -> bool:
                    db.refresh(job)
                    return bool(job.cancel_requested)

                with grant_scope(grant):
                    report = execute_repository_audit(
                        service=gh_service,
                        owner=job.owner,
                        repo=job.repo,
                        branch=job.branch,
                        audit_id=job.id,
                        target_url=job.target_url,
                        run_build=bool(opts.get("run_build", True)),
                        run_lighthouse=bool(opts.get("run_lighthouse", True)),
                        check_online_osv=bool(opts.get("check_online_osv", True)),
                        form_factor=str(opts.get("form_factor") or "desktop"),
                        use_archive_snapshot=bool(opts.get("use_archive_snapshot", True)),
                        progress_callback=_on_progress,
                        is_cancelled=_is_cancelled,
                    )

                md_report = render_audit_report_markdown(report)
                final_stages = {st: {"status": "COMPLETED"} for st in AUDIT_STAGES}
                job.head_sha = report.head_sha
                job.status = report.status
                job.progress_percent = 100 if report.status in ("COMPLETED", "PARTIAL") else job.progress_percent
                job.stage_states_json = final_stages
                job.report_json = report.model_dump()
                job.summary_markdown = md_report
                job.completed_at = datetime.now(UTC)
                if report.errors:
                    job.error_category = report.errors[0].category
                    job.error_message = report.errors[0].message
                db.commit()
                _append_audit_event(
                    db,
                    job,
                    event_type="completed",
                    level="info" if report.status == "COMPLETED" else "warning",
                    message=f"Audit finished with status `{report.status}` ({len(report.unified_findings)} findings).",
                    payload={"status": report.status, "findings_count": len(report.unified_findings)},
                )
            except Exception as exc:
                cat, hint = classify_audit_exception(exc, has_github_token=has_token)
                safe_msg = sanitize_audit_text(f"{exc}", max_len=600)
                logger.warning("Audit job %s failed [%s]: %s", job.id, cat, safe_msg)
                stages = dict(job.stage_states_json or {})
                stages[job.current_stage] = {"status": "FAILED", "error_category": cat, "message": safe_msg}
                job.status = "FAILED"
                job.error_category = cat
                job.error_message = f"{safe_msg} ({hint})"
                job.stage_states_json = stages
                job.completed_at = datetime.now(UTC)
                db.commit()
                _append_audit_event(
                    db,
                    job,
                    event_type="failed",
                    level="error",
                    message=f"[{cat}] {safe_msg} — {hint}",
                    payload={"error_category": cat, "action_hint": hint},
                )


_AUDIT_JOB_MANAGER = AuditJobManager()


def get_audit_job_manager() -> AuditJobManager:
    return _AUDIT_JOB_MANAGER


def recover_orphaned_audit_jobs() -> int:
    """Mark interrupted RUNNING/PENDING audit jobs on startup as FAILED with INTERNAL_ERROR recovery note."""
    ensure_audit_tables()
    session_factory = get_session_factory()
    count = 0
    with session_factory() as db:
        orphans = (
            db.query(RepositoryAuditJobRecord)
            .filter(RepositoryAuditJobRecord.status.in_(["PENDING", "RUNNING"]))
            .all()
        )
        for job in orphans:
            job.status = "FAILED"
            job.error_category = "INTERNAL_ERROR"
            job.error_message = "Audit worker interrupted during server restart; please re-trigger audit."
            job.completed_at = datetime.now(UTC)
            count += 1
        if count:
            db.commit()
    return count
