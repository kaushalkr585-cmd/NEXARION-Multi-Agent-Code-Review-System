"""Short, read-only repository tours for chat."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import PurePosixPath
from urllib.parse import quote

from code_review.github.discovery import detect_technologies, summarize_repository_discovery
from code_review.github.service import GitHubApiError, GitHubService

_DEPENDENCIES = {"package.json", "pyproject.toml", "requirements.txt", "go.mod", "cargo.toml"}
_STARTS = (
    (r"(?:src/)?(?:app/|pages/)(?:page|index)\.[jt]sx?", "Look here for the home page."),
    (r"(?:src/)?app\.[jt]sx", "Start with the main UI component."),
    (r"(?:src/)?(?:main|index)\.[jt]sx?", "Follow how the application starts."),
    (r"(?:app|main|server|manage)\.(?:py|go|rs|js|ts)", "Check how the application starts."),
    (r"index\.html", "Start with the HTML page."),
    (r"readme(?:\.md|\.rst)?", "Check the project notes."),
)


def _link(slug: str, branch: str, path: str, *, folder: bool = False) -> str:
    kind = "tree" if folder else "blob"
    url = f"https://github.com/{quote(slug)}/{kind}/{quote(branch)}/{quote(path)}"
    label = re.sub(r"[\x00-\x1f\x60\[\]]", "_", path)
    return f"[`{label}{'/' if folder else ''}`]({url})"


def stream_repository_tour(
    service: GitHubService, owner: str, repo: str, branch: str, *, description: str, allow_manifest: bool
) -> Iterator[str]:
    """Use one tree request and at most one small manifest. Never schedule analysis."""
    if description.strip():
        # Render repository-provided prose as text, never as Markdown links or images.
        summary = " ".join(description.split())
        if len(summary) > 220:
            summary = summary[:217].rsplit(" ", 1)[0] + "…"
        yield re.sub(r"([\\*_\x60\[\]<>#~!|$])", r"\\\1", summary) + "\n\n"

    tree = service.get_repository_tree(
        owner, repo, ref=branch, max_entries=2000, walk_truncated=False
    )
    discovery = summarize_repository_discovery(tree.get("entries", []))
    paths = discovery["all_blob_paths"]
    if not paths:
        yield "I couldn’t find any visible files on this branch. Try another branch or check repository access."
        return

    slug = f"{owner}/{repo}"
    languages = list(discovery["languages"])
    directories = list(discovery["top_level_directories"])
    count = len(paths)
    intro = f"I found **{count:,} {'file' if count == 1 else 'files'}**"
    if directories and count > 1:
        main_dir = _link(slug, branch, directories[0], folder=True)
        folder_count = discovery["top_level_directories"][directories[0]]
        intro += f", including {folder_count:,} in {main_dir}"
    if languages:
        intro += f". **{languages[0]}** is the most common language by file count"
    yield intro + "."
    if tree.get("truncated"):
        yield " This is a partial view of a larger repository."

    candidates = sorted(
        (p for p in paths if not p.startswith(".") and not re.search(r"(?:^|/)(?:dist|build|vendor|tests?)/", p)),
        key=lambda p: (p.count("/"), len(p)),
    )
    manifest = next((p for p in candidates if PurePosixPath(p).name.lower() in _DEPENDENCIES), None)
    manifests: dict[str, str] = {}
    if manifest and allow_manifest:
        try:
            result = service.fetch_file(owner, repo, manifest, branch, max_bytes=30_000)
            if not result.get("blocked") and result.get("content"):
                manifests[manifest] = result["content"]
        except GitHubApiError:
            pass  # The tree still supports a useful tour.
    stack = detect_technologies(candidates, manifests)["flat"]
    if stack:
        yield "\n\n**Likely tech stack**  \n" + " · ".join(stack[:6])

    stops: dict[str, str] = {}
    for pattern, note in _STARTS:
        match = re.compile(r"(?:^|/)" + pattern + "$", re.I)
        path = next((p for p in candidates if match.search(p)), None)
        if path:
            stops[path] = note
        if len(stops) == 2:
            break
    if manifest:
        stops[manifest] = "See the project dependencies."
    if stops:
        yield "\n\n**Where I’d start**\n" + "".join(
            f"\n- {_link(slug, branch, path)} — {note}" for path, note in stops.items()
        )
    else:
        yield "\n\n**Files to explore**\n\n" + " · ".join(
            _link(slug, branch, path) for path in (candidates or paths)[:3]
        )
