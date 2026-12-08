"""Project intelligence & capability detection engine."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

from code_review.audit.models import (
    ArchitectureStyle,
    ProjectIntelligenceReport,
    RepositoryCapabilityMatrix,
    RuntimeEnvironmentCapabilities,
    WorkspaceBuildTarget,
)
from code_review.github.discovery import (
    SOURCE_EXTENSIONS,
    detect_technologies,
    summarize_repository_discovery,
)
from code_review.github.explorer import RepositoryExplorer
from code_review.github.service import GitHubService

_AGENT_SKILL_PREFIXES = (".agents/", ".agent/", ".claude/", ".cursor/")
_ENTRY_POINT_FILENAMES = frozenset(
    {
        "app.py",
        "main.py",
        "server.py",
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
    }
)


def _find_chrome_executable() -> str | None:
    for env_key in ("CHROME_PATH", "PUPPETEER_EXECUTABLE_PATH", "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"):
        raw = (os.environ.get(env_key) or "").strip()
        if raw and Path(raw).is_file():
            return raw
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def probe_runtime_capabilities() -> RuntimeEnvironmentCapabilities:
    """Inspect local/container runtime binaries without triggering installations or network calls."""
    node_path = shutil.which("node")
    npm_path = shutil.which("npm")
    pnpm_path = shutil.which("pnpm")
    yarn_path = shutil.which("yarn")
    git_path = shutil.which("git")
    docker_path = shutil.which("docker")
    chrome_path = _find_chrome_executable()
    lighthouse_bin = (os.environ.get("LIGHTHOUSE_BIN") or "").strip() or shutil.which("lighthouse")

    notes: list[str] = []
    if not node_path or not npm_path:
        notes.append("Node.js/npm runtime binaries are unavailable in this environment.")
    if not chrome_path:
        notes.append("Headless Chrome/Chromium binary is unavailable; live Lighthouse audits cannot run locally.")
    elif not lighthouse_bin:
        notes.append("Lighthouse CLI is not globally installed (`lighthouse` binary missing).")

    return RuntimeEnvironmentCapabilities(
        node_available=bool(node_path),
        npm_available=bool(npm_path),
        pnpm_available=bool(pnpm_path),
        yarn_available=bool(yarn_path),
        git_available=bool(git_path),
        docker_available=bool(docker_path),
        chrome_available=bool(chrome_path),
        lighthouse_available=bool(lighthouse_bin),
        chrome_path=chrome_path,
        notes=notes,
    )


def _parent_root(manifest_path: str) -> str:
    parent = PurePosixPath(manifest_path).parent.as_posix()
    return "." if not parent or parent == "." else parent


def _find_sibling_lockfile(root_path: str, blob_set: set[str], candidates: tuple[str, ...]) -> str | None:
    prefix = "" if root_path == "." else f"{root_path}/"
    for cand in candidates:
        full = f"{prefix}{cand}"
        if full in blob_set:
            return full
    return None


def _detect_node_target(
    manifest_path: str,
    raw_content: str,
    blob_set: set[str],
    blob_paths: list[str],
) -> WorkspaceBuildTarget:
    root_path = _parent_root(manifest_path)
    prefix = "" if root_path == "." else f"{root_path}/"

    pkg_data: dict[str, Any] = {}
    if raw_content.strip():
        try:
            parsed = json.loads(raw_content)
            if isinstance(parsed, dict):
                pkg_data = parsed
        except Exception:
            pkg_data = {}

    deps = pkg_data.get("dependencies") if isinstance(pkg_data.get("dependencies"), dict) else {}
    dev_deps = pkg_data.get("devDependencies") if isinstance(pkg_data.get("devDependencies"), dict) else {}
    peer_deps = pkg_data.get("peerDependencies") if isinstance(pkg_data.get("peerDependencies"), dict) else {}
    all_deps = {**deps, **dev_deps, **peer_deps}

    scripts_raw = pkg_data.get("scripts") if isinstance(pkg_data.get("scripts"), dict) else {}
    scripts = {
        str(k): str(v)[:200]
        for k, v in scripts_raw.items()
        if isinstance(k, str) and isinstance(v, str)
    }

    lockfile = _find_sibling_lockfile(
        root_path,
        blob_set,
        ("pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock", "package-lock.json"),
    )
    pkg_mgr = "npm"
    if lockfile:
        lname = PurePosixPath(lockfile).name.lower()
        if lname == "pnpm-lock.yaml":
            pkg_mgr = "pnpm"
        elif lname == "yarn.lock":
            pkg_mgr = "yarn"
        elif lname.startswith("bun.lock"):
            pkg_mgr = "bun"
        else:
            pkg_mgr = "npm"
    elif isinstance(pkg_data.get("packageManager"), str):
        pm_decl = pkg_data["packageManager"].split("@", 1)[0].strip().lower()
        if pm_decl in {"npm", "pnpm", "yarn", "bun"}:
            pkg_mgr = pm_decl

    framework: str | None = None
    for dep_key, label in (
        ("next", "Next.js"),
        ("@nestjs/core", "NestJS"),
        ("@angular/core", "Angular"),
        ("svelte", "Svelte"),
        ("vue", "Vue.js"),
        ("react", "React"),
        ("express", "Express"),
        ("fastify", "Fastify"),
    ):
        if dep_key in all_deps:
            framework = label
            break

    bundler: str | None = None
    sibling_files = [p[len(prefix) :].lower() for p in blob_paths if p.startswith(prefix)]
    build_cmd = scripts.get("build", "").lower()

    if "next" in all_deps or any(f.startswith("next.config.") for f in sibling_files) or "next build" in build_cmd:
        bundler = "next"
    elif "vite" in all_deps or any(f.startswith("vite.config.") for f in sibling_files) or "vite build" in build_cmd:
        bundler = "vite"
    elif "webpack" in all_deps or any(f.startswith("webpack.config.") for f in sibling_files) or "webpack" in build_cmd:
        bundler = "webpack"
    elif "rollup" in all_deps or any(f.startswith("rollup.config.") for f in sibling_files):
        bundler = "rollup"
    elif "parcel" in all_deps:
        bundler = "parcel"
    elif "esbuild" in all_deps or "esbuild" in build_cmd:
        bundler = "esbuild"
    elif "tsc" in build_cmd or "typescript" in all_deps:
        bundler = "tsc"

    has_build = "build" in scripts
    has_typecheck = any(k in scripts for k in ("typecheck", "type-check", "check")) or (
        "tsc" in build_cmd
    )
    has_test = "test" in scripts or any(k in scripts for k in ("test:unit", "test:e2e"))

    return WorkspaceBuildTarget(
        root_path=root_path,
        ecosystem="node",
        package_manager=pkg_mgr,
        framework=framework,
        bundler=bundler,
        manifest_path=manifest_path,
        lockfile_path=lockfile,
        scripts=scripts,
        has_build_script=has_build,
        has_typecheck_script=has_typecheck,
        has_test_script=has_test,
        dependencies_count=len(deps),
        dev_dependencies_count=len(dev_deps),
    )


def _detect_python_target(
    manifest_path: str,
    raw_content: str,
    blob_set: set[str],
) -> WorkspaceBuildTarget:
    root_path = _parent_root(manifest_path)
    lockfile = _find_sibling_lockfile(
        root_path,
        blob_set,
        ("uv.lock", "poetry.lock", "Pipfile.lock", "requirements.txt"),
    )
    pkg_mgr = "pip"
    if lockfile:
        lname = PurePosixPath(lockfile).name.lower()
        if lname == "uv.lock":
            pkg_mgr = "uv"
        elif lname == "poetry.lock":
            pkg_mgr = "poetry"
        elif lname == "pipfile.lock":
            pkg_mgr = "pipenv"

    lower_text = (raw_content or "").lower()
    framework: str | None = None
    for tok, label in (
        ("fastapi", "FastAPI"),
        ("django", "Django"),
        ("flask", "Flask"),
        ("starlette", "Starlette"),
    ):
        if re.search(rf"(?<![a-z0-9_]){tok}(?![a-z0-9_])", lower_text):
            framework = label
            break

    has_test = "pytest" in lower_text
    return WorkspaceBuildTarget(
        root_path=root_path,
        ecosystem="python",
        package_manager=pkg_mgr,
        framework=framework,
        bundler=None,
        manifest_path=manifest_path,
        lockfile_path=lockfile,
        scripts={},
        has_build_script=False,
        has_typecheck_script=("mypy" in lower_text or "pyright" in lower_text),
        has_test_script=has_test,
        dependencies_count=0,
        dev_dependencies_count=0,
    )


def _infer_architecture_style(
    *,
    total_files: int,
    has_frontend: bool,
    has_backend: bool,
    build_targets: list[WorkspaceBuildTarget],
    app_roots: list[dict[str, Any]],
) -> ArchitectureStyle:
    if total_files == 0:
        return "empty"
    node_build_targets = [t for t in build_targets if t.ecosystem == "node"]
    py_targets = [t for t in build_targets if t.ecosystem == "python"]

    non_root_services = [
        r
        for r in app_roots
        if r.get("root") != "."
        and r.get("primary_layer") in {"Frontend", "Backend", "API", "AI/ML", "Scripts"}
    ]
    if has_frontend and has_backend:
        if len(non_root_services) >= 3 or len(node_build_targets) >= 2:
            return "monorepo"
        return "fullstack_split"
    if len(build_targets) >= 3 or len(non_root_services) >= 3:
        return "monorepo"
    if has_frontend and not has_backend:
        return "frontend_spa"
    if has_backend and not has_frontend:
        return "backend_service"
    if node_build_targets or py_targets:
        return "single_service"
    return "library_or_cli"


def analyze_project_intelligence(
    owner: str,
    repo: str,
    tree_data: dict[str, Any],
    manifest_contents: dict[str, str] | None = None,
    *,
    branch: str | None = None,
    runtime: RuntimeEnvironmentCapabilities | None = None,
) -> ProjectIntelligenceReport:
    """Build a structured ProjectIntelligenceReport from repository tree and manifests."""
    entries = tree_data.get("entries") or []
    discovery = summarize_repository_discovery(entries)
    blob_paths = discovery["all_blob_paths"]
    blob_set = set(blob_paths)
    manifests = manifest_contents or {}

    tech = detect_technologies(blob_paths, manifests)
    flat_stack: list[str] = list(tech.get("flat", []))
    layer_counts: dict[str, int] = discovery["layer_counts"]
    detected_layers: list[str] = discovery["detected_layers"]

    runtime_caps = runtime or probe_runtime_capabilities()

    non_skill_manifests = [
        p for p in discovery["manifest_paths"] if not p.lower().startswith(_AGENT_SKILL_PREFIXES)
    ]

    build_targets: list[WorkspaceBuildTarget] = []
    seen_python_roots: set[str] = set()
    for mpath in non_skill_manifests:
        lower = mpath.lower()
        name = PurePosixPath(lower).name
        content = manifests.get(mpath, "")
        if name == "package.json":
            build_targets.append(_detect_node_target(mpath, content, blob_set, blob_paths))
        elif name in {"pyproject.toml", "requirements.txt", "pipfile", "setup.py"}:
            root = _parent_root(mpath)
            if root not in seen_python_roots:
                seen_python_roots.add(root)
                build_targets.append(_detect_python_target(mpath, content, blob_set))
        elif name == "go.mod":
            build_targets.append(
                WorkspaceBuildTarget(
                    root_path=_parent_root(mpath),
                    ecosystem="go",
                    package_manager="go",
                    manifest_path=mpath,
                    lockfile_path=_find_sibling_lockfile(_parent_root(mpath), blob_set, ("go.sum",)),
                )
            )
        elif name == "cargo.toml":
            build_targets.append(
                WorkspaceBuildTarget(
                    root_path=_parent_root(mpath),
                    ecosystem="rust",
                    package_manager="cargo",
                    manifest_path=mpath,
                    lockfile_path=_find_sibling_lockfile(_parent_root(mpath), blob_set, ("Cargo.lock",)),
                )
            )

    has_frontend = bool(layer_counts.get("Frontend")) or any(
        t.ecosystem == "node" and t.framework in {"React", "Next.js", "Vue.js", "Svelte", "Angular"}
        for t in build_targets
    )
    has_backend = bool(layer_counts.get("Backend")) or any(
        t.ecosystem in {"python", "go", "rust"}
        or (t.ecosystem == "node" and t.framework in {"Express", "Fastify", "NestJS"})
        for t in build_targets
    )
    has_tests = bool(layer_counts.get("Tests")) or any(t.has_test_script for t in build_targets)
    has_docker = any(
        PurePosixPath(p.lower()).name.startswith(("dockerfile", "docker-compose", "compose."))
        for p in non_skill_manifests
    ) or ("Docker" in flat_stack or "Docker Compose" in flat_stack)
    has_ci = any(p.lower().startswith(".github/workflows/") for p in blob_paths)

    node_buildable = any(t.ecosystem == "node" and t.has_build_script for t in build_targets)
    has_bundle_target = any(
        t.ecosystem == "node" and t.bundler in {"vite", "next", "webpack", "rollup", "parcel", "esbuild"}
        for t in build_targets
    ) or has_frontend
    supports_lighthouse = has_frontend
    supports_dep_audit = any(
        t.lockfile_path is not None or t.manifest_path.endswith(("package.json", "requirements.txt", "pyproject.toml"))
        for t in build_targets
    )
    supports_ast = any(
        PurePosixPath(p).suffix.lower() in SOURCE_EXTENSIONS
        for p in blob_paths
        if not p.lower().startswith(_AGENT_SKILL_PREFIXES)
    )

    unavailable_reasons: dict[str, str] = {}
    can_exec_build = node_buildable and runtime_caps.node_available and runtime_caps.npm_available
    if node_buildable and not can_exec_build:
        unavailable_reasons["production_build"] = (
            "Node.js/npm runtime binaries are missing in the execution environment."
        )
    elif not node_buildable:
        unavailable_reasons["production_build"] = (
            "No Node.js/frontend build script detected in repository manifests."
        )

    can_exec_lighthouse = (
        supports_lighthouse
        and runtime_caps.chrome_available
        and runtime_caps.lighthouse_available
    )
    if supports_lighthouse and not can_exec_lighthouse:
        if not runtime_caps.chrome_available:
            unavailable_reasons["lighthouse"] = (
                "Headless Chrome/Chromium is not installed in the current runtime environment."
            )
        elif not runtime_caps.lighthouse_available:
            unavailable_reasons["lighthouse"] = (
                "Lighthouse CLI binary is not installed in the current runtime environment."
            )
    elif not supports_lighthouse:
        unavailable_reasons["lighthouse"] = (
            "No web frontend target detected (provide a live target URL to audit an external web deployment)."
        )

    capabilities = RepositoryCapabilityMatrix(
        supports_production_build=node_buildable,
        can_execute_production_build_here=can_exec_build,
        supports_bundle_analysis=has_bundle_target,
        supports_lighthouse=supports_lighthouse,
        can_execute_lighthouse_here=can_exec_lighthouse,
        supports_dependency_audit=supports_dep_audit,
        supports_secret_scanning=bool(blob_paths),
        supports_ast_architecture_analysis=supports_ast,
        supports_container_review=has_docker,
        supports_ci_review=has_ci,
        unavailable_reasons=unavailable_reasons,
    )

    entry_points = [
        p
        for p in blob_paths
        if not p.lower().startswith(_AGENT_SKILL_PREFIXES)
        and PurePosixPath(p).name in _ENTRY_POINT_FILENAMES
    ][:25]

    arch_style = _infer_architecture_style(
        total_files=len(blob_paths),
        has_frontend=has_frontend,
        has_backend=has_backend,
        build_targets=build_targets,
        app_roots=discovery["application_roots"],
    )

    return ProjectIntelligenceReport(
        repository=f"{owner}/{repo}",
        branch=branch or tree_data.get("ref") or "main",
        head_sha=tree_data.get("sha"),
        architecture_style=arch_style,
        primary_languages=list(discovery["languages"].keys()),
        tech_stack=flat_stack,
        tech_stack_detailed=tech.get("by_category", {}),
        detected_layers=detected_layers,
        layer_counts=layer_counts,
        has_frontend=has_frontend,
        has_backend=has_backend,
        has_tests=has_tests,
        has_docker=has_docker,
        has_ci=has_ci,
        total_indexed_files=len(blob_paths),
        build_targets=build_targets,
        runtime=runtime_caps,
        capabilities=capabilities,
        manifest_paths=non_skill_manifests[:30],
        entry_points=entry_points,
    )


def build_project_intelligence_from_github(
    service: GitHubService,
    owner: str,
    repo: str,
    *,
    ref: str | None = None,
    max_manifests: int = 12,
    runtime: RuntimeEnvironmentCapabilities | None = None,
) -> ProjectIntelligenceReport:
    """Fetch tree + key manifests via GitHubService and compute ProjectIntelligenceReport."""
    details = service.get_repository_details(owner, repo)
    target_branch = (ref or details.get("default_branch") or "main").strip()
    tree_data = service.get_repository_tree(owner, repo, ref=target_branch, recursive=True)
    entries = tree_data.get("entries") or []
    discovery = summarize_repository_discovery(entries)

    manifest_candidates = [
        p
        for p in discovery["manifest_paths"]
        if not p.lower().startswith(_AGENT_SKILL_PREFIXES)
        and PurePosixPath(p.lower()).name in {
            "package.json",
            "pyproject.toml",
            "requirements.txt",
            "pipfile",
            "setup.py",
            "go.mod",
            "cargo.toml",
            "dockerfile",
            "docker-compose.yml",
            "docker-compose.yaml",
            "compose.yaml",
            "render.yaml",
        }
    ][:max_manifests]

    manifest_contents: dict[str, str] = {}
    if manifest_candidates:
        explorer = RepositoryExplorer(service)
        fetched = explorer.fetch_files_concurrently(
            owner,
            repo,
            manifest_candidates,
            ref=target_branch,
            max_files=max_manifests,
            max_bytes_per_file=35_000,
        )
        for path, item in fetched.items():
            if not item.get("blocked") and item.get("content"):
                manifest_contents[path] = str(item["content"])

    return analyze_project_intelligence(
        owner,
        repo,
        tree_data,
        manifest_contents,
        branch=tree_data.get("ref") or target_branch,
        runtime=runtime,
    )
