"""Stratified multi-agent repository inspection pipeline using shared RepositoryContext."""

from __future__ import annotations

import logging
import re
from pathlib import PurePosixPath
from typing import Any, Callable

from code_review.github.context_manager import RepositoryContext, get_repo_context_manager
from code_review.github.discovery import (
    SOURCE_EXTENSIONS,
    classify_file_layer,
    discover_manifests,
    is_manifest_path,
    summarize_repository_discovery,
)
from code_review.github.security_analyzer import validate_findings_evidence
from code_review.github.verification import CoverageValidationGate, InspectionStatus

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, str], None]

_HIGH_SIGNAL_STEMS = (
    "main",
    "app",
    "server",
    "index",
    "config",
    "settings",
    "routes",
    "router",
    "api",
    "auth",
    "rag",
    "retriev",
    "embed",
    "vector",
    "chroma",
    "faiss",
    "ingest",
    "chunk",
    "llm",
    "agent",
    "pipeline",
    "service",
    "database",
    "db",
    "model",
    "schema",
    "controller",
    "middleware",
    "dockerfile",
    "docker-compose",
    "caddyfile",
    "nginx",
    "readme",
)


def _score_candidate_path(path: str, prompt_terms: set[str]) -> tuple[int, int, str]:
    """Rank candidate files inside a layer by architectural signal and prompt match."""
    norm = path.replace("\\", "/").strip("/")
    lower = norm.lower()
    p = PurePosixPath(lower)
    name = p.name
    stem = p.stem
    score = 0

    for tok in _HIGH_SIGNAL_STEMS:
        if tok in stem or tok in lower:
            score += 4
    if p.suffix in SOURCE_EXTENSIONS:
        score += 3
    if is_manifest_path(norm):
        score += 5
    if name.startswith("readme"):
        score += 12
    for term in prompt_terms:
        if len(term) >= 3 and term in lower:
            score += 8
    # Prefer shallower primary modules slightly over deeply nested helpers
    depth_penalty = norm.count("/")
    return (-score, depth_penalty, lower)


