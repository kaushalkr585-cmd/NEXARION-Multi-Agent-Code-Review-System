from __future__ import annotations

import concurrent.futures
import contextvars
import logging
import re
import tempfile
from pathlib import Path
from typing import Any

from code_review.agents.ast_agent import ASTAgent
from code_review.agents.bandit_agent import BanditAgent
from code_review.agents.base import BaseAgent
from code_review.agents.ruff_agent import RuffAgent
from code_review.agents.semantic_agent import SemanticAgent
from code_review.github.service import GitHubApiError, GitHubService, is_sensitive_repo_path
from code_review.models.enums import AgentType, Category, Severity
from code_review.models.finding import Finding
from code_review.orchestrator import ReviewOrchestrator
from code_review.parsers.diff_parser import DiffFile, DiffHunk, DiffLine, LineType

logger = logging.getLogger(__name__)

MANIFEST_FILENAMES = (
    "README.md",
    "readme.md",
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "frontend/package.json",
    "Dockerfile",
    "docker-compose.yml",
    "compose.yaml",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "build.gradle",
)

TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "auth": (
        "auth",
        "jwt",
        "token",
        "login",
        "session",
        "oauth",
        "security",
        "crypto",
        "password",
    ),
    "database": (
        "db",
        "database",
        "model",
        "schema",
        "migration",
        "alembic",
        "sql",
        "postgres",
        "mongo",
    ),
    "frontend": ("App.tsx", "Sidebar", "Workspace", "components/", "pages/", "api.ts", "routes"),
    "backend": ("app.py", "main.py", "server", "routes/", "router", "controller", "api/"),
    "security": ("auth", "crypto", "github", "webhook", "security", "sanitize", "config"),
    "ci": (".github/workflows", "Dockerfile", "docker-compose", "render.yaml", "Makefile"),
}


def detect_tech_stack(
    tree_entries: list[dict[str, Any]],
    manifests: dict[str, str],
) -> list[str]:
    """Detect real repository stack strictly from tree extensions and nested/root manifests."""
    from code_review.github.discovery import detect_technologies

    paths = [e.get("path", "") for e in tree_entries if e.get("type", "blob") == "blob" and e.get("path")]
    result = detect_technologies(paths, manifests)
    flat = list(result.get("flat", []))
    if any(p.lower().endswith("package.json") and not p.lower().startswith((".agents/", ".agent/")) for p in manifests):
        if "Node.js" not in flat:
            flat.append("Node.js")
    return flat


