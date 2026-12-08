"""Strict Pydantic v2 schemas for project intelligence and auditing."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ArchitectureStyle = Literal[
    "empty",
    "single_service",
    "fullstack_split",
    "monorepo",
    "frontend_spa",
    "backend_service",
    "library_or_cli",
    "unknown",
]


class WorkspaceBuildTarget(BaseModel):
    """Represents a buildable or analyzable application root within the repository."""

    root_path: str = Field(default=".")
    ecosystem: Literal["node", "python", "go", "rust", "unknown"] = "unknown"
    package_manager: str = "unknown"
    framework: str | None = None
    bundler: str | None = None
    manifest_path: str
    lockfile_path: str | None = None
    scripts: dict[str, str] = Field(default_factory=dict)
    has_build_script: bool = False
    has_typecheck_script: bool = False
    has_test_script: bool = False
    dependencies_count: int = 0
    dev_dependencies_count: int = 0


class RuntimeEnvironmentCapabilities(BaseModel):
    """Actual probed execution capabilities in the current runtime environment."""

    node_available: bool = False
    npm_available: bool = False
    pnpm_available: bool = False
    yarn_available: bool = False
    git_available: bool = False
    docker_available: bool = False
    chrome_available: bool = False
    lighthouse_available: bool = False
    chrome_path: str | None = None
    notes: list[str] = Field(default_factory=list)


class RepositoryCapabilityMatrix(BaseModel):
    """Explicit feature and runtime capability flags for repository auditing."""

    supports_production_build: bool = False
    can_execute_production_build_here: bool = False
    supports_bundle_analysis: bool = False
    supports_lighthouse: bool = False
    can_execute_lighthouse_here: bool = False
    supports_dependency_audit: bool = False
    supports_secret_scanning: bool = True
    supports_ast_architecture_analysis: bool = False
    supports_container_review: bool = False
    supports_ci_review: bool = False
    unavailable_reasons: dict[str, str] = Field(default_factory=dict)


class ProjectIntelligenceReport(BaseModel):
    """Deterministic project intelligence profile built from tree and manifest inspection."""

    repository: str
    branch: str = "main"
    head_sha: str | None = None
    architecture_style: ArchitectureStyle = "unknown"
    primary_languages: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    tech_stack_detailed: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    detected_layers: list[str] = Field(default_factory=list)
    layer_counts: dict[str, int] = Field(default_factory=dict)
    has_frontend: bool = False
    has_backend: bool = False
    has_tests: bool = False
    has_docker: bool = False
    has_ci: bool = False
    total_indexed_files: int = 0
    build_targets: list[WorkspaceBuildTarget] = Field(default_factory=list)
    runtime: RuntimeEnvironmentCapabilities = Field(default_factory=RuntimeEnvironmentCapabilities)
    capabilities: RepositoryCapabilityMatrix = Field(default_factory=RepositoryCapabilityMatrix)
    manifest_paths: list[str] = Field(default_factory=list)
    entry_points: list[str] = Field(default_factory=list)


class BuildArtifactFile(BaseModel):
    """Measured output artifact produced by a repository build."""

    relative_path: str
    size_bytes: int = Field(ge=0)
    gzip_size_bytes: int = Field(ge=0)
    extension: str = ""
    asset_type: Literal["js", "css", "html", "wasm", "image", "font", "sourcemap", "other"] = "other"


class TargetBuildResult(BaseModel):
    """Execution outcome and artifact metrics for a single WorkspaceBuildTarget."""

    root_path: str = "."
    ecosystem: str = "node"
    package_manager: str = "npm"
    bundler: str | None = None
    status: Literal["SUCCESS", "FAILED", "SKIPPED", "TIMEOUT"] = "SKIPPED"
    skipped_reason: str | None = None
    install_command: str | None = None
    build_command: str | None = None
    typecheck_command: str | None = None
    install_duration_ms: int | None = None
    build_duration_ms: int | None = None
    output_dir: str | None = None
    total_artifacts: int = 0
    total_size_bytes: int = 0
    total_gzip_bytes: int = 0
    js_bytes: int = 0
    css_bytes: int = 0
    sourcemap_count: int = 0
    artifacts: list[BuildArtifactFile] = Field(default_factory=list)
    typecheck_passed: bool | None = None
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    logs_excerpt: str = ""


class RepositoryBuildSummary(BaseModel):
    """Aggregated isolated build execution summary across all repository targets."""

    repository: str
    branch: str = "main"
    head_sha: str | None = None
    overall_status: Literal["SUCCESS", "PARTIAL", "FAILED", "SKIPPED"] = "SKIPPED"
    sandbox_isolation: str = "ephemeral_sanitized_subprocess"
    targets: list[TargetBuildResult] = Field(default_factory=list)
    total_duration_ms: int = 0
    notes: list[str] = Field(default_factory=list)


class LighthouseScores(BaseModel):
    """Category scores (0-100) reported by real Lighthouse execution."""

    performance: float | None = Field(default=None, ge=0.0, le=100.0)
    accessibility: float | None = Field(default=None, ge=0.0, le=100.0)
    best_practices: float | None = Field(default=None, ge=0.0, le=100.0)
    seo: float | None = Field(default=None, ge=0.0, le=100.0)


class CoreWebVitals(BaseModel):
    """Runtime timing metrics extracted directly from Lighthouse LHR JSON."""

    first_contentful_paint_ms: float | None = None
    largest_contentful_paint_ms: float | None = None
    total_blocking_time_ms: float | None = None
    cumulative_layout_shift: float | None = None
    speed_index_ms: float | None = None
    interactive_ms: float | None = None
    interaction_to_next_paint_ms: float | None = None
    time_to_first_byte_ms: float | None = None


class LighthouseOpportunity(BaseModel):
    """Actionable runtime performance opportunity extracted from Lighthouse audits."""

    id: str
    title: str
    description: str = ""
    display_value: str | None = None
    score: float | None = None
    savings_ms: float | None = None
    savings_bytes: int | None = None
    severity: Literal["high", "medium", "low"] = "medium"


class LighthouseAuditResult(BaseModel):
    """Complete Lighthouse performance, accessibility, best-practices, and SEO outcome."""

    status: Literal["COMPLETED", "UNAVAILABLE", "FAILED", "SKIPPED", "TIMEOUT"] = "UNAVAILABLE"
    target_url: str | None = None
    source_mode: Literal["ephemeral_static_server", "external_url", "none"] = "none"
    form_factor: Literal["mobile", "desktop"] = "desktop"
    scores: LighthouseScores = Field(default_factory=LighthouseScores)
    metrics: CoreWebVitals = Field(default_factory=CoreWebVitals)
    opportunities: list[LighthouseOpportunity] = Field(default_factory=list)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)
    runtime_warnings: list[str] = Field(default_factory=list)
    reason: str | None = None
    duration_ms: int = 0


class BundleChunkStat(BaseModel):
    """Measured bundle chunk metrics from production build artifacts."""

    path: str
    asset_type: Literal["js", "css", "wasm", "sourcemap", "other"] = "js"
    raw_bytes: int = Field(ge=0)
    gzip_bytes: int = Field(ge=0)
    is_oversized: bool = False
    chunk_kind: Literal["entry_or_app", "vendor", "lazy_async", "css", "other"] = "other"


class BundleRiskFinding(BaseModel):
    """Actionable bundle optimization or footprint risk finding."""

    rule_id: str
    severity: Literal["high", "medium", "low"] = "medium"
    title: str
    detail: str
    file_path: str | None = None
    recommendation: str


class BundleAnalysisReport(BaseModel):
    """Bundle size, chunking, tree-shaking, and dependency bloat analysis."""

    status: Literal["COMPLETED", "PARTIAL", "SKIPPED"] = "SKIPPED"
    measurement_mode: Literal["measured_build_artifacts", "static_manifest_only", "none"] = "none"
    target_root: str = "."
    bundler: str | None = None
    total_js_bytes: int = 0
    total_js_gzip_bytes: int = 0
    total_css_bytes: int = 0
    total_css_gzip_bytes: int = 0
    sourcemap_count: int = 0
    oversized_chunk_count: int = 0
    code_splitting_detected: bool = False
    dynamic_import_count: int = 0
    top_chunks: list[BundleChunkStat] = Field(default_factory=list)
    heavy_dependencies_detected: list[dict[str, str]] = Field(default_factory=list)
    findings: list[BundleRiskFinding] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SecretScanFinding(BaseModel):
    """Exposed secret detection with strict credential redaction."""

    rule_id: str
    secret_type: str
    severity: Literal["critical", "high", "medium"] = "high"
    file_path: str
    line: int = Field(ge=1)
    redacted_preview: str
    recommendation: str


class DependencyVulnerabilityFinding(BaseModel):
    """Dependency CVE/GHSA vulnerability detected via OSV or npm audit."""

    package_name: str
    installed_version: str
    ecosystem: Literal["npm", "PyPI", "Go", "crates.io", "unknown"] = "unknown"
    advisory_id: str
    severity: Literal["critical", "high", "medium", "low"] = "high"
    summary: str
    fixed_version: str | None = None
    manifest_path: str | None = None
    source: Literal["osv_api", "npm_audit", "lockfile_static"] = "osv_api"


class SecurityPostureFinding(BaseModel):
    """Static security, CORS, TLS, container, or header misconfiguration finding."""

    rule_id: str
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    category: Literal["sast", "cors", "headers", "auth", "container", "exposure"] = "sast"
    file_path: str
    line: int = Field(default=1, ge=1)
    title: str
    detail: str
    recommendation: str


class SecurityAuditReport(BaseModel):
    """Consolidated security audit across secrets, dependencies, and static posture."""

    status: Literal["COMPLETED", "PARTIAL", "FAILED"] = "COMPLETED"
    files_scanned: int = 0
    dependencies_checked: int = 0
    dependency_audit_source: str = "none"
    secret_findings: list[SecretScanFinding] = Field(default_factory=list)
    vulnerability_findings: list[DependencyVulnerabilityFinding] = Field(default_factory=list)
    posture_findings: list[SecurityPostureFinding] = Field(default_factory=list)
    critical_count: int = 0
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    notes: list[str] = Field(default_factory=list)


class ArchitectureFinding(BaseModel):
    """AST, coupling, cycle, duplication, or code quality architectural finding."""

    rule_id: str
    severity: Literal["high", "medium", "low"] = "medium"
    category: Literal[
        "circular_dependency",
        "coupling",
        "complexity",
        "duplication",
        "error_handling",
        "dead_code",
        "quality",
    ] = "quality"
    file_path: str
    line: int = Field(default=1, ge=1)
    title: str
    detail: str
    recommendation: str


class ModuleCouplingMetric(BaseModel):
    """Measured internal fan-in, fan-out, and line count for a repository module."""

    file_path: str
    fan_out: int = Field(ge=0)
    fan_in: int = Field(ge=0)
    lines_of_code: int = Field(ge=0)


class ArchitectureAuditReport(BaseModel):
    """Static architecture, coupling, cycle, duplication, and code quality metrics."""

    status: Literal["COMPLETED", "PARTIAL", "SKIPPED"] = "COMPLETED"
    files_analyzed: int = 0
    total_lines_of_code: int = 0
    circular_dependencies_count: int = 0
    high_coupling_modules: list[ModuleCouplingMetric] = Field(default_factory=list)
    duplication_clusters: int = 0
    average_complexity: float | None = None
    findings: list[ArchitectureFinding] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


AuditErrorCategory = Literal[
    "MISSING_GITHUB_TOKEN",
    "GITHUB_AUTH_EXPIRED",
    "GITHUB_RATE_LIMIT",
    "REPO_NOT_FOUND",
    "BUILD_FAILED",
    "CHROME_OR_LIGHTHOUSE_UNAVAILABLE",
    "TOOL_TIMEOUT",
    "NETWORK_FAILURE",
    "INTERNAL_ERROR",
]


class AuditErrorRecord(BaseModel):
    """Structured error categorization for transparent Phase 15 failure reporting."""

    category: AuditErrorCategory
    stage: str
    message: str
    recoverable: bool = True
    action_hint: str = ""


class AuditFindingItem(BaseModel):
    """Normalized finding across Security, Performance, Bundle, and Architecture audits."""

    id: str
    domain: Literal["security", "performance", "bundle", "architecture"]
    severity: Literal["critical", "high", "medium", "low"]
    rule_id: str
    title: str
    detail: str
    file_path: str | None = None
    line: int | None = None
    recommendation: str


class CommitHistorySnapshot(BaseModel):
    """Summarized commit history snapshot embedded in an AuditReport."""

    total_returned: int = 0
    latest_sha: str | None = None
    date_range: dict[str, str | None] = Field(default_factory=dict)
    contributors: list[dict[str, Any]] = Field(default_factory=list)
    recent_commits: list[dict[str, Any]] = Field(default_factory=list)


class AuditReport(BaseModel):
    """Complete verified multi-agent repository audit report."""

    audit_id: str
    repository: str
    branch: str = "main"
    head_sha: str | None = None
    status: Literal["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"] = "COMPLETED"
    generated_at: str
    duration_ms: int = 0
    intelligence: ProjectIntelligenceReport
    commits: CommitHistorySnapshot = Field(default_factory=CommitHistorySnapshot)
    build: RepositoryBuildSummary | None = None
    lighthouse: LighthouseAuditResult | None = None
    bundle: BundleAnalysisReport | None = None
    security: SecurityAuditReport | None = None
    architecture: ArchitectureAuditReport | None = None
    unified_findings: list[AuditFindingItem] = Field(default_factory=list)
    executive_summary: str = ""
    recommendations: list[str] = Field(default_factory=list)
    errors: list[AuditErrorRecord] = Field(default_factory=list)
    stage_timings_ms: dict[str, int] = Field(default_factory=dict)