def plan_stratified_inspection_files(
    discovery: dict[str, Any],
    *,
    prompt: str = "",
    max_total_files: int = 40,
) -> dict[str, Any]:
    """Select balanced representative files across EVERY detected architectural layer.

    Guarantees that frontend, backend, AI/ML, database, API, infra, tests, and docs
    all receive coverage when present, instead of letting any single directory dominate.
    """
    files_by_layer: dict[str, list[str]] = discovery.get("files_by_layer") or {}
    manifest_paths: list[str] = discovery.get("manifest_paths") or []
    prompt_terms = {
        tok
        for tok in re.findall(r"[a-zA-Z0-9_]{3,}", (prompt or "").lower())
        if tok not in {"repo", "repository", "github", "inspect", "review", "file", "files", "read", "explain"}
    }

    # Layer allocation weights (guaranteed minimum 2 when available, scaled proportionally up to max_total_files).
    layer_targets: list[tuple[str, int, int]] = [
        # (layer_name, min_quota, ideal_quota)
        ("Backend", 3, 9),
        ("AI/ML", 2, 7),
        ("API", 2, 6),
        ("Database", 2, 5),
        ("Frontend", 2, 7),
        ("Infrastructure", 2, 6),
        ("Tests", 2, 5),
        ("Documentation", 1, 3),
        ("Scripts", 1, 2),
        ("Configuration", 1, 3),
    ]

    ranked_by_layer: dict[str, list[str]] = {}
    for layer, paths in files_by_layer.items():
        if layer == "Agent skills":
            continue
        ranked_by_layer[layer] = sorted(
            paths,
            key=lambda p: _score_candidate_path(p, prompt_terms),
        )

    # Fallback: if a repo contains ONLY Agent skills (e.g., skills pack repo), include them cleanly.
    if not any(ranked_by_layer.values()) and files_by_layer.get("Agent skills"):
        ranked_by_layer["Agent skills"] = sorted(
            files_by_layer["Agent skills"],
            key=lambda p: _score_candidate_path(p, prompt_terms),
        )

    selected: list[str] = []
    seen: set[str] = set()
    selected_by_layer: dict[str, list[str]] = {}

    def add_path(layer: str, path: str) -> None:
        if path in seen or len(selected) >= max_total_files:
            return
        seen.add(path)
        selected.append(path)
        selected_by_layer.setdefault(layer, []).append(path)

    # Pass 0: Always include key root README & primary non-skill manifests first so doc/stack validation passes.
    for mp in manifest_paths:
        if mp.lower().startswith((".agents/", ".agent/", ".claude/", ".cursor/")):
            continue
        layer = classify_file_layer(mp)
        if mp.count("/") <= 1 or "requirements" in mp.lower() or "package.json" in mp.lower() or "dockerfile" in mp.lower() or "docker-compose" in mp.lower() or "caddyfile" in mp.lower() or "nginx" in mp.lower():
            add_path(layer, mp)
            if len(selected) >= min(10, max_total_files):
                break

    # Pass 1: Guarantee minimum quota from EVERY present layer so zero detected layers have 0 coverage.
    for layer, min_q, _ in layer_targets:
        candidates = ranked_by_layer.get(layer, [])
        if not candidates:
            continue
        already = len(selected_by_layer.get(layer, []))
        for path in candidates:
            if already >= min_q or len(selected) >= max_total_files:
                break
            if path not in seen:
                add_path(layer, path)
                already += 1

    # Pass 2: Expand up to ideal_quota per layer prioritizing Backend / AI-ML / API / Frontend / Tests.
    for layer, _, ideal_q in layer_targets:
        candidates = ranked_by_layer.get(layer, [])
        if not candidates:
            continue
        already = len(selected_by_layer.get(layer, []))
        for path in candidates:
            if already >= ideal_q or len(selected) >= max_total_files:
                break
            if path not in seen:
                add_path(layer, path)
                already += 1

    # Pass 3: Fill remaining budget round-robin across non-empty layers (including Other/Agent skills if needed).
    remaining_layers = [l for l in ranked_by_layer if ranked_by_layer[l]]
    idx_map = {l: 0 for l in remaining_layers}
    progressed = True
    while len(selected) < max_total_files and progressed:
        progressed = False
        for layer in remaining_layers:
            cands = ranked_by_layer[layer]
            while idx_map[layer] < len(cands) and cands[idx_map[layer]] in seen:
                idx_map[layer] += 1
            if idx_map[layer] < len(cands):
                add_path(layer, cands[idx_map[layer]])
                idx_map[layer] += 1
                progressed = True
                if len(selected) >= max_total_files:
                    break

    return {
        "selected_paths": selected,
        "selected_by_layer": selected_by_layer,
        "total_selected": len(selected),
    }