_WEB_SECURITY_RULES: list[tuple[str, Severity, re.Pattern[str], str, str]] = [
    (
        "SEC-JS001",
        Severity.ERROR,
        re.compile(r"dangerouslySetInnerHTML"),
        "Use of React 'dangerouslySetInnerHTML' can lead to Cross-Site Scripting (XSS).",
        "Sanitize HTML with DOMPurify before rendering or render structured JSX elements instead.",
    ),
    (
        "SEC-JS002",
        Severity.ERROR,
        re.compile(r"\.(?:innerHTML|outerHTML)\s*=|document\.write\s*\("),
        "Direct DOM HTML injection sink detected (innerHTML/outerHTML/document.write).",
        "Use textContent/innerText or a safe sanitizer such as DOMPurify.",
    ),
    (
        "SEC-JS003",
        Severity.CRITICAL,
        re.compile(r"\b(?:eval|new\s+Function)\s*\("),
        "Dynamic code execution via eval() or new Function() creates severe code injection risk.",
        "Remove eval()/new Function() and use safe JSON parsing or explicit dispatch logic.",
    ),
    (
        "SEC-JS004",
        Severity.ERROR,
        re.compile(r"(?:child_process|execSync?\s*\(|shell\s*:\s*true)"),
        "Shell/command execution primitive detected; unvalidated inputs can enable command injection.",
        "Avoid shell execution or validate arguments strictly using execFile/spawn without shell=true.",
    ),
    (
        "SEC-JS005",
        Severity.CRITICAL,
        re.compile(
            r"(?:jwt\.sign\([^,]+,\s*['\"][^'\"]{4,}['\"]"
            r"|process\.env\.[A-Z0-9_]+(?:SECRET|KEY|PASSWORD|TOKEN)[A-Z0-9_]*\s*\|\|\s*['\"][^'\"]{3,}['\"]"
            r"|(?:JWT_SECRET|API_KEY|SECRET_KEY|DB_PASSWORD)\s*[:=]\s*['\"][^'\"]{6,}['\"])",
            re.IGNORECASE,
        ),
        "Hardcoded secret, credential, or hardcoded fallback secret detected in source code.",
        "Require secrets exclusively from environment variables/secret manager and fail fast if unset.",
    ),
    (
        "SEC-JS006",
        Severity.WARNING,
        re.compile(
            r"origin\s*:\s*(?:['\"]\*['\"]|true)|Access-Control-Allow-Origin['\"]?\s*[:=,]\s*['\"]\*['\"]"
        ),
        "Overly permissive CORS origin configuration detected ('*' or origin: true).",
        "Restrict CORS allowed origins to an explicit allowlist of trusted frontend domains.",
    ),
    (
        "SEC-JS007",
        Severity.WARNING,
        re.compile(r"(?:httpOnly\s*:\s*false|secure\s*:\s*false)"),
        "Session/auth cookie security flag explicitly disabled (httpOnly: false or secure: false).",
        "Set httpOnly: true, sameSite: 'lax'/'strict', and secure: true in production.",
    ),
    (
        "SEC-JS008",
        Severity.ERROR,
        re.compile(
            r"\.(?:find|findOne|findOneAndUpdate|findOneAndDelete|updateOne|deleteOne)\(\s*req\.(?:body|query|params)\b"
        ),
        "Unvalidated Express request object passed directly into database query (NoSQL injection risk).",
        "Whitelist and validate query fields explicitly (e.g. Zod/Joi) before passing to Mongoose/MongoDB.",
    ),
    (
        "SEC-JS009",
        Severity.ERROR,
        re.compile(r"res\.redirect\(\s*req\.(?:query|body|params)\b"),
        "Unvalidated user-controlled input passed to res.redirect() (Open Redirect risk).",
        "Validate redirect targets against an allowlist of safe relative paths or trusted hosts.",
    ),
    (
        "SEC-JS010",
        Severity.INFO,
        re.compile(r"target\s*=\s*['\"]_blank['\"](?![^\n>]*noopener)"),
        "External link uses target='_blank' without rel='noopener noreferrer'.",
        "Add rel='noopener noreferrer' alongside target='_blank' to mitigate reverse tabnabbing.",
    ),
    (
        "SEC-JS011",
        Severity.WARNING,
        re.compile(
            r"['\"]http://(?!(?:localhost|127\.0\.0\.1|0\.0\.0\.0|www\.w3\.org|schemas\.))[^'\"\s]+['\"]"
        ),
        "Cleartext http:// URL detected in source code.",
        "Use HTTPS endpoints to prevent man-in-the-middle interception.",
    ),
]


