"""Language-agnostic repository discovery, layer classification, and stack detection.

Works across arbitrary repository layouts (single-service, monorepo, frontend-only,
backend-only, multi-service) regardless of directory names or depth, and never
lets skill/vendor/tool-metadata directories hide root or nested application files.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

# Architectural layers recognized across repositories.
LAYER_NAMES: tuple[str, ...] = (
    "Backend",
    "Frontend",
    "API",
    "Database",
    "AI/ML",
    "Infrastructure",
    "Tests",
    "Documentation",
    "Scripts",
    "Configuration",
    "Agent skills",
    "Other",
)

# Exact or prefix manifest filenames across ecosystems & depths.
EXACT_MANIFEST_NAMES: set[str] = {
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "pyproject.toml",
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-prod.txt",
    "requirements-test.txt",
    "setup.py",
    "setup.cfg",
    "pipfile",
    "poetry.lock",
    "uv.lock",
    "alembic.ini",
    "go.mod",
    "go.sum",
    "go.work",
    "cargo.toml",
    "cargo.lock",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gemfile",
    "composer.json",
    "dockerfile",
    "caddyfile",
    "nginx.conf",
    "makefile",
    "procfile",
    "readme.md",
    "readme.rst",
    "readme.txt",
    "readme",
    "architecture.md",
    "contributing.md",
    ".env.example",
    ".env.production.example",
    "vercel.json",
    "render.yaml",
    "fly.toml",
    "netlify.toml",
}

MANIFEST_PREFIXES: tuple[str, ...] = (
    "requirements",
    "tsconfig",
    "vite.config",
    "next.config",
    "tailwind.config",
    "postcss.config",
    "vitest.config",
    "jest.config",
    "playwright.config",
    "eslint.config",
    "pytest.ini",
    "docker-compose",
    "compose.",
    "dockerfile.",
    "openapi.",
    "swagger.",
    "readme.",
)

SOURCE_EXTENSIONS: set[str] = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".php",
    ".cs",
    ".cpp",
    ".c",
    ".h",
    ".hpp",
    ".sql",
    ".sh",
    ".bash",
    ".ps1",
}

LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "React/JavaScript",
    ".ts": "TypeScript",
    ".tsx": "React/TypeScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".sql": "SQL",
    ".sh": "Shell",
    ".ps1": "PowerShell",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".md": "Markdown",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".json": "JSON",
    ".toml": "TOML",
    ".tf": "Terraform",
}

_BACKEND_HINTS = (
    "backend",
    "server",
    "api",
    "app",
    "service",
    "services",
    "worker",
    "workers",
    "fastapi",
    "django",
    "flask",
    "controllers",
    "routes",
    "routers",
    "middleware",
    "handlers",
    "core",
    "domain",
)
_FRONTEND_HINTS = (
    "frontend",
    "client",
    "web",
    "ui",
    "pages",
    "components",
    "hooks",
    "views",
    "layouts",
    "styles",
    "store",
    "contexts",
    "public",
)
_DATABASE_HINTS = (
    "db",
    "database",
    "models",
    "schemas",
    "migrations",
    "alembic",
    "prisma",
    "drizzle",
    "sql",
    "repositories",
    "dao",
)
_AIML_HINTS = (
    "rag",
    "llm",
    "ai",
    "ml",
    "agent",
    "agents",
    "embedding",
    "embeddings",
    "vector",
    "vectorstore",
    "chroma",
    "faiss",
    "retrieval",
    "retriever",
    "chunking",
    "ingest",
    "ingestion",
    "prompt",
    "prompts",
    "inference",
)
_INFRA_HINTS = (
    "infra",
    "infrastructure",
    "deploy",
    "deployment",
    "docker",
    "nginx",
    "caddy",
    "k8s",
    "kubernetes",
    "helm",
    "terraform",
    ".github",
    "ci",
    "cd",
)
_TEST_HINTS = ("test", "tests", "__tests__", "spec", "specs", "e2e", "pytest")
_DOC_HINTS = ("doc", "docs", "documentation", "guides", "adr")
_SCRIPT_HINTS = ("script", "scripts", "bin", "tools", "cli")
_AGENT_SKILL_PREFIXES = (".agents/", ".agent/", ".claude/", ".cursor/", ".codex/")


def is_manifest_path(path: str) -> bool:
    """Return True if *path* (at any depth) is a manifest, build, infra, or key doc file."""
    norm = path.replace("\\", "/").strip("/")
    if not norm:
        return False
    lower = norm.lower()
    name = PurePosixPath(lower).name
    if name in EXACT_MANIFEST_NAMES:
        return True
    if any(name.startswith(prefix) for prefix in MANIFEST_PREFIXES):
        return True
    if lower.startswith(".github/workflows/") and (lower.endswith(".yml") or lower.endswith(".yaml")):
        return True
    if name.endswith((".tf", ".tfvars", ".csproj", ".sln")):
        return True
    if "/nginx/" in f"/{lower}/" and name.endswith(".conf"):
        return True
    return False


def _manifest_priority(path: str) -> tuple[int, int, str]:
    """Sort primary project manifests before nested sub-package or agent-skill manifests."""
    norm = path.replace("\\", "/").strip("/")
    lower = norm.lower()
    depth = norm.count("/")
    if lower.startswith(_AGENT_SKILL_PREFIXES):
        return (9, depth, lower)
    name = PurePosixPath(lower).name
    if depth == 0:
        if name.startswith("readme"):
            return (0, depth, lower)
        if name in {"package.json", "pyproject.toml", "requirements.txt", "go.mod", "cargo.toml"}:
            return (0, depth, lower)
        return (1, depth, lower)
    if name in {"package.json", "pyproject.toml", "requirements.txt", "go.mod", "cargo.toml", "pom.xml", "alembic.ini"}:
        return (1, depth, lower)
    if lower.startswith(".github/workflows/") or "docker" in name or name in {"caddyfile", "nginx.conf"}:
        return (2, depth, lower)
    return (3, depth, lower)


def discover_manifests(paths: list[str]) -> list[str]:
    """Return all manifest/config/doc files across any depth, prioritizing real app layers."""
    matched = [p for p in paths if is_manifest_path(p)]
    matched.sort(key=_manifest_priority)
    return matched


def classify_file_layer(path: str) -> str:
    """Classify a single repository file into an architectural layer."""
    norm = path.replace("\\", "/").strip("/")
    lower = norm.lower()
    parts = [part for part in lower.split("/") if part]
    if not parts:
        return "Other"

    if lower.startswith(_AGENT_SKILL_PREFIXES) or parts[0] in {".agents", ".agent", ".claude", ".cursor"}:
        return "Agent skills"

    name = parts[-1]
    suffix = PurePosixPath(name).suffix.lower()
    dir_parts = set(parts[:-1])
    stem = PurePosixPath(name).stem.lower()

    # Tests take precedence when in a test directory or named as a test file.
    if (
        dir_parts & set(_TEST_HINTS)
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", ".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.ts", ".spec.tsx", ".spec.js"))
        or name in {"conftest.py", "pytest.ini", "vitest.config.ts", "jest.config.js", "playwright.config.ts"}
    ):
        return "Tests"

    # Infrastructure & CI/CD
    if (
        lower.startswith(".github/")
        or dir_parts & set(_INFRA_HINTS)
        or name.startswith(("dockerfile", "docker-compose", "compose.", "caddyfile"))
        or name in {"caddyfile", "nginx.conf", "procfile", "vercel.json", "render.yaml", "fly.toml", "netlify.toml", ".dockerignore"}
        or suffix in {".tf", ".tfvars"}
    ):
        return "Infrastructure"

    # Documentation
    if dir_parts & set(_DOC_HINTS) or suffix in {".md", ".rst", ".adoc"} or name.startswith("readme"):
        return "Documentation"

    # Scripts
    if dir_parts & set(_SCRIPT_HINTS) or suffix in {".sh", ".bash", ".ps1", ".bat"}:
        return "Scripts"

    # Database / Migrations / Models
    if dir_parts & set(_DATABASE_HINTS) or "migration" in lower or name in {"alembic.ini", "schema.prisma"} or suffix == ".sql":
        if dir_parts & set(_FRONTEND_HINTS):
            return "Frontend"
        return "Database"

    # AI / ML / RAG directories (explicit folder signals take precedence over filename stems)
    if dir_parts & set(_AIML_HINTS):
        if dir_parts & set(_FRONTEND_HINTS):
            return "Frontend"
        return "AI/ML"

    # Explicit API / Routes
    if dir_parts & {"api", "routes", "routers", "endpoints", "controllers", "graphql"} and not (dir_parts & set(_FRONTEND_HINTS)):
        if suffix in SOURCE_EXTENSIONS:
            return "API"

    # AI / ML / RAG modules identified by filename stem
    tokens = set(re.split(r"[^a-z0-9]+", stem))
    if tokens & {"rag", "llm", "embedding", "embeddings", "vectorstore", "chroma", "faiss", "retriever", "langchain", "langgraph"}:
        if dir_parts & set(_FRONTEND_HINTS):
            return "Frontend"
        return "AI/ML"

    # Frontend
    if (
        suffix in {".tsx", ".jsx", ".vue", ".svelte", ".css", ".scss", ".less", ".html"}
        or dir_parts & set(_FRONTEND_HINTS)
        or name.startswith(("vite.config", "next.config", "tailwind.config", "postcss.config"))
    ):
        return "Frontend"

    # Backend source code (Python, Go, Rust, Java, server JS/TS)
    if dir_parts & set(_BACKEND_HINTS):
        if is_manifest_path(norm) and suffix in {".json", ".toml", ".yml", ".yaml", ".ini", ".cfg", ".txt"}:
            return "Backend"
        if suffix in SOURCE_EXTENSIONS or suffix in {".toml", ".cfg", ".ini", ".txt"}:
            return "Backend"

    if suffix in {".py", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".cs"}:
        return "Backend"
    if suffix in {".ts", ".js", ".mjs", ".cjs"}:
        return "Frontend" if not (dir_parts & set(_BACKEND_HINTS)) else "Backend"

    # Configuration files
    if (
        is_manifest_path(norm)
        or suffix in {".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".env", ".example"}
        or name.startswith(".")
    ):
        return "Configuration"

    return "Other"


def detect_application_roots(blob_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Identify logical application/service roots dynamically from tree blobs."""
    by_root: dict[str, dict[str, Any]] = {}
    root_markers = {
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "go.mod",
        "cargo.toml",
        "pom.xml",
        "dockerfile",
        "alembic.ini",
    }

    # First identify directories owning manifest files (ignoring .agents/).
    candidate_roots: set[str] = {"."}
    for entry in blob_entries:
        path = str(entry.get("path", "")).replace("\\", "/").strip("/")
        if not path or path.lower().startswith(_AGENT_SKILL_PREFIXES):
            continue
        p = PurePosixPath(path)
        name = p.name.lower()
        parent = str(p.parent) if str(p.parent) != "." else "."
        if name in root_markers and parent.count("/") <= 1:
            candidate_roots.add(parent)
        top = path.split("/", 1)[0] if "/" in path else "."
        if top != "." and not top.startswith("."):
            candidate_roots.add(top)

    for root in sorted(candidate_roots):
        by_root[root] = {
            "root": root,
            "file_count": 0,
            "layers": {},
            "manifests": [],
            "languages": {},
        }

    for entry in blob_entries:
        path = str(entry.get("path", "")).replace("\\", "/").strip("/")
        if not path:
            continue
        matched_root = "."
        # Longest prefix match among candidate roots.
        best_len = -1
        for root in by_root:
            if root != "." and (path == root or path.startswith(root + "/")) and len(root) > best_len:
                matched_root = root
                best_len = len(root)
        bucket = by_root[matched_root]
        bucket["file_count"] += 1
        layer = classify_file_layer(path)
        bucket["layers"][layer] = bucket["layers"].get(layer, 0) + 1
        if is_manifest_path(path):
            bucket["manifests"].append(path)
        lang = LANGUAGE_BY_EXT.get(PurePosixPath(path).suffix.lower())
        if lang:
            bucket["languages"][lang] = bucket["languages"].get(lang, 0) + 1

    # Drop empty placeholders
    roots = [v for v in by_root.values() if v["file_count"] > 0]
    for r in roots:
        r["manifests"] = sorted(r["manifests"], key=_manifest_priority)[:15]
        # Primary layer heuristic
        non_doc = {k: v for k, v in r["layers"].items() if k not in {"Documentation", "Configuration", "Other", "Agent skills"}}
        primary_source = non_doc or r["layers"]
        r["primary_layer"] = max(primary_source.items(), key=lambda kv: kv[1])[0] if primary_source else "Other"
    roots.sort(key=lambda r: (0 if r["root"] != "." else 1, -r["file_count"], r["root"]))
    return roots