class MultiAgentRepositoryInspector:
    """Runs complete 9-stage, verification-tracked multi-agent repository inspection."""

    def __init__(self, explorer: Any, cache_scope: str | None = None) -> None:
        self.explorer = explorer
        self.cache_scope = cache_scope or getattr(explorer.service, "cache_scope", None) or "public"
        self.context_manager = get_repo_context_manager()

    @staticmethod
    def _emit(cb: ProgressCallback | None, stage: str, detail: str) -> None:
        if cb is not None:
            try:
                cb(stage, detail)
            except Exception as exc:
                logger.debug("Progress callback failed for %s: %s", stage, exc)

    def inspect_repository(
        self,
        owner: str,
        repo: str,
        *,
        ref: str | None = None,
        prompt: str = "",
        max_files: int = 36,
        progress_cb: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        repo_slug = f"{owner}/{repo}"
        self._emit(progress_cb, "connecting", f"Connecting to GitHub repository {repo_slug}...")
        logger.info("github_inspection_start repo=%s ref=%s", repo_slug, ref or "default")

        # Stage 1: Discovery (Tree + Metadata + Manifests + Layer Classification)
        self._emit(progress_cb, "exploring", f"Exploring repository structure and manifests for {repo_slug}...")
        self._emit(progress_cb, "discovering", f"Discovering full repository tree for {repo_slug}...")
        overview = self.explorer.explore_overview(owner, repo, ref=ref)
        branch = overview.get("branch") or ref or "main"
        commit_sha = overview.get("head_sha")
        tree_res = self.explorer.service.get_repository_tree(owner, repo, ref=branch, max_entries=5000)
        entries = tree_res.get("entries", [])
        discovery = summarize_repository_discovery(entries)

        ctx: RepositoryContext = self.context_manager.get_or_create(
            cache_scope=self.cache_scope,
            repository=overview.get("repository") or repo_slug,
            branch=branch,
            commit_sha=commit_sha,
        )
        ctx.overview = overview
        ctx.tree_entries = entries
        ctx.manifests.update(overview.get("manifests") or {})
        ctx.inspection_status = InspectionStatus.DISCOVERED

        tracker = ctx.ensure_tracker()
        tracker.record_discovered(entries)
        tracker.record_excluded(tree_res.get("excluded_paths"), tree_res.get("excluded_summary"))

        # Record manifests already retrieved during overview exploration.
        for m_path, m_content in (overview.get("manifests") or {}).items():
            ctx.store_retrieved_file(m_path, content=m_content)
            ctx.mark_inspected(m_path)

        # Stage 2: Layer Detection & Stratified Planning
        self._emit(
            progress_cb,
            "detecting_layers",
            f"Detected {discovery['total_blobs']} files across {', '.join(discovery['detected_layers']) or 'repository'}...",
        )
        plan = plan_stratified_inspection_files(
            discovery,
            prompt=prompt,
            max_total_files=max_files,
        )
        planned_paths: list[str] = plan["selected_paths"]

        # Stage 3: Batched Retrieval (only fetch what isn't already in commit-bound RepositoryContext)
        ctx.inspection_status = InspectionStatus.RETRIEVING
        to_fetch = [p for p in planned_paths if p not in ctx.files]
        batch_size = 15
        if to_fetch:
            for start in range(0, len(to_fetch), batch_size):
                batch = to_fetch[start : start + batch_size]
                self._emit(
                    progress_cb,
                    "retrieving",
                    f"Retrieving source files ({min(start + len(batch), len(to_fetch))}/{len(to_fetch)})...",
                )
                fetched = self.explorer.fetch_files_concurrently(
                    owner,
                    repo,
                    batch,
                    ref=branch,
                    max_files=len(batch),
                    max_bytes_per_file=80_000,
                )
                for p in batch:
                    info = fetched.get(p) or {}
                    if info.get("blocked"):
                        ctx.store_failed_file(p, str(info.get("reason") or "blocked"))
                    elif info.get("error"):
                        ctx.store_failed_file(p, str(info["error"]))
                    elif info.get("content"):
                        ctx.store_retrieved_file(
                            p,
                            content=info["content"],
                            blob_sha=str(info.get("sha") or ""),
                            size=int(info.get("size") or len(info["content"])),
                            truncated=bool(info.get("truncated", False)),
                        )
                    else:
                        ctx.store_failed_file(p, "empty_or_unreadable_file")

        # Stage 4: Build Shared Repository Context & Mark INSPECTED
        ctx.inspection_status = InspectionStatus.BUILDING_CONTEXT
        self._emit(
            progress_cb,
            "building_context",
            f"Building shared context across {len(ctx.files)} retrieved files...",
        )
        source_map: dict[str, str] = {}
        for path, file_obj in ctx.files.items():
            content = file_obj.get("content", "")
            if content:
                ctx.mark_inspected(path)
                source_map[path] = content

        # Stage 5: Specialist Multi-Agent Execution on Stratified Slices
        ctx.inspection_status = InspectionStatus.ANALYSING
        self._emit(progress_cb, "analyzing", f"Running specialized security, quality & performance agents across {len(source_map)} files...")
        analysis_targets = [p for p in planned_paths if p in source_map]
        # Analyze all selected files in bounded batches (no hard 12-file ceiling!).
        raw_findings: list[dict[str, Any]] = []
        agents_executed: list[str] = ["DiscoveryAgent", "ArchitectureAgent", "DocumentationAgent"]
        agent_errors: list[str] = []
        total_review_ms = 0.0

        # Execute specialist agents in batches of 15 using cached source_map (0 duplicate GitHub requests).
        scan_batch_size = 15
        for idx in range(0, len(analysis_targets), scan_batch_size):
            batch_paths = analysis_targets[idx : idx + scan_batch_size]
            self._emit(
                progress_cb,
                "running_agents",
                f"Running specialist security, quality & performance agents ({min(idx + len(batch_paths), len(analysis_targets))}/{len(analysis_targets)} files)...",
            )
            try:
                batch_res = self.explorer.run_agents_on_files(
                    owner,
                    repo,
                    batch_paths,
                    ref=branch,
                    agent_ids=["security", "quality", "performance", "semantic"],
                    max_files=len(batch_paths),
                    prefetched_sources=source_map,
                )
                total_review_ms += float(batch_res.get("review_time_ms") or 0.0)
                for ag in batch_res.get("agents_executed") or []:
                    if ag not in agents_executed:
                        agents_executed.append(ag)
                for analyzed_path in batch_res.get("files_analyzed") or []:
                    for ag_label in batch_res.get("agents_executed") or ["StaticAnalysis"]:
                        ctx.mark_analysed(analyzed_path, ag_label)
                raw_findings.extend(batch_res.get("findings") or [])
            except Exception as exc:
                logger.warning("Agent batch error for %s: %s", repo_slug, exc)
                agent_errors.append(f"Agent batch error: {exc}")

        # Mark documentation & non-code manifests inspected (and documentation agent reviewed) explicitly
        for path in source_map:
            layer = classify_file_layer(path)
            if layer == "Documentation":
                ctx.mark_inspected(path)
                ctx.mark_analysed(path, "DocumentationAgent")

        # Stage 6: Evidence Validation Agent
        self._emit(progress_cb, "validating_findings", "Validating finding evidence against retrieved source files...")
        verified_findings, rejected_findings = validate_findings_evidence(raw_findings, source_map)
        agents_executed.append("EvidenceValidationAgent")
        ctx.validated_findings = verified_findings

        # Stage 7: Mandatory Coverage Validation Gate
        ctx.inspection_status = InspectionStatus.VALIDATING_COVERAGE
        self._emit(progress_cb, "validating_coverage", "Validating layer-by-layer inspection coverage...")
        readme_paths = [
            p for p in discovery.get("root_files", []) if p.lower().startswith("readme")
        ]
        coverage = CoverageValidationGate.validate(
            tracker,
            tree_truncated=bool(tree_res.get("truncated", False)),
            fallback_used=bool(tree_res.get("fallback_used", False)),
            readme_paths=readme_paths,
            agent_errors=agent_errors,
        )
        ctx.coverage_validation = coverage
        ctx.inspection_status = InspectionStatus(coverage["inspection_status"])

        # Specialist Architecture & Documentation structured summaries
        architecture_summary = self._build_architecture_summary(overview, discovery, source_map)
        documentation_summary = self._build_documentation_summary(overview, source_map)
        ctx.agent_reports = {
            "discovery": {
                "total_discovered": coverage["metrics"]["total_discovered"],
                "top_directories": overview.get("top_directory_counts", {}),
                "root_files": overview.get("root_files", []),
                "detected_layers": discovery.get("detected_layers", []),
                "application_roots": discovery.get("application_roots", []),
                "manifests": discovery.get("manifest_paths", [])[:30],
            },
            "architecture": architecture_summary,
            "documentation": documentation_summary,
            "evidence_validation": {
                "verified_count": len(verified_findings),
                "rejected_count": len(rejected_findings),
            },
        }

        self._emit(
            progress_cb,
            "finalizing",
            f"Finalizing verified repository report ({coverage['status']})...",
        )
        logger.info(
            "github_inspection_complete repo=%s status=%s discovered=%d retrieved=%d inspected=%d analysed=%d findings=%d",
            repo_slug,
            coverage["status"],
            coverage["metrics"]["total_discovered"],
            coverage["metrics"]["total_retrieved"],
            coverage["metrics"]["total_inspected"],
            coverage["metrics"]["total_analysed"],
            len(verified_findings),
        )

        return {
            "repository": overview.get("repository") or repo_slug,
            "html_url": overview.get("html_url"),
            "branch": branch,
            "head_sha": commit_sha,
            "overview": overview,
            "discovery": discovery,
            "plan": plan,
            "context": ctx,
            "retrieved_sources": {k: v[:6000] for k, v in source_map.items()},
            "agents_executed": agents_executed,
            "review_time_ms": round(total_review_ms, 2),
            "findings": verified_findings,
            "rejected_findings": rejected_findings,
            "coverage": coverage,
            "coverage_markdown": CoverageValidationGate.format_coverage_markdown(coverage),
            "agent_reports": ctx.agent_reports,
        }

    @staticmethod
    def _build_architecture_summary(
        overview: dict[str, Any],
        discovery: dict[str, Any],
        source_map: dict[str, str],
    ) -> dict[str, Any]:
        layers = discovery.get("files_by_layer", {})
        return {
            "detected_layers": discovery.get("detected_layers", []),
            "layer_counts": discovery.get("layer_counts", {}),
            "application_roots": [
                {
                    "root": r["root"],
                    "file_count": r["file_count"],
                    "primary_layer": r.get("primary_layer"),
                    "languages": r.get("languages", {}),
                    "manifests": r.get("manifests", [])[:6],
                }
                for r in (discovery.get("application_roots") or [])[:15]
            ],
            "backend_modules": sorted(layers.get("Backend", []))[:25],
            "ai_ml_modules": sorted(layers.get("AI/ML", []))[:25],
            "api_modules": sorted(layers.get("API", []))[:25],
            "database_modules": sorted(layers.get("Database", []))[:25],
            "frontend_modules": sorted(layers.get("Frontend", []))[:25],
            "infra_files": sorted(layers.get("Infrastructure", []))[:20],
            "test_files": sorted(layers.get("Tests", []))[:20],
            "tech_stack_detailed": overview.get("tech_stack_detailed", {}),
            "retrieved_count": len(source_map),
        }

    @staticmethod
    def _build_documentation_summary(
        overview: dict[str, Any],
        source_map: dict[str, str],
    ) -> dict[str, Any]:
        docs: dict[str, str] = {}
        for path, content in source_map.items():
            lower = path.lower()
            if lower.startswith((".agents/", ".agent/")):
                continue
            if PurePosixPath(lower).name.startswith("readme") or lower.startswith("docs/"):
                docs[path] = content[:4000]
        return {
            "docs_retrieved": sorted(docs.keys()),
            "readme_excerpt": next(
                (v for k, v in docs.items() if PurePosixPath(k.lower()).name.startswith("readme") and "/" not in k),
                "",
            ),
            "infra_configs_retrieved": sorted(
                p
                for p in source_map
                if any(tok in p.lower() for tok in ("dockerfile", "docker-compose", "compose.", "caddyfile", "nginx", ".github/workflows"))
            ),
            "manifests_retrieved": sorted((overview.get("manifests") or {}).keys()),
        }