def scan_web_and_node_security(files_map: dict[str, str]) -> list[Finding]:
    """Deterministic multi-language static security scan for JS/TS/React/Node/HTML/manifests."""
    findings: list[Finding] = []
    web_exts = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".html"}

    for rel_path, content in files_map.items():
        if not content:
            continue
        suffix = Path(rel_path).suffix.lower()
        basename = Path(rel_path).name.lower()
        lines = content.splitlines()

        if suffix in web_exts:
            from code_review.github.security_analyzer import classify_dom_sink_usage

            for line_no, line in enumerate(lines, start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith(("//", "/*", "*")):
                    continue
                for rule_id, severity, pattern, message, suggestion in _WEB_SECURITY_RULES:
                    if pattern.search(line):
                        adj_severity = severity
                        adj_message = message
                        adj_suggestion = suggestion
                        if rule_id in {"SEC-JS001", "SEC-JS002"}:
                            win_start = max(0, line_no - 4)
                            win_end = min(len(lines), line_no + 3)
                            context_window = "\n".join(lines[win_start:win_end])
                            dom_cls = classify_dom_sink_usage(line, context_window)
                            if dom_cls is None:
                                continue
                            adj_severity = dom_cls["severity"]
                            adj_message = f"[{dom_cls['classification']}] {dom_cls['message']}"
                            adj_suggestion = dom_cls["suggestion"]
                        findings.append(
                            Finding(
                                file=rel_path,
                                line=line_no,
                                severity=adj_severity,
                                category=Category.SECURITY,
                                agent=AgentType.BANDIT,
                                message=adj_message,
                                suggestion=adj_suggestion,
                                rule_id=rule_id,
                            )
                        )

            # Express entrypoints missing helmet security headers
            if "express()" in content and "helmet" not in content.lower():
                exp_line = next(
                    (idx for idx, ln in enumerate(lines, start=1) if "express()" in ln),
                    1,
                )
                findings.append(
                    Finding(
                        file=rel_path,
                        line=exp_line,
                        severity=Severity.WARNING,
                        category=Category.SECURITY,
                        agent=AgentType.BANDIT,
                        message="Express server initialized without 'helmet' security headers middleware.",
                        suggestion="Install and enable app.use(helmet()) to set CSP, HSTS, X-Frame-Options, and other security headers.",
                        rule_id="SEC-EXP001",
                    )
                )

            if (
                "express()" in content
                and "ratelimit" not in content.lower()
                and "rate-limit" not in content.lower()
            ):
                exp_line = next(
                    (idx for idx, ln in enumerate(lines, start=1) if "express()" in ln),
                    1,
                )
                findings.append(
                    Finding(
                        file=rel_path,
                        line=exp_line,
                        severity=Severity.WARNING,
                        category=Category.SECURITY,
                        agent=AgentType.BANDIT,
                        message="Express application lacks rate-limiting middleware (e.g. express-rate-limit) for brute-force/DoS protection.",
                        suggestion="Apply rate limiting (especially on /auth, /login, and mutation routes) with express-rate-limit.",
                        rule_id="SEC-EXP002",
                    )
                )

        if basename == "package.json":
            for line_no, line in enumerate(lines, start=1):
                if '"emailjs-com"' in line:
                    findings.append(
                        Finding(
                            file=rel_path,
                            line=line_no,
                            severity=Severity.WARNING,
                            category=Category.SECURITY,
                            agent=AgentType.BANDIT,
                            message="Deprecated package 'emailjs-com' listed in dependencies (superseded by '@emailjs/browser').",
                            suggestion="Remove 'emailjs-com' and use only maintained '@emailjs/browser'.",
                            rule_id="SEC-PKG001",
                        )
                    )

    return findings


def build_synthetic_diff_files(files_map: dict[str, str]) -> list[DiffFile]:
    """Convert raw fetched repository files into DiffFile models for existing agents."""
    diff_files: list[DiffFile] = []
    for rel_path, content in files_map.items():
        if not content or not content.strip():
            continue
        raw_lines = content.splitlines()
        diff_lines = tuple(
            DiffLine(
                line_type=LineType.ADDED,
                content=line,
                source_line=None,
                target_line=idx,
            )
            for idx, line in enumerate(raw_lines, start=1)
        )
        hunk = DiffHunk(
            source_start=0,
            source_length=0,
            target_start=1,
            target_length=len(diff_lines),
            lines=diff_lines,
        )
        diff_files.append(
            DiffFile(
                source_file="/dev/null",
                target_file=f"b/{rel_path.lstrip('/')}",
                hunks=(hunk,),
            )
        )
    return diff_files


class RepositoryExplorer:
    """Bounded, secure repository overview, tech-stack detection, and agent bridge."""

    def __init__(self, service: GitHubService) -> None:
        self.service = service

    def _check_guard(self, operation: str, owner: str, repo: str) -> None:
        from unittest.mock import Base as MockBase

        if isinstance(self.service, GitHubService) and not isinstance(self.service, MockBase):
            from code_review.github.access_guard import GitHubAccessGuard

            GitHubAccessGuard.enforce_service_call(
                self.service,
                operation,
                owner=owner,
                repo=repo,
                db=getattr(self.service, "_db", None),
            )

    def explore_overview(
        self,
        owner: str,
        repo: str,
        *,
        ref: str | None = None,
    ) -> dict[str, Any]:
        self._check_guard("get_repository_details", owner, repo)
        details = self.service.get_repository_details(owner, repo)
        branch = ref or details.get("default_branch") or "main"
        commits = []
        try:
            commits = self.service.get_commit_history(owner, repo, branch=branch, limit=5)
        except GitHubApiError:
            commits = []
        head_sha = commits[0]["sha"] if commits else None

        from code_review.github.discovery import detect_technologies, summarize_repository_discovery

        tree = self.service.get_repository_tree(owner, repo, ref=branch, max_entries=5000)
        entries = tree.get("entries", [])
        discovery = summarize_repository_discovery(entries)
        blob_paths = discovery["all_blob_paths"]
        target_manifests = discovery["manifest_paths"]

        # Retrieve up to 24 prioritized manifests (primary application layers before .agents/).
        manifests: dict[str, str] = {}
        fetch_targets = [
            p for p in target_manifests if not p.lower().startswith((".agents/", ".agent/", ".claude/", ".cursor/"))
        ][:24]
        if not fetch_targets:
            fetch_targets = target_manifests[:12]

        if fetch_targets:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                future_map = {
                    pool.submit(
                        contextvars.copy_context().run,
                        self.service.fetch_file,
                        owner,
                        repo,
                        path,
                        branch,
                        max_bytes=30_000,
                    ): path
                    for path in fetch_targets
                }
                for fut in concurrent.futures.as_completed(future_map):
                    path = future_map[fut]
                    try:
                        file_res = fut.result()
                        if not file_res.get("blocked") and file_res.get("content"):
                            manifests[path] = file_res["content"][:15_000]
                    except Exception as exc:
                        logger.debug("Skipping manifest %s: %s", path, exc)

        tech_info = detect_technologies(blob_paths, manifests)
        stack = list(tech_info.get("flat", []))
        if any(p.lower().endswith("package.json") and not p.lower().startswith((".agents/", ".agent/")) for p in manifests):
            if "Node.js" not in stack:
                stack.append("Node.js")

        # Top-level directories and entry-point candidates
        top_dirs = list(discovery["top_level_directories"].keys())
        root_files = discovery["root_files"]
        entry_candidates = [
            p
            for p in blob_paths
            if not p.lower().startswith((".agents/", ".agent/", ".claude/", ".cursor/"))
            and Path(p).name
            in (
                "app.py",
                "main.py",
                "server.py",
                "__init__.py",
                "wsgi.py",
                "asgi.py",
                "manage.py",
                "server.ts",
                "server.js",
                "app.ts",
                "app.js",
                "index.ts",
                "index.tsx",
                "App.tsx",
                "App.jsx",
                "main.tsx",
                "main.jsx",
                "main.go",
                "main.rs",
            )
        ][:25]

        return {
            "repository": details.get("full_name") or f"{owner}/{repo}",
            "html_url": details.get("html_url"),
            "visibility": details.get("visibility"),
            "description": details.get("description"),
            "branch": branch,
            "head_sha": head_sha,
            "empty": tree.get("empty", False),
            "tech_stack": stack,
            "tech_stack_detailed": tech_info.get("by_category", {}),
            "languages": discovery["languages"],
            "layer_counts": discovery["layer_counts"],
            "detected_layers": discovery["detected_layers"],
            "files_by_layer": discovery["files_by_layer"],
            "application_roots": discovery["application_roots"],
            "manifest_paths": target_manifests,
            "top_directories": top_dirs[:40],
            "top_directory_counts": discovery["top_level_directories"],
            "root_files": root_files[:60],
            "entry_points": entry_candidates,
            "total_indexed_files": len(blob_paths),
            "total_unfiltered": tree.get("total_unfiltered", len(blob_paths)),
            "tree_truncated": tree.get("truncated", False),
            "fallback_used": tree.get("fallback_used", False),
            "excluded_summary": tree.get("excluded_summary", {}),
            "recent_commits": commits[:5],
            "manifests": {k: v[:5000] for k, v in manifests.items()},
        }

    def fetch_files_concurrently(
        self,
        owner: str,
        repo: str,
        paths: list[str],
        *,
        ref: str | None = None,
        max_files: int = 30,
        max_bytes_per_file: int = 40_000,
    ) -> dict[str, dict[str, Any]]:
        self._check_guard("fetch_file", owner, repo)
        clean_paths = [
            p.replace("\\", "/").strip("/") for p in paths if p and not is_sensitive_repo_path(p)
        ][:max_files]

        results: dict[str, dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            future_map = {
                pool.submit(
                    contextvars.copy_context().run,
                    self.service.fetch_file,
                    owner,
                    repo,
                    p,
                    ref,
                    max_bytes=max_bytes_per_file,
                ): p
                for p in clean_paths
            }
            for fut in concurrent.futures.as_completed(future_map):
                p = future_map[fut]
                try:
                    results[p] = fut.result()
                except Exception as exc:
                    results[p] = {"path": p, "error": str(exc), "content": ""}
        return results

    def run_agents_on_files(
        self,
        owner: str,
        repo: str,
        paths: list[str],
        *,
        ref: str | None = None,
        agent_ids: list[str] | None = None,
        max_files: int = 40,
        prefetched_sources: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        Fetch target source files safely into an isolated temporary workspace and run
        existing ReviewOrchestrator static/semantic agents against them.
        """
        self._check_guard("fetch_file", owner, repo)
        source_map: dict[str, str] = {}
        missing_paths: list[str] = []
        if prefetched_sources:
            for p in paths:
                norm = p.replace("\\", "/").strip("/")
                if norm in prefetched_sources and prefetched_sources[norm]:
                    source_map[norm] = prefetched_sources[norm]
                else:
                    missing_paths.append(norm)
        else:
            missing_paths = list(paths)

        if missing_paths:
            fetched = self.fetch_files_concurrently(
                owner, repo, missing_paths, ref=ref, max_files=max_files, max_bytes_per_file=80_000
            )
            for p, info in fetched.items():
                if info.get("content") and not info.get("blocked"):
                    source_map[p] = info["content"]
        if not source_map:
            return {
                "repository": f"{owner}/{repo}",
                "ref": ref or "default",
                "files_analyzed": [],
                "total_findings": 0,
                "findings": [],
                "note": "No analyzable text files were retrieved from the requested paths.",
            }

        requested = {
            a.lower().strip()
            for a in (agent_ids or ["security", "quality", "performance", "semantic"])
        }

        with tempfile.TemporaryDirectory(prefix="nexarion_repo_scan_") as tmp_dir:
            root_path = Path(tmp_dir).resolve()
            safe_sources: dict[str, str] = {}
            for rel_path, content in source_map.items():
                dest = (root_path / rel_path).resolve()
                # Strict path traversal guard
                if root_path not in dest.parents and dest != root_path:
                    logger.warning("Skipping unsafe repo path outside workspace: %s", rel_path)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
                safe_sources[rel_path] = content

            agents: list[BaseAgent] = []
            if requested & {"security", "bandit"}:
                agents.append(BanditAgent(repo_root=root_path))
            if requested & {"quality", "ruff"}:
                agents.append(RuffAgent(repo_root=root_path))
            if requested & {"performance", "ast"}:
                agents.append(ASTAgent(repo_root=root_path))
            if requested & {"semantic", "cross_file"}:
                agents.append(SemanticAgent(repo_root=root_path))

            if not agents:
                agents = [
                    BanditAgent(repo_root=root_path),
                    RuffAgent(repo_root=root_path),
                    ASTAgent(repo_root=root_path),
                ]

            diff_files = build_synthetic_diff_files(safe_sources)
            orchestrator = ReviewOrchestrator(
                agents=agents,
                parallel=True,
                deduplicate=True,
                use_cache=False,
            )
            review_res = orchestrator.review_files(diff_files)

            from code_review.github.security_analyzer import scan_python_and_infra_security

            combined_findings = list(review_res.findings)
            classification_by_key: dict[tuple[str, int, str | None], str] = {}
            if requested & {"security", "bandit"}:
                combined_findings.extend(scan_web_and_node_security(safe_sources))
            for extra_f, extra_cls in scan_python_and_infra_security(safe_sources):
                combined_findings.append(extra_f)
                classification_by_key[(extra_f.file, extra_f.line, extra_f.rule_id or extra_f.message)] = extra_cls

            # Deduplicate combined findings by (file, line, rule_id)
            dedup_map: dict[tuple[str, int, str | None], Finding] = {}
            for f in combined_findings:
                key = (f.file, f.line, f.rule_id or f.message)
                if key not in dedup_map:
                    dedup_map[key] = f
            final_findings = list(dedup_map.values())

            file_lines_cache = {p: txt.splitlines() for p, txt in safe_sources.items()}
            target_ref = ref or "HEAD"
            findings_out: list[dict[str, Any]] = []
            for f in final_findings[:80]:
                src_lines = file_lines_cache.get(f.file, [])
                evidence = (
                    src_lines[f.line - 1].strip()[:240] if 1 <= f.line <= len(src_lines) else ""
                )
                key = (f.file, f.line, f.rule_id or f.message)
                findings_out.append(
                    {
                        "agent": f.agent.value,
                        "severity": f.severity.value.upper(),
                        "category": f.category.value.upper(),
                        "classification": classification_by_key.get(key, ""),
                        "file": f.file,
                        "line": f.line,
                        "rule_id": f.rule_id,
                        "message": f.message,
                        "evidence": evidence,
                        "suggestion": f.suggestion,
                        "github_url": f"https://github.com/{owner}/{repo}/blob/{target_ref}/{f.file}#L{f.line}",
                    }
                )
            has_crit = any(
                f.severity in (Severity.CRITICAL, Severity.ERROR) for f in final_findings
            )
            agents_ran = [a.name for a in agents]
            if requested & {"security", "bandit"} and any(
                Path(p).suffix.lower() in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".html"}
                or Path(p).name.lower() == "package.json"
                for p in safe_sources
            ):
                agents_ran.append("WebSecurityScanner")
            return {
                "repository": f"{owner}/{repo}",
                "ref": target_ref,
                "agents_executed": agents_ran,
                "files_analyzed": list(safe_sources.keys()),
                "total_findings": len(final_findings),
                "has_critical": has_crit,
                "review_time_ms": review_res.review_time_ms,
                "findings": findings_out,
                "truncated": len(final_findings) > 80,
            }
