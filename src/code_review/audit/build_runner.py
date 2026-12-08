"""Isolated production build runner and generated artifact scanner."""

from __future__ import annotations

import gzip
import logging
import re
import shutil
import time
from pathlib import Path

from code_review.audit.intelligence import (
    build_project_intelligence_from_github,
    probe_runtime_capabilities,
)
from code_review.audit.models import (
    BuildArtifactFile,
    ProjectIntelligenceReport,
    RepositoryBuildSummary,
    RuntimeEnvironmentCapabilities,
    TargetBuildResult,
    WorkspaceBuildTarget,
)
from code_review.audit.sandbox import (
    IsolatedAuditWorkspace,
    resolve_sandbox_subpath,
    run_sandboxed_command,
)
from code_review.github.service import GitHubService

logger = logging.getLogger(__name__)

_OUTPUT_DIR_CANDIDATES = (
    "dist",
    "build",
    "out",
    ".next/static",
    ".nuxt/dist",
    ".output/public",
)

_ERROR_LINE_RE = re.compile(
    r"(?:error\s+TS\d+|^\s*ERROR\b|\bRollupError\b|\bSyntaxError\b|\bTypeError\b|\bReferenceError\b|"
    r"\bModuleNotFoundError\b|Build failed|Failed to compile|Cannot find module)",
    re.IGNORECASE,
)
_WARNING_LINE_RE = re.compile(
    r"(?:\bWARNING\b|\bWARN\b|chunks are larger than|(!)\s+Some chunks)",
    re.IGNORECASE,
)


def _classify_asset_type(ext: str, rel_path: str) -> str:
    lower_ext = ext.lower()
    if lower_ext == ".map" or rel_path.lower().endswith((".js.map", ".css.map")):
        return "sourcemap"
    if lower_ext in {".js", ".mjs", ".cjs"}:
        return "js"
    if lower_ext == ".css":
        return "css"
    if lower_ext in {".html", ".htm"}:
        return "html"
    if lower_ext == ".wasm":
        return "wasm"
    if lower_ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".ico"}:
        return "image"
    if lower_ext in {".woff", ".woff2", ".ttf", ".otf", ".eot"}:
        return "font"
    return "other"


def scan_build_output_directory(
    target_dir: Path,
    *,
    max_artifacts: int = 250,
) -> tuple[str | None, list[BuildArtifactFile], dict[str, int]]:
    """Discover build output folder and measure exact raw & gzipped artifact sizes."""
    chosen_dir: Path | None = None
    chosen_name: str | None = None

    for rel in _OUTPUT_DIR_CANDIDATES:
        cand = target_dir / rel
        if cand.is_dir() and any(cand.rglob("*")):
            chosen_dir = cand
            chosen_name = rel
            break

    if chosen_dir is None:
        return None, [], {
            "total_artifacts": 0,
            "total_size_bytes": 0,
            "total_gzip_bytes": 0,
            "js_bytes": 0,
            "css_bytes": 0,
            "sourcemap_count": 0,
        }

    artifacts: list[BuildArtifactFile] = []
    total_size = 0
    total_gzip = 0
    js_bytes = 0
    css_bytes = 0
    sourcemap_count = 0

    for item in chosen_dir.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(chosen_dir).as_posix()
        try:
            raw = item.read_bytes()
        except OSError:
            continue
        size_b = len(raw)
        gz_b = len(gzip.compress(raw, compresslevel=6)) if size_b <= 15 * 1024 * 1024 else size_b
        ext = item.suffix.lower()
        asset_type = _classify_asset_type(ext, rel)

        total_size += size_b
        total_gzip += gz_b
        if asset_type == "js":
            js_bytes += size_b
        elif asset_type == "css":
            css_bytes += size_b
        elif asset_type == "sourcemap":
            sourcemap_count += 1

        artifacts.append(
            BuildArtifactFile(
                relative_path=rel,
                size_bytes=size_b,
                gzip_size_bytes=gz_b,
                extension=ext,
                asset_type=asset_type,  # type: ignore[arg-type]
            )
        )

    artifacts.sort(key=lambda a: (-a.size_bytes, a.relative_path))
    return chosen_name, artifacts[:max_artifacts], {
        "total_artifacts": len(artifacts),
        "total_size_bytes": total_size,
        "total_gzip_bytes": total_gzip,
        "js_bytes": js_bytes,
        "css_bytes": css_bytes,
        "sourcemap_count": sourcemap_count,
    }