def summarize_repository_discovery(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute complete directory, layer, language, and manifest structure from tree entries."""
    blobs = [e for e in entries if e.get("type", "blob") == "blob" and e.get("path")]
    all_paths = [str(e["path"]).replace("\\", "/").strip("/") for e in blobs]

    files_by_layer: dict[str, list[str]] = {layer: [] for layer in LAYER_NAMES}
    languages: dict[str, int] = {}
    top_level_dirs: dict[str, int] = {}
    root_files: list[str] = []

    for path in all_paths:
        layer = classify_file_layer(path)
        files_by_layer.setdefault(layer, []).append(path)
        ext = PurePosixPath(path).suffix.lower()
        lang = LANGUAGE_BY_EXT.get(ext)
        if lang:
            languages[lang] = languages.get(lang, 0) + 1
        if "/" in path:
            top = path.split("/", 1)[0]
            top_level_dirs[top] = top_level_dirs.get(top, 0) + 1
        else:
            root_files.append(path)

    layer_counts = {k: len(v) for k, v in files_by_layer.items() if v}
    manifest_paths = discover_manifests(all_paths)
    app_roots = detect_application_roots(blobs)

    return {
        "total_blobs": len(blobs),
        "all_blob_paths": all_paths,
        "root_files": sorted(root_files),
        "top_level_directories": dict(sorted(top_level_dirs.items(), key=lambda kv: (-kv[1], kv[0]))),
        "files_by_layer": {k: v for k, v in files_by_layer.items() if v},
        "layer_counts": layer_counts,
        "detected_layers": [k for k in LAYER_NAMES if layer_counts.get(k, 0) > 0 and k != "Agent skills"],
        "languages": dict(sorted(languages.items(), key=lambda kv: -kv[1])),
        "manifest_paths": manifest_paths,
        "application_roots": app_roots,
    }


def _add_tech(
    target: dict[str, dict[str, set[str]]],
    category: str,
    name: str,
    evidence: str,
) -> None:
    bucket = target.setdefault(category, {})
    bucket.setdefault(name, set()).add(evidence)


_PY_PACKAGE_MAP: list[tuple[str, str, str]] = [
    ("fastapi", "backend", "FastAPI"),
    ("uvicorn", "backend", "Uvicorn"),
    ("gunicorn", "backend", "Gunicorn"),
    ("django", "backend", "Django"),
    ("flask", "backend", "Flask"),
    ("starlette", "backend", "Starlette"),
    ("pydantic", "backend", "Pydantic"),
    ("httpx", "backend", "httpx"),
    ("aiohttp", "backend", "aiohttp"),
    ("celery", "backend", "Celery"),
    ("chromadb", "ai_and_data", "ChromaDB"),
    ("faiss", "ai_and_data", "FAISS"),
    ("langchain", "ai_and_data", "LangChain"),
    ("langgraph", "ai_and_data", "LangGraph"),
    ("llama-index", "ai_and_data", "LlamaIndex"),
    ("llama_index", "ai_and_data", "LlamaIndex"),
    ("openai", "ai_and_data", "OpenAI SDK"),
    ("anthropic", "ai_and_data", "Anthropic SDK"),
    ("google-generativeai", "ai_and_data", "Google Generative AI"),
    ("google-genai", "ai_and_data", "Google GenAI"),
    ("sentence-transformers", "ai_and_data", "SentenceTransformers"),
    ("transformers", "ai_and_data", "HuggingFace Transformers"),
    ("torch", "ai_and_data", "PyTorch"),
    ("scikit-learn", "ai_and_data", "Scikit-learn"),
    ("numpy", "ai_and_data", "NumPy"),
    ("pandas", "ai_and_data", "Pandas"),
    ("pypdf", "ai_and_data", "pypdf"),
    ("pymupdf", "ai_and_data", "PyMuPDF"),
    ("sqlalchemy", "ai_and_data", "SQLAlchemy"),
    ("alembic", "ai_and_data", "Alembic"),
    ("psycopg", "ai_and_data", "PostgreSQL"),
    ("asyncpg", "ai_and_data", "PostgreSQL (asyncpg)"),
    ("pymysql", "ai_and_data", "MySQL"),
    ("pymongo", "ai_and_data", "MongoDB"),
    ("motor", "ai_and_data", "MongoDB"),
    ("redis", "ai_and_data", "Redis"),
    ("qdrant", "ai_and_data", "Qdrant"),
    ("pinecone", "ai_and_data", "Pinecone"),
    ("weaviate", "ai_and_data", "Weaviate"),
    ("pytest", "testing", "pytest"),
    ("ruff", "testing", "Ruff"),
    ("bandit", "testing", "Bandit"),
    ("mypy", "testing", "mypy"),
]

_NPM_PACKAGE_MAP: list[tuple[str, str, str]] = [
    ("next", "frontend", "Next.js"),
    ("react", "frontend", "React"),
    ("vue", "frontend", "Vue.js"),
    ("svelte", "frontend", "Svelte"),
    ("@angular/core", "frontend", "Angular"),
    ("vite", "frontend", "Vite"),
    ("typescript", "frontend", "TypeScript"),
    ("tailwindcss", "frontend", "Tailwind CSS"),
    ("zustand", "frontend", "Zustand"),
    ("@reduxjs/toolkit", "frontend", "Redux Toolkit"),
    ("axios", "frontend", "Axios"),
    ("express", "backend", "Express"),
    ("@nestjs/core", "backend", "NestJS"),
    ("fastify", "backend", "Fastify"),
    ("prisma", "ai_and_data", "Prisma"),
    ("pg", "ai_and_data", "PostgreSQL"),
    ("mongoose", "ai_and_data", "MongoDB"),
    ("ioredis", "ai_and_data", "Redis"),
    ("redis", "ai_and_data", "Redis"),
    ("vitest", "testing", "Vitest"),
    ("jest", "testing", "Jest"),
    ("@playwright/test", "testing", "Playwright"),
    ("playwright", "testing", "Playwright"),
    ("cypress", "testing", "Cypress"),
]


def detect_technologies(
    paths: list[str],
    manifest_contents: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Detect frameworks, databases, AI/ML tools, infra, and test suites from ALL manifests & paths."""
    categorized: dict[str, dict[str, set[str]]] = {
        "frontend": {},
        "backend": {},
        "ai_and_data": {},
        "infrastructure": {},
        "testing": {},
    }
    manifest_contents = manifest_contents or {}

    # 1. Path & file-level structural evidence (skip .agents/ skill demos when inferring primary app stack)
    non_skill_paths = [p for p in paths if not p.lower().startswith(_AGENT_SKILL_PREFIXES)]
    for path in non_skill_paths:
        lower = path.lower()
        name = PurePosixPath(lower).name
        if name.endswith((".tsx", ".jsx")):
            _add_tech(categorized, "frontend", "React", path)
        if name.endswith((".ts", ".tsx")) or name.startswith("tsconfig"):
            _add_tech(categorized, "frontend", "TypeScript", path)
        if lower.endswith(".py"):
            _add_tech(categorized, "backend", "Python", path)
        if lower.endswith(".go") or name == "go.mod":
            _add_tech(categorized, "backend", "Go", path)
        if lower.endswith(".rs") or name == "cargo.toml":
            _add_tech(categorized, "backend", "Rust", path)
        if name.startswith("dockerfile"):
            _add_tech(categorized, "infrastructure", "Docker", path)
        if name.startswith(("docker-compose", "compose.")):
            _add_tech(categorized, "infrastructure", "Docker Compose", path)
        if name == "caddyfile":
            _add_tech(categorized, "infrastructure", "Caddy", path)
        if name == "nginx.conf" or "/nginx/" in f"/{lower}/":
            _add_tech(categorized, "infrastructure", "Nginx", path)
        if lower.startswith(".github/workflows/"):
            _add_tech(categorized, "infrastructure", "GitHub Actions", path)
        if lower.endswith((".tf", ".tfvars")):
            _add_tech(categorized, "infrastructure", "Terraform", path)
        if name == "alembic.ini" or "/alembic/" in f"/{lower}/":
            _add_tech(categorized, "ai_and_data", "Alembic", path)

    # 2. Parse ALL manifest contents at any depth (skipping .agents/ manifests)
    for manifest_path, raw_content in manifest_contents.items():
        if not raw_content or manifest_path.lower().startswith(_AGENT_SKILL_PREFIXES):
            continue
        lower_path = manifest_path.lower()
        name = PurePosixPath(lower_path).name
        content_lower = raw_content.lower()

        if name == "package.json":
            try:
                pkg = json.loads(raw_content)
                deps = {
                    **pkg.get("dependencies", {}),
                    **pkg.get("devDependencies", {}),
                    **pkg.get("peerDependencies", {}),
                }
                for dep_key, cat, label in _NPM_PACKAGE_MAP:
                    if dep_key in deps:
                        _add_tech(categorized, cat, label, manifest_path)
            except Exception:
                pass
        elif "requirements" in name or name in {"pyproject.toml", "setup.py", "setup.cfg", "pipfile"}:
            _add_tech(categorized, "backend", "Python", manifest_path)
            for pkg_token, cat, label in _PY_PACKAGE_MAP:
                if re.search(rf"(?<![a-z0-9_]){re.escape(pkg_token)}(?:[0-9._-]*)(?![a-z0-9_])", content_lower):
                    _add_tech(categorized, cat, label, manifest_path)
        elif name == "go.mod":
            _add_tech(categorized, "backend", "Go", manifest_path)
            for mod_tok, cat, label in (
                ("gin-gonic/gin", "backend", "Gin"),
                ("gofiber/fiber", "backend", "Fiber"),
                ("labstack/echo", "backend", "Echo"),
                ("pgx", "ai_and_data", "PostgreSQL"),
                ("gorm.io", "ai_and_data", "GORM"),
            ):
                if mod_tok in content_lower:
                    _add_tech(categorized, cat, label, manifest_path)
        elif name == "cargo.toml":
            _add_tech(categorized, "backend", "Rust", manifest_path)
            for crate_tok, cat, label in (
                ("axum", "backend", "Axum"),
                ("actix-web", "backend", "Actix Web"),
                ("tokio", "backend", "Tokio"),
                ("sqlx", "ai_and_data", "SQLx"),
            ):
                if crate_tok in content_lower:
                    _add_tech(categorized, cat, label, manifest_path)
        elif name.startswith(("docker-compose", "compose.")):
            _add_tech(categorized, "infrastructure", "Docker Compose", manifest_path)
            for img_tok, cat, label in (
                ("postgres", "ai_and_data", "PostgreSQL"),
                ("mysql", "ai_and_data", "MySQL"),
                ("mongo", "ai_and_data", "MongoDB"),
                ("redis", "ai_and_data", "Redis"),
                ("chroma", "ai_and_data", "ChromaDB"),
                ("qdrant", "ai_and_data", "Qdrant"),
                ("nginx", "infrastructure", "Nginx"),
                ("caddy", "infrastructure", "Caddy"),
            ):
                if img_tok in content_lower:
                    _add_tech(categorized, cat, label, manifest_path)

    by_category_formatted: dict[str, list[dict[str, Any]]] = {}
    flat_stack: list[str] = []
    for cat in ("frontend", "backend", "ai_and_data", "infrastructure", "testing"):
        items: list[dict[str, Any]] = []
        for tech_name, ev_paths in sorted(categorized.get(cat, {}).items()):
            items.append({"name": tech_name, "evidence": sorted(ev_paths)[:5]})
            if tech_name not in flat_stack:
                flat_stack.append(tech_name)
        if items:
            by_category_formatted[cat] = items

    return {
        "flat": flat_stack,
        "by_category": by_category_formatted,
    }
