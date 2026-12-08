"""JavaScript, Vite, Next.js, and Webpack bundle footprint & risk analyzer."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal

from code_review.audit.models import (
    BundleAnalysisReport,
    BundleChunkStat,
    BundleRiskFinding,
    ProjectIntelligenceReport,
    RepositoryBuildSummary,
    TargetBuildResult,
)

OVERSIZED_JS_RAW_BYTES = 250_000
OVERSIZED_JS_GZIP_BYTES = 90_000
OVERSIZED_CSS_RAW_BYTES = 120_000

_DYNAMIC_IMPORT_RE = re.compile(
    r"(?:React\.lazy\s*\(|next/dynamic|\bimport\s*\(['\"`][^'\"`]+['\"`]\)|manualChunks\b)"
)
_WILDCARD_HEAVY_IMPORT_RE = re.compile(
    r"^\s*import\s+(?:\*\s+as\s+\w+\s+from\s+['\"](lodash|moment|rxjs)['\"]|"
    r"\w+\s+from\s+['\"](moment|lodash)['\"])",
    re.MULTILINE,
)

_HEAVY_NPM_LIBRARIES: dict[str, tuple[str, str]] = {
    "moment": (
        "Legacy date library (~290 KB minified with locales) resists tree-shaking.",
        "Replace 'moment' with tree-shakable 'date-fns', lightweight 'dayjs', or native Intl APIs.",
    ),
    "lodash": (
        "CommonJS 'lodash' resists ES module tree-shaking unless cherry-picked.",
        "Migrate to 'lodash-es', specific subpath imports, or native ES Array/Object helpers.",
    ),
    "@babel/polyfill": (
        "Deprecated global polyfill adds significant bundle overhead.",
        "Use targeted browserlist polyfills via core-js v3 / @vitejs/plugin-legacy.",
    ),
    "antd": (
        "Large UI suite requires careful component-level tree-shaking/code splitting.",
        "Ensure ES imports without global CSS/locale bloat and lazy-load heavy admin views.",
    ),
    "@fortawesome/fontawesome-free": (
        "Bundling full FontAwesome CSS/webfonts inflates initial asset delivery.",
        "Import only required icons as tree-shaken SVGs or lightweight icon components.",
    ),
    "chart.js": (
        "Charting libraries increase vendor bundle size when loaded eagerly.",
        "Register only used Chart.js controllers/elements and lazy-load chart routes.",
    ),
    "three": (
        "Large WebGL runtime (~600 KB minified) severely slows initial parse if eagerly bundled.",
        "Load Three.js scenes dynamically via React.lazy() / dynamic import().",
    ),
}

_EQUIVALENT_GROUPS: list[tuple[str, tuple[str, ...], str]] = [
    ("date formatting", ("moment", "dayjs", "date-fns", "luxon"), "Standardize on a single lightweight date library."),
    ("HTTP clients", ("axios", "ky", "got", "superagent"), "Consolidate duplicate HTTP client dependencies (or use native fetch)."),
    ("state management", ("redux", "@reduxjs/toolkit", "zustand", "mobx", "recoil", "jotai"), "Avoid shipping overlapping client state libraries."),
]


def _classify_chunk_kind(path: str, asset_type: str) -> Literal["entry_or_app", "vendor", "lazy_async", "css", "other"]:
    lower = path.lower()
    if asset_type == "css":
        return "css"
    if "vendor" in lower or "framework" in lower or "commons" in lower:
        return "vendor"
    if "chunk" in lower or "lazy" in lower or "async" in lower or re.search(r"-[a-z0-9]{6,}\.(?:m?js)$", lower):
        if "index-" in lower or "main-" in lower or "app-" in lower:
            return "entry_or_app"
        return "lazy_async"
    if asset_type == "js":
        return "entry_or_app"
    return "other"


def _scan_source_bundle_signals(
    source_files: dict[str, str] | None = None,
    workspace_target_dir: Path | None = None,
) -> tuple[int, list[BundleRiskFinding]]:
    """Scan JS/TS source & bundler configs for dynamic imports and un-treeshaken imports."""
    dynamic_count = 0
    findings: list[BundleRiskFinding] = []
    seen_wildcard_files: set[str] = set()

    pairs: list[tuple[str, str]] = []
    if source_files:
        for p, text in source_files.items():
            if p.lower().endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")):
                pairs.append((p, text))
    elif workspace_target_dir and workspace_target_dir.is_dir():
        for ext in ("*.js", "*.jsx", "*.ts", "*.tsx", "*.mjs"):
            for fp in workspace_target_dir.rglob(ext):
                rel = fp.relative_to(workspace_target_dir).as_posix()
                if any(seg in rel.split("/") for seg in ("node_modules", "dist", "build", ".next", "coverage")):
                    continue
                try:
                    pairs.append((rel, fp.read_text(encoding="utf-8", errors="replace")[:80_000]))
                except OSError:
                    continue
                if len(pairs) >= 250:
                    break

    for rel_path, content in pairs:
        if not content:
            continue
        dynamic_count += len(_DYNAMIC_IMPORT_RE.findall(content))
        match = _WILDCARD_HEAVY_IMPORT_RE.search(content)
        if match and rel_path not in seen_wildcard_files:
            seen_wildcard_files.add(rel_path)
            lib_name = match.group(1) or match.group(2) or "heavy-module"
            findings.append(
                BundleRiskFinding(
                    rule_id="BND-TREE001",
                    severity="medium",
                    title=f"Non-tree-shakable import of `{lib_name}`",
                    detail=f"`{rel_path}` imports `{lib_name}` in a pattern that can pull the full package into the bundle.",
                    file_path=rel_path,
                    recommendation="Use targeted ES subpath imports (`lodash-es/...`) or tree-shakable alternatives.",
                )
            )

    return dynamic_count, findings


def analyze_bundle_for_target(
    *,
    target_root: str = ".",
    bundler: str | None = None,
    build_result: TargetBuildResult | None = None,
    package_json_text: str | None = None,
    source_files: dict[str, str] | None = None,
    workspace_target_dir: Path | None = None,
) -> BundleAnalysisReport:
    """Analyze real built chunks plus manifest/source patterns for one frontend target."""
    findings: list[BundleRiskFinding] = []
    notes: list[str] = []
    heavy_deps: list[dict[str, str]] = []

    if package_json_text is None and workspace_target_dir is not None:
        pkg_file = workspace_target_dir / "package.json"
        if pkg_file.is_file():
            try:
                package_json_text = pkg_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                package_json_text = None

    pkg_deps: dict[str, str] = {}
    if package_json_text:
        try:
            parsed = json.loads(package_json_text)
            if isinstance(parsed, dict):
                deps = parsed.get("dependencies") if isinstance(parsed.get("dependencies"), dict) else {}
                dev_deps = parsed.get("devDependencies") if isinstance(parsed.get("devDependencies"), dict) else {}
                pkg_deps = {**deps}
                # Only analyze runtime dependencies for bundle bloat, not devDependencies
                for dep_name, version in sorted(pkg_deps.items()):
                    if dep_name in _HEAVY_NPM_LIBRARIES:
                        detail, rec = _HEAVY_NPM_LIBRARIES[dep_name]
                        heavy_deps.append(
                            {"package": dep_name, "version": str(version), "reason": detail}
                        )
                        findings.append(
                            BundleRiskFinding(
                                rule_id="BND-HEAVY001",
                                severity="high" if dep_name in {"moment", "three", "@babel/polyfill"} else "medium",
                                title=f"Heavy bundle dependency `{dep_name}` ({version})",
                                detail=detail,
                                file_path=f"{target_root}/package.json" if target_root != "." else "package.json",
                                recommendation=rec,
                            )
                        )
                # Detect overlapping libraries within same functional group
                for group_label, candidates, rec in _EQUIVALENT_GROUPS:
                    present = [c for c in candidates if c in pkg_deps]
                    if len(present) >= 2:
                        findings.append(
                            BundleRiskFinding(
                                rule_id="BND-DUP001",
                                severity="medium",
                                title=f"Overlapping {group_label} dependencies: {', '.join(present)}",
                                detail=f"Multiple {group_label} packages are declared in dependencies ({', '.join(present)}), increasing bundle duplication risk.",
                                file_path=f"{target_root}/package.json" if target_root != "." else "package.json",
                                recommendation=rec,
                            )
                        )
                # Include build config checks from devDependencies if bundler was omitted
                if not bundler:
                    if "vite" in dev_deps or "vite" in pkg_deps:
                        bundler = "vite"
                    elif "next" in pkg_deps:
                        bundler = "next"
                    elif "webpack" in dev_deps or "webpack" in pkg_deps:
                        bundler = "webpack"
        except Exception:
            notes.append("Failed parsing package.json for dependency footprint inspection.")

    dynamic_count, source_findings = _scan_source_bundle_signals(
        source_files=source_files,
        workspace_target_dir=workspace_target_dir,
    )
    findings.extend(source_findings)

    top_chunks: list[BundleChunkStat] = []
    total_js_bytes = 0
    total_js_gzip = 0
    total_css_bytes = 0
    total_css_gzip = 0
    sourcemap_count = 0
    oversized_count = 0
    code_splitting = dynamic_count > 0

    if build_result and build_result.status == "SUCCESS" and build_result.artifacts:
        measurement_mode: Literal["measured_build_artifacts", "static_manifest_only", "none"] = "measured_build_artifacts"
        js_chunk_count = 0

        for art in build_result.artifacts:
            if art.asset_type == "sourcemap":
                sourcemap_count += 1
                continue
            if art.asset_type not in {"js", "css", "wasm"}:
                continue

            is_oversized = False
            if art.asset_type == "js":
                js_chunk_count += 1
                total_js_bytes += art.size_bytes
                total_js_gzip += art.gzip_size_bytes
                if art.size_bytes > OVERSIZED_JS_RAW_BYTES or art.gzip_size_bytes > OVERSIZED_JS_GZIP_BYTES:
                    is_oversized = True
            elif art.asset_type == "css":
                total_css_bytes += art.size_bytes
                total_css_gzip += art.gzip_size_bytes
                if art.size_bytes > OVERSIZED_CSS_RAW_BYTES:
                    is_oversized = True

            if is_oversized:
                oversized_count += 1

            top_chunks.append(
                BundleChunkStat(
                    path=art.relative_path,
                    asset_type=art.asset_type,  # type: ignore[arg-type]
                    raw_bytes=art.size_bytes,
                    gzip_bytes=art.gzip_size_bytes,
                    is_oversized=is_oversized,
                    chunk_kind=_classify_chunk_kind(art.relative_path, art.asset_type),
                )
            )

        top_chunks.sort(key=lambda c: (-c.raw_bytes, c.path))
        if js_chunk_count > 1:
            code_splitting = True

        for chunk in top_chunks:
            if chunk.is_oversized:
                findings.append(
                    BundleRiskFinding(
                        rule_id="BND-SIZE001",
                        severity="high" if chunk.raw_bytes > 500_000 else "medium",
                        title=f"Oversized bundle asset `{chunk.path}` ({chunk.raw_bytes // 1024} KB raw / {chunk.gzip_bytes // 1024} KB gzip)",
                        detail=(
                            f"`{chunk.path}` exceeds recommended client chunk thresholds "
                            f"({OVERSIZED_JS_RAW_BYTES // 1024} KB raw / {OVERSIZED_JS_GZIP_BYTES // 1024} KB gzip)."
                        ),
                        file_path=chunk.path,
                        recommendation="Split route/vendor modules with dynamic `import()` and bundler `manualChunks`.",
                    )
                )

        if sourcemap_count > 0:
            findings.append(
                BundleRiskFinding(
                    rule_id="BND-MAP001",
                    severity="medium",
                    title=f"{sourcemap_count} production sourcemap file(s) emitted in build output",
                    detail="Shipping public `.map` files increases artifact size and exposes unminified source code in production.",
                    file_path=build_result.output_dir or "dist",
                    recommendation="Configure `sourcemap: 'hidden'` (Vite) or upload sourcemaps only to error-tracking services.",
                )
            )

        if total_js_bytes > 300_000 and not code_splitting:
            findings.append(
                BundleRiskFinding(
                    rule_id="BND-SPLIT001",
                    severity="high",
                    title="Large single-bundle JS payload without route/code splitting",
                    detail=f"Total JS payload is {total_js_bytes // 1024} KB across a single JS chunk with no dynamic imports detected.",
                    file_path=target_root,
                    recommendation="Introduce route-level `React.lazy()` / `next/dynamic` boundaries and vendor chunk splitting.",
                )
            )

        status: Literal["COMPLETED", "PARTIAL", "SKIPPED"] = "COMPLETED"
    elif package_json_text or source_files:
        measurement_mode = "static_manifest_only"
        status = "PARTIAL"
        notes.append(
            "Production build artifacts were unavailable; bundle metrics reflect static manifest & source inspection only."
        )
    else:
        return BundleAnalysisReport(
            status="SKIPPED",
            measurement_mode="none",
            target_root=target_root,
            bundler=bundler,
            notes=["No frontend manifest or build artifacts found to analyze."],
        )

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 3), f.rule_id, f.file_path or ""))

    return BundleAnalysisReport(
        status=status,
        measurement_mode=measurement_mode,
        target_root=target_root,
        bundler=bundler,
        total_js_bytes=total_js_bytes,
        total_js_gzip_bytes=total_js_gzip,
        total_css_bytes=total_css_bytes,
        total_css_gzip_bytes=total_css_gzip,
        sourcemap_count=sourcemap_count,
        oversized_chunk_count=oversized_count,
        code_splitting_detected=code_splitting,
        dynamic_import_count=dynamic_count,
        top_chunks=top_chunks[:25],
        heavy_dependencies_detected=heavy_deps,
        findings=findings[:40],
        notes=notes,
    )


def analyze_repository_bundles(
    intelligence: ProjectIntelligenceReport,
    *,
    build_summary: RepositoryBuildSummary | None = None,
    manifest_contents: dict[str, str] | None = None,
    source_files: dict[str, str] | None = None,
    workspace_repo_dir: Path | None = None,
) -> BundleAnalysisReport:
    """Analyze the primary buildable frontend target across built artifacts and manifests."""
    node_targets = [
        t
        for t in intelligence.build_targets
        if t.ecosystem == "node" and (t.has_build_script or t.bundler is not None)
    ]
    if not node_targets:
        return BundleAnalysisReport(
            status="SKIPPED",
            measurement_mode="none",
            notes=["No JavaScript/TypeScript frontend bundle target detected in repository."],
        )

    # Prefer frontend/buildable target first
    primary = next(
        (t for t in node_targets if t.bundler in {"vite", "next", "webpack", "rollup", "parcel"}),
        node_targets[0],
    )
    build_map: dict[str, TargetBuildResult] = {
        r.root_path: r for r in (build_summary.targets if build_summary else [])
    }
    build_res = build_map.get(primary.root_path)
    pkg_text = (manifest_contents or {}).get(primary.manifest_path)
    ws_dir = (workspace_repo_dir / primary.root_path) if (workspace_repo_dir and primary.root_path != ".") else workspace_repo_dir

    return analyze_bundle_for_target(
        target_root=primary.root_path,
        bundler=primary.bundler,
        build_result=build_res,
        package_json_text=pkg_text,
        source_files=source_files,
        workspace_target_dir=ws_dir,
    )