def _extract_diagnostics(log_text: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    seen_e: set[str] = set()
    seen_w: set[str] = set()

    for line in log_text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        if _ERROR_LINE_RE.search(clean) and clean not in seen_e:
            seen_e.add(clean)
            errors.append(clean[:300])
        elif _WARNING_LINE_RE.search(clean) and clean not in seen_w:
            seen_w.add(clean)
            warnings.append(clean[:300])

    return errors[:25], warnings[:20]


def _resolve_pm_executable(package_manager: str) -> tuple[str, str | None]:
    pm = package_manager if package_manager in {"npm", "pnpm", "yarn", "bun"} else "npm"
    resolved = shutil.which(pm)
    if resolved:
        return pm, resolved
    fallback = shutil.which("npm")
    return ("npm", fallback) if fallback else (pm, None)


def run_target_build(
    sandbox_root: Path,
    repo_dir: Path,
    target: WorkspaceBuildTarget,
    *,
    runtime: RuntimeEnvironmentCapabilities | None = None,
    install_timeout_s: int = 180,
    build_timeout_s: int = 180,
    skip_install_if_node_modules: bool = True,
) -> TargetBuildResult:
    """Execute dependency installation (--ignore-scripts) and production build for one Node target."""
    if target.ecosystem != "node" or not target.has_build_script:
        return TargetBuildResult(
            root_path=target.root_path,
            ecosystem=target.ecosystem,
            package_manager=target.package_manager,
            bundler=target.bundler,
            status="SKIPPED",
            skipped_reason="Target has no Node.js production build script.",
        )

    rt = runtime or probe_runtime_capabilities()
    if not rt.node_available:
        return TargetBuildResult(
            root_path=target.root_path,
            ecosystem=target.ecosystem,
            package_manager=target.package_manager,
            bundler=target.bundler,
            status="SKIPPED",
            skipped_reason="Node.js binary is unavailable in the current runtime environment.",
        )

    pm_name, pm_exe = _resolve_pm_executable(target.package_manager)
    if not pm_exe:
        return TargetBuildResult(
            root_path=target.root_path,
            ecosystem=target.ecosystem,
            package_manager=target.package_manager,
            bundler=target.bundler,
            status="SKIPPED",
            skipped_reason=f"Package manager binary '{target.package_manager}' (and npm fallback) not found.",
        )

    target_dir = resolve_sandbox_subpath(repo_dir, target.root_path)
    if not (target_dir / "package.json").is_file():
        return TargetBuildResult(
            root_path=target.root_path,
            ecosystem=target.ecosystem,
            package_manager=pm_name,
            bundler=target.bundler,
            status="FAILED",
            errors=[f"Expected manifest '{target.manifest_path}' not present in snapshot workspace."],
        )

    logs_parts: list[str] = []
    install_cmd_str: str | None = None
    install_ms: int | None = None

    has_node_modules = (target_dir / "node_modules").is_dir()
    if not (skip_install_if_node_modules and has_node_modules):
        has_lock = bool(target.lockfile_path) and (repo_dir / target.lockfile_path).is_file()
        if pm_name == "pnpm":
            install_args = (
                [pm_exe, "install", "--frozen-lockfile", "--ignore-scripts"]
                if has_lock
                else [pm_exe, "install", "--ignore-scripts"]
            )
        elif pm_name == "yarn":
            install_args = [pm_exe, "install", "--ignore-scripts"]
        elif pm_name == "bun":
            install_args = [pm_exe, "install", "--ignore-scripts"]
        else:
            install_args = (
                [pm_exe, "ci", "--ignore-scripts", "--no-audit", "--no-fund"]
                if has_lock
                else [pm_exe, "install", "--ignore-scripts", "--no-audit", "--no-fund"]
            )
        install_cmd_str = f"{pm_name} {' '.join(install_args[1:])}"
        inst_res = run_sandboxed_command(
            install_args,
            cwd=target_dir,
            sandbox_root=sandbox_root,
            timeout_seconds=install_timeout_s,
        )
        install_ms = inst_res.duration_ms
        logs_parts.append(f"$ {install_cmd_str}\n{inst_res.combined_output}")

        if inst_res.timed_out:
            errors, warnings = _extract_diagnostics(inst_res.combined_output)
            return TargetBuildResult(
                root_path=target.root_path,
                ecosystem=target.ecosystem,
                package_manager=pm_name,
                bundler=target.bundler,
                status="TIMEOUT",
                install_command=install_cmd_str,
                install_duration_ms=install_ms,
                errors=errors or [f"Dependency install timed out after {install_timeout_s}s."],
                warnings=warnings,
                logs_excerpt="\n".join(logs_parts)[-8000:],
            )

        if inst_res.exit_code != 0:
            errors, warnings = _extract_diagnostics(inst_res.combined_output)
            return TargetBuildResult(
                root_path=target.root_path,
                ecosystem=target.ecosystem,
                package_manager=pm_name,
                bundler=target.bundler,
                status="FAILED",
                install_command=install_cmd_str,
                install_duration_ms=install_ms,
                errors=errors or [f"Dependency install exited with code {inst_res.exit_code}."],
                warnings=warnings,
                logs_excerpt="\n".join(logs_parts)[-8000:],
            )

    build_args = [pm_exe, "run", "build"] if pm_name == "npm" else [pm_exe, "build"]
    build_cmd_str = f"{pm_name} {' '.join(build_args[1:])}"
    build_res = run_sandboxed_command(
        build_args,
        cwd=target_dir,
        sandbox_root=sandbox_root,
        timeout_seconds=build_timeout_s,
    )
    logs_parts.append(f"$ {build_cmd_str}\n{build_res.combined_output}")
    combined_logs = "\n".join(logs_parts)
    errors, warnings = _extract_diagnostics(build_res.combined_output)

    if build_res.timed_out:
        return TargetBuildResult(
            root_path=target.root_path,
            ecosystem=target.ecosystem,
            package_manager=pm_name,
            bundler=target.bundler,
            status="TIMEOUT",
            install_command=install_cmd_str,
            build_command=build_cmd_str,
            install_duration_ms=install_ms,
            build_duration_ms=build_res.duration_ms,
            errors=errors or [f"Production build timed out after {build_timeout_s}s."],
            warnings=warnings,
            logs_excerpt=combined_logs[-8000:],
        )

    typecheck_passed: bool | None = None
    typecheck_cmd_str: str | None = None
    if build_res.exit_code == 0 and target.has_typecheck_script:
        for tc_script in ("typecheck", "type-check"):
            if tc_script in target.scripts:
                tc_args = [pm_exe, "run", tc_script] if pm_name == "npm" else [pm_exe, tc_script]
                typecheck_cmd_str = f"{pm_name} {' '.join(tc_args[1:])}"
                tc_res = run_sandboxed_command(
                    tc_args,
                    cwd=target_dir,
                    sandbox_root=sandbox_root,
                    timeout_seconds=120,
                )
                typecheck_passed = (not tc_res.timed_out) and tc_res.exit_code == 0
                logs_parts.append(f"$ {typecheck_cmd_str}\n{tc_res.combined_output}")
                if not typecheck_passed:
                    tc_errs, _ = _extract_diagnostics(tc_res.combined_output)
                    errors.extend(tc_errs)
                break
        if typecheck_passed is None and "tsc" in target.scripts.get("build", "").lower():
            typecheck_passed = True

    output_dir, artifacts, metrics = scan_build_output_directory(target_dir)

    status = "SUCCESS" if build_res.exit_code == 0 else "FAILED"
    if status == "FAILED" and not errors:
        errors = [f"Build command `{build_cmd_str}` exited with status {build_res.exit_code}."]

    return TargetBuildResult(
        root_path=target.root_path,
        ecosystem=target.ecosystem,
        package_manager=pm_name,
        bundler=target.bundler,
        status=status,  # type: ignore[arg-type]
        install_command=install_cmd_str,
        build_command=build_cmd_str,
        typecheck_command=typecheck_cmd_str,
        install_duration_ms=install_ms,
        build_duration_ms=build_res.duration_ms,
        output_dir=output_dir,
        total_artifacts=metrics["total_artifacts"],
        total_size_bytes=metrics["total_size_bytes"],
        total_gzip_bytes=metrics["total_gzip_bytes"],
        js_bytes=metrics["js_bytes"],
        css_bytes=metrics["css_bytes"],
        sourcemap_count=metrics["sourcemap_count"],
        artifacts=artifacts,
        typecheck_passed=typecheck_passed,
        errors=errors[:25],
        warnings=warnings[:20],
        logs_excerpt="\n".join(logs_parts)[-8000:],
    )


def execute_repository_builds_in_workspace(
    workspace: IsolatedAuditWorkspace,
    intelligence: ProjectIntelligenceReport,
    *,
    install_timeout_s: int = 180,
    build_timeout_s: int = 180,
) -> RepositoryBuildSummary:
    """Run builds for all Node build targets present inside an already materialized workspace."""
    started = time.perf_counter()
    node_targets = [t for t in intelligence.build_targets if t.ecosystem == "node" and t.has_build_script]

    if not node_targets:
        return RepositoryBuildSummary(
            repository=intelligence.repository,
            branch=intelligence.branch,
            head_sha=intelligence.head_sha,
            overall_status="SKIPPED",
            targets=[],
            total_duration_ms=int((time.perf_counter() - started) * 1000),
            notes=["No Node.js/frontend build targets detected in repository."],
        )

    results: list[TargetBuildResult] = []
    for target in node_targets:
        results.append(
            run_target_build(
                workspace.base_dir,
                workspace.repo_dir,
                target,
                runtime=intelligence.runtime,
                install_timeout_s=install_timeout_s,
                build_timeout_s=build_timeout_s,
            )
        )

    statuses = {r.status for r in results}
    if statuses == {"SUCCESS"}:
        overall = "SUCCESS"
    elif "SUCCESS" in statuses:
        overall = "PARTIAL"
    elif statuses <= {"SKIPPED"}:
        overall = "SKIPPED"
    else:
        overall = "FAILED"

    notes: list[str] = []
    for res in results:
        if res.status == "SKIPPED" and res.skipped_reason:
            notes.append(f"{res.root_path}: {res.skipped_reason}")

    return RepositoryBuildSummary(
        repository=intelligence.repository,
        branch=intelligence.branch,
        head_sha=intelligence.head_sha,
        overall_status=overall,  # type: ignore[arg-type]
        targets=results,
        total_duration_ms=int((time.perf_counter() - started) * 1000),
        notes=notes,
    )


def run_repository_builds_from_github(
    service: GitHubService,
    owner: str,
    repo: str,
    *,
    branch: str | None = None,
    intelligence: ProjectIntelligenceReport | None = None,
    retain_workspace: bool = False,
) -> tuple[RepositoryBuildSummary, IsolatedAuditWorkspace | None]:
    """Download repo archive into an isolated workspace and execute detected production builds."""
    intel = intelligence or build_project_intelligence_from_github(service, owner, repo, ref=branch)
    workspace = IsolatedAuditWorkspace(retain_dir=retain_workspace)
    try:
        workspace.materialize_from_github(service, owner, repo, ref=intel.head_sha or intel.branch)
        summary = execute_repository_builds_in_workspace(workspace, intel)
        if retain_workspace:
            return summary, workspace
        workspace.cleanup()
        return summary, None
    except Exception:
        workspace.cleanup()
        raise
