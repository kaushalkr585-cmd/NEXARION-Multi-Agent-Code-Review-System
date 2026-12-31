from __future__ import annotations

import concurrent.futures
import json
import logging
import re
from collections.abc import Iterator
from difflib import SequenceMatcher
from typing import Any

import httpx
from sqlalchemy.orm import Session

from code_review.db.models import ConversationRepositoryContextRecord, UserRecord
from code_review.github.auth_resolver import (
    ResolvedGitHubAuth,
    ensure_github_tables,
    mark_connection_revoked_or_expired,
    resolve_user_github_context,
)
from code_review.github.explorer import RepositoryExplorer
from code_review.github.mode_router import (
    ChatMode,
    GitHubGuardDecision,
    GitHubToolGuard,
    IntentClassifier,
    ProgressMessageManager,
    UserIntent,
    extract_explicit_repo_slug,
)
from code_review.github.repository_tour import stream_repository_tour
from code_review.github.service import GitHubApiError, GitHubAuthError, GitHubService
from code_review.github.tools import GITHUB_TOOL_DEFINITIONS, GitHubToolRegistry
from code_review.llm.client import OllamaClient
from code_review.llm.nemotron_client import NemotronClient


def _stream_with_thinking_pref(
    llm_client: Any,
    payload: list[dict[str, str]],
    *,
    enable_thinking: bool = False,
) -> Iterator[str]:
    if hasattr(llm_client, "stream_chat"):
        if isinstance(llm_client, (NemotronClient, OllamaClient)):
            return llm_client.stream_chat(payload, enable_thinking=enable_thinking)
        return llm_client.stream_chat(payload)
    if isinstance(llm_client, (NemotronClient, OllamaClient)):
        return iter([llm_client.chat(payload, json_format=False, enable_thinking=enable_thinking)])
    return iter([llm_client.chat(payload, json_format=False)])

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 8

EXPLICIT_REPO_RE = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\b")
GITHUB_URL_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")


def looks_like_github_intent(
    prompt: str,
    has_locked_repo: bool = False,
    mode: ChatMode = "github",
) -> bool:
    intent = IntentClassifier.classify(
        prompt,
        mode=mode,
        has_locked_repo=has_locked_repo if mode == "github" else False,
    )
    return intent in {
        UserIntent.GITHUB_REPO_LIST,
        UserIntent.GITHUB_PR_OPERATION,
        UserIntent.GITHUB_REPO_INSPECTION,
    }


def _extract_explicit_repo_slug(prompt: str) -> str | None:
    return extract_explicit_repo_slug(prompt)


GENERIC_REPO_TERMS = {
    "html",
    "css",
    "js",
    "javascript",
    "react",
    "website",
    "web",
    "app",
    "project",
    "code",
    "repo",
    "repository",
    "node",
    "nodejs",
    "express",
    "tailwind",
    "test",
    "demo",
    "mongodb",
    "frontend",
    "backend",
}

_OVERVIEW_REQUEST = re.compile(
    r"\b(?:explore|browse|overview|tour|walkthrough|walk me through|summari[sz]e|summary|"
    r"describe|explain|show me around|tell me about|quick look|what does)\b",
    re.IGNORECASE,
)
_AUDIT_REQUEST = re.compile(
    r"\b(?:audit|inspect|review)\b|"
    r"\b(?:full|deep|comprehensive|complete|thorough|in[- ]depth|repo[- ]wide)\s+"
    r"(?:(?:repository|repo|codebase|security|code)\s+)?(?:analysis|scan|inspection|review|audit)\b|"
    r"\b(?:analy[sz]e|scan)\b.{0,35}\b(?:entire|whole|full)\b",
    re.IGNORECASE,
)
_NEGATED_AUDIT = re.compile(
    r"\b(?:no|not|don['’]?t|without|avoid|skip|instead of|rather than|never)\b"
    r"[^.!?\n]{0,50}\b(?:audit|inspection|inspect|review|analysis|scan)\b",
    re.IGNORECASE,
)


def _request_text(prompt: str) -> str:
    # Repository names such as owner/code-review or security-audit are not commands.
    text = re.sub(r"https?://github\.com/\S+|[\w.-]+/[\w.-]+", "repository", prompt or "", flags=re.I)
    return re.sub(r"\w+(?:[-.]\w+)+", "name", text.lower()).strip()


def is_full_repo_inspection_intent(prompt: str) -> bool:
    """Shared by durable jobs and inline inspections, after GitHub authorization."""
    text = _request_text(prompt)
    if not _AUDIT_REQUEST.search(text) or _NEGATED_AUDIT.search(text):
        return False
    if re.search(r"\b(?:your (?:multi|architecture|ui|performance)|deployed (?:you|u)|test (?:you|u))\b", text):
        return False
    if re.search(r"\b(?:pull request|pr|diff|commit|branch|folder|directory)\b", text):
        return False
    if re.search(r"\b(?:quick|brief|lightweight|high level|just explore|only explore)\b", text):
        return False
    if re.search(r"\b(?:file|function|class|module|readme|endpoint)\b", text.partition(" and ")[0]):
        return False
    # A tour of a review tool or a summary of an audit is still a conversational request.
    overview = _OVERVIEW_REQUEST.search(text)
    if overview and not _AUDIT_REQUEST.search(text[:overview.start()]) and not re.search(
        r"\b(?:run|perform|conduct|do|start|and|then)\s+(?:(?:a|an|the|full|security|code)\s+)*"
        r"(?:audit|inspect|review|inspection)\b", text
    ):
        return False
    return bool(
        re.search(r"\b(?:repo|repository|project|codebase|application)\b", text)
        or re.search(r"\b(?:full|comprehensive|deep|security)\s+(?:audit|review|inspection|analysis|scan)\b", text)
        or re.fullmatch(r"(?:please )?(?:(?:run|start|do) (?:an? )?)?(?:audit|inspect|review)(?: it| this)?[.!?]*", text)
    )


def is_repository_overview_intent(prompt: str) -> bool:
    """Keep focused questions in the interactive file/tool flow."""
    text = _request_text(prompt)
    return bool(
        _OVERVIEW_REQUEST.search(text)
        and not is_full_repo_inspection_intent(prompt)
        and not re.search(
            r"\b(?:file|function|class|module|readme|commit|branch|diff|issue|pull request|"
            r"bug|error|fix|debug|where|why|how|auth|authentication|endpoint|implementation|"
            r"vulnerabilities|performance|architecture|explain the code|line by line|changes|folder|directory)\b",
            text,
        )
        and not re.search(r"\.(?:py|[jt]sx?|json|md|go|rs|java|html|css|ya?ml)\b", prompt, re.I)
    )


_TOOL_CALL_JSON_LINE_RE = re.compile(
    r'^\s*(?:```json\s*)?\{\s*"(?:tool|tool_calls|function|name)"\s*:',
    re.IGNORECASE,
)
_TOOL_RESULT_MARKER_RE = re.compile(r"^\s*\[Tool\s+[^\]]*result\]\s*:", re.IGNORECASE)
_XML_TOOL_TAG_RE = re.compile(r"</?tool_call\b", re.IGNORECASE)

SYNTHESIS_SYSTEM_PROMPT = (
    "You are Nexarion, a Senior AI Software Architect and Security Engineer created by Kaushal.\n"
    "Tool data collection is COMPLETE. No tool-calling API is active in this response phase.\n\n"
    "STRICT RESPONSE RULES:\n"
    '1. NEVER output raw JSON tool calls (such as `{"tool": ...}`, `{"tool_calls": ...}`, `github_get_file_content`, or `<tool_call>`).\n'
    "2. NEVER output `[Tool ... result]:` markers, internal tool schemas, or raw GitHub API dictionaries.\n"
    "3. Synthesize a clear, grounded, publication-grade Markdown engineering report directly from the verified tool results provided.\n"
    "4. Cite only verified file paths, line numbers, code evidence, commit SHAs, and findings actually present in the supplied repository data.\n"
    "5. If specific requested files were not fetched or failed validation, explicitly mention which files were inspected and which were not, rather than guessing or claiming unverified results.\n"
    "6. Never expose internal LLM model names or inference providers unless explicitly asked, and omit decorative emojis from formal security/engineering audit findings and error reports."
)


def is_raw_tool_leakage(text: str) -> bool:
    """Detect whether LLM output contains unformatted tool-call JSON or raw API payloads."""
    s = (text or "").strip()
    if not s:
        return False

    # Check whole-string single JSON dict/list payloads
    if s.startswith("{") and s.endswith("}"):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict) and any(
                k in parsed
                for k in (
                    "tool",
                    "tool_calls",
                    "arguments",
                    "path",
                    "sha",
                    "html_url",
                    "line_count",
                    "truncated",
                    "size",
                    "content",
                    "entries",
                    "files_analyzed",
                    "agents_executed",
                )
            ):
                return True
        except Exception:
            pass
    # Check if text is a raw JSON list of commit/file objects
    if s.startswith("[") and s.endswith("]"):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                if any(
                    k in parsed[0] for k in ("tool", "name", "sha", "commit", "path", "full_name")
                ):
                    return True
        except Exception:
            pass
    # Check if wrapped in ```json code fences containing raw tool dictionary keys

    if s.startswith("```json") and s.endswith("```"):
        if any(
            k in s
            for k in (
                '"tool":',
                '"tool_calls":',
                '"arguments":',
                '"path":',
                '"line_count":',
                '"html_url":',
                '"truncated":',
                '"files_analyzed":',
            )
        ):
            return True

    # Check multi-line JSONL / embedded tool-call instructions anywhere in text
    if "github_get_file_content" in s or _XML_TOOL_TAG_RE.search(s):
        return True
    for line in s.splitlines():
        ls = line.strip()
        if not ls:
            continue
        if _TOOL_CALL_JSON_LINE_RE.match(ls) or _TOOL_RESULT_MARKER_RE.match(ls):
            return True
        if ls.startswith("{") and '"arguments"' in ls and ('"tool"' in ls or '"name"' in ls):
            return True

    return False


def _strip_poisoned_memory_from_prompt(base_prompt: str) -> str:
    """Remove historical memory blocks from system prompt inside active GitHub tool orchestration."""
    marker = "--- RELEVANT HISTORICAL MEMORY"
    if marker in base_prompt:
        return base_prompt.split(marker, 1)[0].rstrip()
    return base_prompt


def _filter_stream_tool_leakage(
    raw_iter: Iterator[str],
    state: dict[str, bool],
) -> Iterator[str]:
    """
    Buffer line prefixes during streaming so partial or complete JSON tool-call lines
    or [Tool result] markers are never emitted to the SSE token stream.
    """
    buf = ""
    in_tool_json_fence = False

    def _is_suspect_prefix(chunk_str: str) -> bool:
        stripped = chunk_str.lstrip()
        if not stripped:
            return False
        return (
            stripped.startswith("{")
            or stripped.startswith("[Tool")
            or stripped.startswith("<tool_call")
            or stripped.startswith("```json")
            or "github_get_file_content" in stripped
        )

    def _is_tool_line(line: str) -> bool:
        ls = line.strip()
        if not ls:
            return False
        if "github_get_file_content" in ls:
            return True
        if _TOOL_CALL_JSON_LINE_RE.match(ls) or _TOOL_RESULT_MARKER_RE.match(ls):
            return True
        if _XML_TOOL_TAG_RE.search(ls):
            return True
        if ls.startswith("{") and ('"tool"' in ls or '"tool_calls"' in ls) and '"arguments"' in ls:
            return True
        return False

    for piece in raw_iter:
        if not piece:
            continue
        buf += piece

        while "\n" in buf:
            line, rest = buf.split("\n", 1)
            buf = rest
            line_with_nl = line + "\n"
            ls = line.strip()

            if ls.startswith("```json"):
                # Peek: wait if inside tool fence; buffer until closing fence
                in_tool_json_fence = True
                state["fence_buf"] = state.get("fence_buf", "") + line_with_nl  # type: ignore[assignment]
                continue
            if in_tool_json_fence:
                fence_buf = str(state.get("fence_buf", "")) + line_with_nl
                state["fence_buf"] = fence_buf  # type: ignore[assignment]
                if ls == "```":
                    in_tool_json_fence = False
                    state["fence_buf"] = ""  # type: ignore[assignment]
                    if is_raw_tool_leakage(fence_buf):
                        state["leaked"] = True
                        continue
                    state["emitted"] = True
                    yield fence_buf
                continue

            if _is_tool_line(line):
                state["leaked"] = True
                continue
            if state.get("leaked") and (ls.startswith('{"path"') or ls == ""):
                continue

            state["emitted"] = True
            yield line_with_nl

        # Stream normal non-JSON prose smoothly without waiting for newline
        if not in_tool_json_fence and len(buf) >= 24 and not _is_suspect_prefix(buf):
            state["emitted"] = True
            yield buf
            buf = ""

    # Flush remaining tail buffer
    if in_tool_json_fence:
        fence_buf = str(state.get("fence_buf", "")) + buf
        if not is_raw_tool_leakage(fence_buf) and fence_buf.strip():
            state["emitted"] = True
            yield fence_buf
        else:
            state["leaked"] = True
    elif buf:
        if _is_tool_line(buf) or is_raw_tool_leakage(buf):
            state["leaked"] = True
        else:
            state["emitted"] = True
            yield buf


def _format_tool_evidence_for_synthesis(
    tool_messages: list[dict[str, Any]],
    *,
    max_total_chars: int = 38_000,
) -> tuple[str, list[str]]:
    """
    Build structured, intact evidence blocks from completed tool outputs without
    slicing JSON payloads mid-object.
    Returns (formatted_evidence_markdown, list_of_inspected_file_paths).
    """
    overviews: list[str] = []
    trees: list[str] = []
    agent_reports: list[str] = []
    file_blocks: dict[str, str] = {}
    other_results: list[str] = []

    for msg in tool_messages:
        if msg.get("role") != "tool":
            continue
        tname = str(msg.get("name") or "")
        raw_content = str(msg.get("content") or "")
        try:
            data = json.loads(raw_content)
        except Exception:
            data = None

        if not isinstance(data, (dict, list)):
            other_results.append(f"### Tool `{tname}`\n{raw_content[:3000]}")
            continue

        if isinstance(data, dict) and data.get("error"):
            other_results.append(f"### Tool `{tname}` Error\n{data.get('error')}")
            continue

        if tname == "explore_repository_overview" and isinstance(data, dict):
            summary_obj = {
                k: data.get(k)
                for k in (
                    "repository",
                    "html_url",
                    "branch",
                    "head_sha",
                    "visibility",
                    "description",
                    "tech_stack",
                    "top_directories",
                    "root_files",
                    "entry_points",
                    "recent_commits",
                )
                if k in data
            }
            overviews.append(
                f"### Repository Overview\n```json\n{json.dumps(summary_obj, indent=2)[:4500]}\n```"
            )
            for mpath, mcontent in (data.get("manifests") or {}).items():
                if isinstance(mcontent, str) and mcontent.strip():
                    file_blocks[mpath] = f"#### File: `{mpath}`\n```\n{mcontent[:3500]}\n```"
        elif tname == "get_repository_tree" and isinstance(data, dict):
            paths = [
                e.get("path", "")
                for e in (data.get("entries") or [])
                if e.get("type") == "blob" and e.get("path")
            ]
            tree_lines = [f"- `{p}`" for p in paths[:250]]
            if len(paths) > 250:
                tree_lines.append(f"- ... and {len(paths) - 250} additional indexed files")
            trees.append(
                f"### Repository Files ({len(paths)} indexed blobs, ref `{data.get('ref')}`, sha `{data.get('sha')}`)\n"
                + "\n".join(tree_lines)
            )
        elif tname == "get_commit_history" and isinstance(data, list):
            commit_lines = []
            for c in data[:35]:
                if not isinstance(c, dict):
                    continue
                headline = str(c.get("message") or "").splitlines()[0]
                commit_lines.append(
                    f"- `{c.get('short_sha') or str(c.get('sha') or '')[:7]}` "
                    f"({c.get('date') or '?'}) **{c.get('author') or 'Unknown'}**: {headline}"
                )
            other_results.append(
                f"### Commit History ({len(data)} commits retrieved)\n" + "\n".join(commit_lines)
            )
        elif tname in {"get_commit_details", "compare_commits"} and isinstance(data, dict):
            other_results.append(
                f"### Tool `{tname}`\n```json\n{json.dumps(data, ensure_ascii=False, indent=2)[:6000]}\n```"
            )
        elif tname == "run_security_and_quality_agents" and isinstance(data, dict):
            agent_reports.append(
                "### Multi-Agent Security & Quality Scan Results\n"
                f"- Agents Executed: {data.get('agents_executed')}\n"
                f"- Files Analyzed: {data.get('files_analyzed')}\n"
                f"- Total Findings: {data.get('total_findings')}\n"
                f"```json\n{json.dumps(data.get('findings') or [], indent=2)[:10_000]}\n```"
            )
        elif tname == "fetch_file" and isinstance(data, dict) and data.get("path"):
            p = str(data["path"])
            if not data.get("blocked") and data.get("content"):
                clean_code = str(data["content"])
                file_blocks[p] = (
                    f"#### File: `{p}` (URL: {data.get('html_url', '')}, lines: {data.get('line_count', '?')})\n"
                    f"```\n{clean_code[:4500]}\n```"
                )
        elif tname == "fetch_files" and isinstance(data, dict):
            for fobj in data.get("files") or []:
                if isinstance(fobj, dict) and fobj.get("path") and fobj.get("content"):
                    p = str(fobj["path"])
                    file_blocks[p] = (
                        f"#### File: `{p}` (URL: {fobj.get('html_url', '')}, lines: {fobj.get('line_count', '?')})\n"
                        f"```\n{str(fobj['content'])[:4000]}\n```"
                    )
        else:
            other_results.append(
                f"### Tool `{tname}`\n{json.dumps(data, ensure_ascii=False, indent=2)[:3500]}"
            )

    sections: list[str] = []
    sections.extend(overviews)
    sections.extend(agent_reports)
    sections.extend(trees)

    # Prioritize auth/security/config/server/route files first when packing source excerpts
    priority_terms = (
        "auth",
        "middleware",
        "security",
        "server",
        "route",
        "controller",
        "config",
        "db",
        "package.json",
        "contact",
        "api",
    )
    sorted_paths = sorted(
        file_blocks.keys(),
        key=lambda p: (0 if any(t in p.lower() for t in priority_terms) else 1, p),
    )
    if sorted_paths:
        sections.append("### Retrieved Source & Configuration Files")
        for sp in sorted_paths:
            candidate = "\n\n".join(sections + [file_blocks[sp]])
            if len(candidate) > max_total_chars - 2500:
                break
            sections.append(file_blocks[sp])

    for extra in other_results:
        candidate = "\n\n".join(sections + [extra])
        if len(candidate) > max_total_chars:
            break
        sections.append(extra)

    return "\n\n".join(sections)[:max_total_chars], sorted_paths


def _synthesize_raw_tool_output(
    llm_client: Any,
    raw_content: str,
    user_prompt: str,
    repo_name: str,
    base_system_prompt: str,
) -> Iterator[dict[str, Any]]:
    """Synthesize raw tool output into high-quality engineering markdown."""
    synthesis_prompt = (
        f"You are Nexarion, an elite AI code architect.\n"
        f"The user asked: {user_prompt}\n"
        f"Repository: {repo_name}\n\n"
        f"Below is repository data retrieved from GitHub tools:\n"
        f"{raw_content[:20_000]}\n\n"
        f"Instructions:\n"
        f"1. Synthesize this data into a clear, professional, human-readable markdown response.\n"
        f"2. DO NOT output raw JSON dictionaries, tool schemas, or internal metadata.\n"
        f"3. Highlight key insights, file paths, code snippets, and line references where appropriate.\n"
        f"4. Format any code in properly syntax-highlighted markdown blocks.\n"
        f"Synthesize this verified data into a clear, human-readable Markdown report."
    )
    payload = [
        {"role": "system", "content": base_system_prompt},
        {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
        {"role": "user", "content": synthesis_prompt},
    ]
    stream_iter = _stream_with_thinking_pref(
        llm_client, payload, enable_thinking=False
    )
    stream_state: dict[str, bool] = {}
    for chunk in _filter_stream_tool_leakage(stream_iter, stream_state):
        if chunk:
            yield {"type": "token", "chunk": chunk}


def _match_repositories_to_prompt(
    prompt: str, repos: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """
    Match user prompt against accessible repositories with strict priority
    given to exact matches and discriminating keywords over generic shared tokens.
    """
    if not repos:
        return None, []
    if len(repos) == 1:
        return repos[0], []

    prompt_lower = prompt.lower()
    clean_prompt = re.sub(r"[^a-z0-9]+", "", prompt_lower)
    prompt_norm = re.sub(r"[^a-z0-9]+", " ", prompt_lower)
    tokens = {t for t in prompt_norm.split() if len(t) >= 2}

    scored: list[tuple[int, dict[str, Any]]] = []
    for r in repos:
        name = (r.get("name") or "").lower()
        full_name = (r.get("full_name") or "").lower()
        clean_name = re.sub(r"[^a-z0-9]+", "", name)
        clean_full = re.sub(r"[^a-z0-9]+", "", full_name)
        score = 0

        # 1. Exact full_name match (highest priority)
        if full_name:
            if full_name == prompt_lower.strip():
                score += 100_000
            elif full_name in prompt_lower:
                score += 50_000
            elif clean_full and clean_full in clean_prompt:
                score += 40_000

        # 2. Exact repo name match
        if name:
            if name == prompt_lower.strip():
                score += 80_000
            elif name in prompt_lower:
                score += 30_000
            elif clean_name and clean_name in clean_prompt:
                score += 25_000

        # 3. Dissect repository parts into distinctive vs generic
        name_parts = [p for p in re.split(r"[^a-z0-9]+", name) if len(p) >= 2]
        for part in name_parts:
            if part in tokens:
                if part not in GENERIC_REPO_TERMS:
                    score += 200  # Discriminating keyword (e.g. 'ecommerce', 'portfolio')
                else:
                    score += 10  # Common generic tech keyword (e.g. 'react', 'html', 'css')

        # 4. High-threshold fuzzy tolerance for typos on distinctive repo names (e.g. 'Thumbify' -> 'Thumblify')
        if score == 0 and clean_name and len(clean_name) >= 5:
            best_ratio = 0.0
            for tok in tokens:
                clean_tok = re.sub(r"[^a-z0-9]+", "", tok)
                if len(clean_tok) < 5 or clean_tok in GENERIC_REPO_TERMS:
                    continue
                ratio = SequenceMatcher(None, clean_name, clean_tok).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
            if best_ratio >= 0.80:
                score += int(1500 * best_ratio)

        if score > 0:
            scored.append((score, r))

    if not scored:
        return None, repos[:8]

    scored.sort(key=lambda item: -item[0])
    top_score = scored[0][0]

    # If top match is overwhelmingly decisive (exact slug or name matched, >= 10,000 pts)
    if top_score >= 10_000:
        return scored[0][1], []

    # If top candidate is decisively ahead of the runner-up
    if len(scored) > 1:
        runner_up_score = scored[1][0]
        if top_score >= runner_up_score * 1.5:
            return scored[0][1], []
    else:
        return scored[0][1], []

    # Ambiguous
    top_matches = [item[1] for item in scored if item[0] >= top_score * 0.8]
    return None, top_matches[:8]


class GitHubChatOrchestrator:
    """
    Orchestrates ChatGPT-style conversational GitHub assistance using
    LLM tool calling, RepositoryExplorer, and existing ReviewOrchestrator agents.
    Yields structured event dicts:
      - {"type": "status", "stage": str, "detail": str}
      - {"type": "repo_select", "candidates": list[dict], "message": str}
      - {"type": "token", "chunk": str}
      - {"type": "meta", "repository": str, "branch": str, "commit_sha": str | None}
    """

    def __init__(
        self,
        db: Session,
        user: UserRecord | None,
        conversation_id: str,
        llm_client: Any,
        base_system_prompt: str,
        *,
        chat_mode: ChatMode = "github",
        allowed_tools: frozenset[str] | None = None,
        persist_repo_context: bool = True,
        guard_decision: GitHubGuardDecision | None = None,
    ) -> None:
        self.db = db
        self.user = user
        self.conversation_id = conversation_id
        self.llm_client = llm_client
        self.base_system_prompt = base_system_prompt
        self.chat_mode: ChatMode = chat_mode
        self.allowed_tools = allowed_tools
        self.persist_repo_context = persist_repo_context
        self.guard_decision = guard_decision

    def _get_locked_repo_context(self) -> ConversationRepositoryContextRecord | None:
        try:
            ensure_github_tables()
            return (
                self.db.query(ConversationRepositoryContextRecord)
                .filter(
                    ConversationRepositoryContextRecord.conversation_id == self.conversation_id
                )
                .first()
            )
        except Exception as exc:
            logger.debug("Could not read conversation repo context: %s", exc)
            return None

    def _save_repo_context(
        self,
        *,
        full_name: str,
        repo_id: str | None = None,
        default_branch: str = "main",
        selected_branch: str | None = None,
        commit_sha: str | None = None,
    ) -> None:
        try:
            ensure_github_tables()
            ctx = (
                self.db.query(ConversationRepositoryContextRecord)
                .filter(
                    ConversationRepositoryContextRecord.conversation_id == self.conversation_id
                )
                .first()
            )
            if not ctx:
                ctx = ConversationRepositoryContextRecord(
                    conversation_id=self.conversation_id,
                    user_id=self.user.id if self.user else None,
                )
                self.db.add(ctx)
            ctx.repository_full_name = full_name
            if repo_id is not None:
                ctx.repository_id = str(repo_id)
            ctx.default_branch = default_branch or ctx.default_branch or "main"
            ctx.selected_branch = selected_branch or ctx.default_branch
            if commit_sha:
                ctx.last_inspected_commit = commit_sha
            self.db.commit()
        except Exception as exc:
            logger.warning("Failed persisting conversation repo context: %s", exc)
            self.db.rollback()

    def run_stream(
        self,
        *,
        prompt: str,
        history: list[dict[str, str]],
        explicit_repo: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        auth: ResolvedGitHubAuth = resolve_user_github_context(self.db, self.user)
        # Never inherit a prior locked repo context unless actively operating in GitHub mode
        locked_ctx = self._get_locked_repo_context() if self.chat_mode == "github" else None

        # Evaluate authoritative mode + intent + authorization guard
        guard = self.guard_decision
        if guard is None:
            from code_review.github.mode_router import ToolExecutionRouter

            known_repos = ToolExecutionRouter._collect_known_repo_names(self.db, self.user)
            classified_intent = IntentClassifier.classify(
                prompt,
                mode=self.chat_mode,
                explicit_repo=explicit_repo,
                has_locked_repo=bool(locked_ctx),
                known_repo_names=known_repos,
                history=history,
            )
            guard = GitHubToolGuard.authorize(
                db=self.db,
                user=self.user,
                mode=self.chat_mode,
                intent=classified_intent,
                prompt=prompt,
                explicit_repo=explicit_repo,
            )

        # 1. Non-GitHub intents (chitchat, educational GitHub questions, general coding, pasted code)
        # must respond normally without touching GitHub APIs or emitting GitHub status messages.
        if not guard.use_github_orchestrator:
            yield {
                "type": "status",
                **ProgressMessageManager.initial_normal_status(guard.intent),
            }
            chat_payload = [{"role": "system", "content": self.base_system_prompt}] + history[-8:]
            stream_iter = _stream_with_thinking_pref(
                self.llm_client, chat_payload, enable_thinking=False
            )
            for chunk in stream_iter:
                if chunk:
                    yield {"type": "token", "chunk": chunk}
            return

        from code_review.github.access_guard import GitHubAccessGuard, grant_scope

        prompt_repo_slug = explicit_repo or _extract_explicit_repo_slug(prompt)
        effective_allowed_tools = (
            self.allowed_tools if self.allowed_tools is not None else guard.allowed_tools
        )
        if guard.intent == UserIntent.GITHUB_REPO_INSPECTION:
            if is_repository_overview_intent(prompt):
                effective_allowed_tools = effective_allowed_tools.intersection(
                    {"get_user_repositories", "get_repository_details", "get_repository_tree", "fetch_file"}
                )
            elif (_OVERVIEW_REQUEST.search(prompt) or _NEGATED_AUDIT.search(prompt)) and not is_full_repo_inspection_intent(prompt):
                effective_allowed_tools = effective_allowed_tools - {"run_security_and_quality_agents"}
        turn_grant = GitHubAccessGuard.authorize_chat_turn(
            db=self.db,
            user=self.user,
            conversation_id=self.conversation_id,
            mode=self.chat_mode,
            intent=guard.intent.value,
            is_github_intent=guard.is_github_intent,
            allow_tools=guard.allow_github_tools,
            allowed_tools=effective_allowed_tools,
            explicit_repo=prompt_repo_slug,
            auth_connected=auth.connected,
            auth_status=auth.connection_status,
            operation="chat_github_orchestration",
            reason=guard.denial_reason or f"Chat turn ({self.chat_mode}/{guard.intent.value})",
        )

        # 2. If GitHub tools are blocked (e.g., user has not connected GitHub), emit clear auth guidance cleanly
        if not guard.allow_github_tools or turn_grant is None:
            if auth.connection_status in ("expired", "revoked"):
                msg = (
                    "Your GitHub authorization has expired or was revoked. "
                    "Please reconnect your GitHub account using the **Connect GitHub** button "
                    "above or in **Settings** so I can inspect your repositories."
                )
            elif not self.user:
                msg = (
                    "Please sign in and connect your GitHub account to inspect private or personal "
                    "repositories. You can also ask about a specific public repository URL "
                    "(for example, `https://github.com/owner/repo`)."
                )
            else:
                msg = (
                    "GitHub is not connected yet for your account. Click **Connect GitHub** "
                    "to authorize repository access, and I'll be able to inspect your code, "
                    "commits, pull requests, and issues directly in this chat."
                )
            yield {"type": "token", "chunk": msg}
            return

        should_persist_repo_context = self.persist_repo_context and guard.persist_repo_context

        # 3. Resolve GitHubService and active repository under explicit turn grant scope
        gh_service = GitHubService(
            auth.token,
            cache_scope=auth.cache_scope,
            access_grant=turn_grant,
            bound_user=self.user,
            db=self.db,
        )
        with grant_scope(turn_grant):
            yield from self._run_authorized_github_flow(
                gh_service=gh_service,
                auth=auth,
                guard=guard,
                locked_ctx=locked_ctx,
                prompt=prompt,
                history=history,
                prompt_repo_slug=prompt_repo_slug,
                effective_allowed_tools=effective_allowed_tools,
                should_persist_repo_context=should_persist_repo_context,
            )

    def _run_authorized_github_flow(
        self,
        *,
        gh_service: GitHubService,
        auth: ResolvedGitHubAuth,
        guard: GitHubGuardDecision,
        locked_ctx: ConversationRepositoryContextRecord | None,
        prompt: str,
        history: list[dict[str, str]],
        prompt_repo_slug: str | None,
        effective_allowed_tools: frozenset[str],
        should_persist_repo_context: bool,
    ) -> Iterator[dict[str, Any]]:
        active_repo_full: str | None = None
        active_branch: str | None = None
        description = ""

        yield {"type": "status", "stage": "connecting", "detail": "Connecting to GitHub..."}

        if prompt_repo_slug and "/" in prompt_repo_slug:
            owner_p, repo_p = prompt_repo_slug.split("/", 1)
            try:
                details = gh_service.get_repository_details(owner_p, repo_p)
                description = details.get("description") or ""
                active_repo_full = details.get("full_name") or prompt_repo_slug
                active_branch = details.get("default_branch") or "main"
                if locked_ctx and locked_ctx.repository_full_name == active_repo_full:
                    active_branch = locked_ctx.selected_branch or active_branch
                if should_persist_repo_context:
                    self._save_repo_context(
                        full_name=active_repo_full,
                        repo_id=str(details.get("id") or ""),
                        default_branch=details.get("default_branch") or "main",
                        selected_branch=active_branch,
                    )
            except (GitHubAuthError, httpx.HTTPStatusError):
                mark_connection_revoked_or_expired(self.db, self.user, "revoked")
                yield {
                    "type": "token",
                    "chunk": (
                        "Your GitHub authorization has expired or was revoked. "
                        "Please reconnect your GitHub account using the **Connect GitHub** button "
                        "above or in **Settings** so I can inspect your repositories."
                    ),
                }
                return
            except GitHubApiError as api_err:
                yield {
                    "type": "token",
                    "chunk": f"Could not access repository `{prompt_repo_slug}`: {api_err}",
                }
                return
            except Exception as unk_err:
                yield {
                    "type": "token",
                    "chunk": f"Could not access repository `{prompt_repo_slug}`: {unk_err}",
                }
                return
        elif auth.connected:
            yield {
                "type": "status",
                "stage": "discovering",
                "detail": "Discovering repositories...",
            }
            try:
                repos = gh_service.list_repositories(limit=100)
            except (GitHubAuthError, httpx.HTTPStatusError):
                mark_connection_revoked_or_expired(self.db, self.user, "revoked")
                yield {
                    "type": "token",
                    "chunk": (
                        "Your GitHub authorization has expired or was revoked. "
                        "Please reconnect your GitHub account using the **Connect GitHub** button "
                        "above or in **Settings** so I can inspect your repositories."
                    ),
                }
                return
            except GitHubApiError as api_err:
                yield {
                    "type": "token",
                    "chunk": f"Failed to discover your GitHub repositories: {api_err}",
                }
                return
            except Exception as unk_err:
                yield {
                    "type": "token",
                    "chunk": f"Failed to discover your GitHub repositories: {unk_err}",
                }
                return

            if not repos:
                yield {
                    "type": "token",
                    "chunk": (
                        "I connected to your GitHub account, but no repositories were accessible under "
                        "the current authorization. Please grant repository access in GitHub Settings."
                    ),
                }
                return

            is_listing_repos = guard.intent == UserIntent.GITHUB_REPO_LIST

            # Match repositories against the current prompt with priority over old conversation context
            matched_repo, ambiguous = (
                _match_repositories_to_prompt(prompt, repos)
                if not is_listing_repos
                else (None, [])
            )

            if matched_repo:
                active_repo_full = matched_repo["full_name"]
                description = matched_repo.get("description") or ""
                active_branch = matched_repo.get("default_branch") or "main"
                if should_persist_repo_context:
                    self._save_repo_context(
                        full_name=active_repo_full,
                        repo_id=str(matched_repo.get("id") or ""),
                        default_branch=active_branch,
                        selected_branch=active_branch,
                    )
            elif locked_ctx and locked_ctx.repository_full_name and not is_listing_repos:
                # Prompt did not name another repo, maintain active conversation context
                active_repo_full = locked_ctx.repository_full_name
                active_branch = locked_ctx.selected_branch or locked_ctx.default_branch
            elif ambiguous and not is_listing_repos:
                yield {
                    "type": "repo_select",
                    "candidates": ambiguous,
                    "message": "Which repository should I open?",
                }
                yield {"type": "token", "chunk": "Which repository should I open?"}
                return

        # 4. Check for Dedicated Full Repository Inspection Intent
        default_owner, default_repo = (
            active_repo_full.split("/", 1)
            if active_repo_full and "/" in active_repo_full
            else (None, None)
        )

        if guard.intent == UserIntent.GITHUB_REPO_INSPECTION and is_repository_overview_intent(prompt):
            if not default_owner or not default_repo:
                yield {"type": "token", "chunk": "Select a repository or paste its GitHub URL for a quick tour."}
                return
            if "get_repository_tree" not in effective_allowed_tools:
                yield {"type": "token", "chunk": "I need read access to the repository tree to show its structure."}
                return
            branch = active_branch or "main"
            yield {"type": "meta", "repository": active_repo_full, "branch": branch, "commit_sha": None}
            yield {"type": "status", "stage": "exploring", "detail": "Finding the main folders and entry points…"}
            try:
                for chunk in stream_repository_tour(
                    gh_service, default_owner, default_repo, branch,
                    description=description,
                    allow_manifest="fetch_file" in effective_allowed_tools,
                ):
                    yield {"type": "token", "chunk": chunk}
            except GitHubApiError:
                yield {"type": "token", "chunk": "I couldn’t open this branch. Check GitHub access and try again."}
            return

        full_inspection_required_tools = {
            "explore_repository_overview",
            "get_repository_tree",
            "run_security_and_quality_agents",
        }
        if (
            is_full_repo_inspection_intent(prompt)
            and guard.intent == UserIntent.GITHUB_REPO_INSPECTION
            and full_inspection_required_tools.issubset(effective_allowed_tools)
            and default_owner
            and default_repo
        ):
            yield from self._run_full_repository_inspection(
                gh_service=gh_service,
                owner=default_owner,
                repo=default_repo,
                branch=active_branch or "main",
                user_prompt=prompt,
                persist_repo_context=should_persist_repo_context,
            )
            return

        # 5. Run LLM-driven Tool Orchestration Loop for interactive queries
        progress_queue: list[tuple[str, str]] = []

        def on_tool_progress(stage: str, detail: str) -> None:
            progress_queue.append((stage, detail))

        registry = GitHubToolRegistry(
            gh_service,
            default_owner=default_owner,
            default_repo=default_repo,
            default_ref=active_branch,
            allowed_tools=effective_allowed_tools,
            progress_callback=on_tool_progress,
        )
        scoped_tool_definitions = [
            td
            for td in GITHUB_TOOL_DEFINITIONS
            if td.get("function", {}).get("name") in effective_allowed_tools
        ]

        repo_context_note = (
            f"ACTIVE REPOSITORY CONTEXT:\n"
            f"- Repository: {active_repo_full}\n"
            f"- Branch: {active_branch or 'main'}\n"
            if active_repo_full
            else "NO SPECIFIC REPOSITORY LOCKED YET. Use `get_user_repositories` or `search_repositories` if needed.\n"
        )

        clean_base_prompt = _strip_poisoned_memory_from_prompt(self.base_system_prompt)
        gh_system_prompt = (
            f"{clean_base_prompt}\n\n"
            "=== GITHUB INTEGRATION MODE (READ-ONLY TOOL ORCHESTRATION) ===\n"
            f"{repo_context_note}"
            "INSTRUCTIONS:\n"
            "1. Use the provided GitHub tools to fetch real evidence from the repository before answering.\n"
            "2. For architecture or structure queries, inspect directory layout and key entry points.\n"
            "3. For security audits or bug inspections, run security and quality analyzers on relevant source files.\n"
            "4. NEVER invent file paths, line numbers, commit SHAs, or code not present in tool outputs.\n"
            "5. In your final response, provide a clean, human-readable markdown response with file paths and clickable GitHub links (`https://github.com/owner/repo/blob/branch/path#Lline`).\n"
            "6. NEVER output raw JSON dictionaries, API payloads, or internal tool schemas.\n"
            "REGISTERED TOOLS WORKFLOW:\n"
            "1. Use ONLY the registered function tools provided via the tool-calling API (e.g. `explore_repository_overview`, `get_repository_tree`, `fetch_files`, `fetch_file`, `get_commit_history`, `get_commit_details`, `compare_commits`, `run_security_and_quality_agents`). Never invent tool names such as `github_get_file_content`.\n"
            "2. Start by checking the repository structure (`explore_repository_overview` or `get_repository_tree`) so you have real non-empty file paths.\n"
            '3. NEVER call `fetch_file` with an empty path (`""`). Use `fetch_files` (concurrently fetches up to 10 paths in one call) to inspect key source/config files (auth, routes, controllers, middleware, DB, server entry points, manifests).\n'
            '4. For security audits or code quality checks, pass key file paths to `run_security_and_quality_agents` with `agents=["security"]` (supports Python, JS, JSX, TS, TSX, HTML, and manifests) in addition to reviewing fetched file contents.\n'
            "5. Once sufficient files and findings are collected (usually 2–4 tool rounds), stop calling tools and write your final grounded Markdown report.\n"
            '6. NEVER output raw JSON tool calls (`{"tool": ...}`), tool schemas, or unverified file paths/line numbers.\n'
        )

        sanitized_history = [
            {"role": m["role"], "content": m["content"]}
            for m in history[-8:]
            if not (
                m.get("role") == "assistant" and is_raw_tool_leakage(str(m.get("content", "")))
            )
        ]
        if not sanitized_history and history:
            sanitized_history = [{"role": "user", "content": prompt}]
        tool_messages: list[dict[str, Any]] = [
            {"role": "system", "content": gh_system_prompt}
        ] + sanitized_history

        final_content = ""
        used_tools = False
        text_tool_retried = False

        for _round in range(MAX_TOOL_ROUNDS):
            if _round == 0 and scoped_tool_definitions:
                yield {
                    "type": "status",
                    **ProgressMessageManager.initial_github_planning_status(guard.intent),
                }

            if hasattr(self.llm_client, "chat_with_tools") and scoped_tool_definitions:
                try:
                    resp = self.llm_client.chat_with_tools(
                        tool_messages,
                        tools=scoped_tool_definitions,
                    )
                except Exception as tool_call_err:
                    logger.warning(
                        "Native tool calling failed (%s); falling back to direct chat",
                        tool_call_err,
                    )
                    text = self.llm_client.chat(tool_messages, json_format=False)
                    resp = {"content": text, "tool_calls": []}
            else:
                text = self.llm_client.chat(tool_messages, json_format=False)
                resp = {"content": text, "tool_calls": []}

            tool_calls = resp.get("tool_calls") or []
            if not tool_calls:
                final_content = (resp.get("content") or "").strip()
                candidate_text = (resp.get("content") or "").strip()
                if candidate_text and is_raw_tool_leakage(candidate_text):
                    logger.warning(
                        "Intercepted unexecuted plaintext tool-call/raw payload at round %d (used_tools=%s).",
                        _round,
                        used_tools,
                    )
                    if not used_tools and not text_tool_retried:
                        # Do NOT execute untrusted text as tool calls; ask the model to invoke registered function tools properly
                        text_tool_retried = True
                        tool_messages.append(
                            {
                                "role": "assistant",
                                "content": "I will invoke the registered GitHub tools via function calling.",
                            }
                        )
                        tool_messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "You emitted JSON text instead of invoking the native tool-calling API. "
                                    "Never write JSON tool calls in assistant text. Use the registered function tools "
                                    "(start with `explore_repository_overview` or `get_repository_tree`, then `fetch_files` and `run_security_and_quality_agents`)."
                                ),
                            }
                        )
                        continue
                    # Otherwise discard leaked text so synthesis handles grounded output cleanly
                    final_content = ""
                    break

                final_content = candidate_text
                break

            used_tools = True
            assistant_turn: dict[str, Any] = {
                "role": "assistant",
                "content": "",
            }
            if resp.get("raw_tool_calls"):
                assistant_turn["tool_calls"] = resp["raw_tool_calls"]
            else:
                assistant_turn["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": (
                                tc["arguments"]
                                if isinstance(tc["arguments"], str)
                                else json.dumps(tc["arguments"])
                            ),
                        },
                    }
                    for tc in tool_calls
                ]
            tool_messages.append(assistant_turn)

            # Execute tool calls (concurrently with bounded workers when multiple independent calls returned)
            progress_queue.clear()
            if len(tool_calls) > 1:
                tool_outputs: list[str] = [""] * len(tool_calls)
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(4, len(tool_calls))
                ) as pool:
                    fut_idx = {
                        pool.submit(
                            registry.execute,
                            tc["name"],
                            tc.get("arguments"),
                        ): idx
                        for idx, tc in enumerate(tool_calls)
                    }
                    for fut in concurrent.futures.as_completed(fut_idx):
                        idx = fut_idx[fut]
                        try:
                            tool_outputs[idx] = fut.result()
                        except Exception as exc:
                            tool_outputs[idx] = json.dumps({"error": str(exc)})
                for stg, dtl in progress_queue:
                    yield {"type": "status", "stage": stg, "detail": dtl}
                for tc, tool_output in zip(tool_calls, tool_outputs, strict=True):
                    tool_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "name": tc["name"],
                            "content": tool_output,
                        }
                    )
            else:
                tc = tool_calls[0]
                tool_name = tc["name"]
                tool_args = tc.get("arguments")
                tool_output = registry.execute(tool_name, tool_args)
                for stg, dtl in progress_queue:
                    yield {"type": "status", "stage": stg, "detail": dtl}

                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": tool_name,
                        "content": tool_output,
                    }
                )

        if active_repo_full and registry.last_commit_sha:
            self._save_repo_context(
                full_name=active_repo_full,
                default_branch=active_branch or "main",
                selected_branch=active_branch or "main",
                commit_sha=registry.last_commit_sha,
            )

        if active_repo_full:
            yield {
                "type": "meta",
                "repository": active_repo_full,
                "branch": active_branch or "main",
                "commit_sha": registry.last_commit_sha,
            }

        # Stream the final answer — guard against any raw tool output leakage
        if final_content:
            if is_raw_tool_leakage(final_content):
                yield {
                    "type": "status",
                    "stage": "finalizing",
                    "detail": "Formatting repository response...",
                }
                yield from _synthesize_raw_tool_output(
                    self.llm_client,
                    final_content,
                    prompt,
                    active_repo_full or "",
                    clean_base_prompt,
                )
            else:
                words = re.findall(r"\S+\s*", final_content)
                for idx in range(0, len(words), 4):
                    yield {"type": "token", "chunk": "".join(words[idx : idx + 4])}
        elif used_tools:
            yield from self._synthesize_after_tools(
                tool_messages=tool_messages,
                user_prompt=prompt,
                active_repo_full=active_repo_full or "",
                active_branch=active_branch or "main",
                discovered_files=sorted(registry.discovered_files),
                retrieved_files=sorted(registry.retrieved_files),
                inspected_files=sorted(registry.inspected_files),
                analysed_files=sorted(registry.analysed_files),
            )
        else:
            yield {
                "type": "token",
                "chunk": (
                    "I could not execute repository analysis tools for this request because the model "
                    "did not issue valid tool calls. Please retry or check your repository selection."
                ),
            }

    def _synthesize_after_tools(
        self,
        *,
        tool_messages: list[dict[str, Any]],
        user_prompt: str,
        active_repo_full: str,
        active_branch: str,
        inspected_files: list[str],
        discovered_files: list[str] | None = None,
        retrieved_files: list[str] | None = None,
        analysed_files: list[str] | None = None,
    ) -> Iterator[dict[str, Any]]:
        yield {
            "type": "status",
            "stage": "finalizing",
            "detail": "Synthesizing grounded repository analysis...",
        }

        evidence_block, packed_paths = _format_tool_evidence_for_synthesis(tool_messages)
        retrieved_set = sorted(set(retrieved_files or []) | set(packed_paths))
        inspected_set = sorted(set(inspected_files) | set(packed_paths))
        analysed_set = sorted(set(analysed_files or []))
        discovered_count = len(set(discovered_files or []) | set(inspected_set))

        is_security_req = any(
            kw in user_prompt.lower()
            for kw in ("security", "vulnerabilit", "audit", "xss", "injection", "secret", "auth")
        )
        if is_security_req and not inspected_set and "Multi-Agent Security" not in evidence_block:
            yield {
                "type": "token",
                "chunk": (
                    f"Unable to complete a security review of `{active_repo_full or 'repository'}` because "
                    "no source or configuration files could be retrieved from GitHub. "
                    "Verify repository access and permissions, then retry."
                ),
            }
            return

        synth_user_msg = (
            f"USER REQUEST: {user_prompt}\n"
            f"REPOSITORY: {active_repo_full or 'Unknown'} (branch `{active_branch}`)\n"
            f"STAGE METRICS: DISCOVERED={discovered_count}, RETRIEVED={len(retrieved_set)}, "
            f"INSPECTED={len(inspected_set)}, ANALYSED={len(analysed_set)}\n"
            f"RETRIEVED & INSPECTED FILES ({len(inspected_set)}): {', '.join(inspected_set[:40])}\n"
            f"STATICALLY ANALYSED FILES ({len(analysed_set)}): {', '.join(analysed_set[:40]) or 'None (tool inspection only)'}\n\n"
            f"VERIFIED TOOL RESULTS:\n{evidence_block}\n\n"
            "Write a clear, well-structured Markdown report answering the user's request strictly from the verified evidence above. "
            "Never confuse DISCOVERED, RETRIEVED, INSPECTED, and ANALYSED counts. "
            "Include severity, exact file paths, line numbers, code evidence, and remediation recommendations where findings exist. "
            "Do NOT output any raw JSON tool-call objects or request additional tools."
        )
        synth_payload = [
            {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
            {"role": "user", "content": synth_user_msg},
        ]

        stream_iter = _stream_with_thinking_pref(
            self.llm_client, synth_payload, enable_thinking=False
        )
        stream_state: dict[str, bool] = {}
        for chunk in _filter_stream_tool_leakage(stream_iter, stream_state):
            if chunk:
                yield {"type": "token", "chunk": chunk}

        if not stream_state.get("emitted"):
            # Safe fallback if stream yielded only filtered/leaked tool blocks
            fallback_text = (
                f"### Repository Analysis: `{active_repo_full}` (`{active_branch}`)\n\n"
                f"Discovered **{discovered_count}** | Retrieved **{len(retrieved_set)}** | "
                f"Inspected **{len(inspected_set)}** | Analysed **{len(analysed_set)}**: "
                + ", ".join(f"`{p}`" for p in inspected_set[:20])
                + ".\n\nPlease retry if you need a fuller breakdown."
            )
            yield {"type": "token", "chunk": fallback_text}

    def _run_full_repository_inspection(
        self,
        gh_service: GitHubService,
        owner: str,
        repo: str,
        branch: str,
        user_prompt: str,
        persist_repo_context: bool = True,
    ) -> Iterator[dict[str, Any]]:
        import contextvars
        import queue
        import threading

        from code_review.github.multi_agent_inspector import MultiAgentRepositoryInspector

        repo_full = f"{owner}/{repo}"
        explorer = RepositoryExplorer(gh_service)
        inspector = MultiAgentRepositoryInspector(
            explorer,
            cache_scope=getattr(gh_service, "cache_scope", None),
        )

        event_q: queue.Queue[dict[str, Any]] = queue.Queue()
        holder: dict[str, Any] = {}

        def on_progress(stage: str, detail: str) -> None:
            event_q.put({"type": "status", "stage": stage, "detail": detail})

        def _worker() -> None:
            try:
                holder["result"] = inspector.inspect_repository(
                    owner,
                    repo,
                    ref=branch,
                    prompt=user_prompt,
                    max_files=36,
                    progress_cb=on_progress,
                )
            except Exception as exc:
                holder["error"] = exc
            finally:
                event_q.put({"type": "_done"})

        thread = threading.Thread(
            target=contextvars.copy_context().run,
            args=(_worker,),
            daemon=True,
        )
        thread.start()

        while True:
            ev = event_q.get()
            if ev.get("type") == "_done":
                break
            yield ev
        thread.join(timeout=2.0)

        if holder.get("error"):
            err = holder["error"]
            logger.warning("Full repository inspection failed for %s: %s", repo_full, err)
            yield {
                "type": "token",
                "chunk": (
                    f"Unable to complete full inspection of `{repo_full}` (`{branch}`): {err}. "
                    "Verify GitHub access permissions and retry."
                ),
            }
            return

        result = holder["result"]
        overview = result.get("overview") or {}
        coverage = result.get("coverage") or {}
        metrics = coverage.get("metrics") or {}
        head_sha = result.get("head_sha")
        active_branch = result.get("branch") or branch
        tech_stack = overview.get("tech_stack", [])
        tech_stack_detailed = overview.get("tech_stack_detailed", {})
        entry_points = overview.get("entry_points", [])
        top_dirs = overview.get("top_directories", [])
        top_dir_counts = overview.get("top_directory_counts", {})
        root_files = overview.get("root_files", [])
        retrieved_sources: dict[str, str] = result.get("retrieved_sources") or {}
        agent_reports = result.get("agent_reports") or {}
        verified_findings = result.get("findings") or []
        coverage_markdown = result.get("coverage_markdown") or ""

        if head_sha and persist_repo_context:
            self._save_repo_context(
                full_name=repo_full,
                default_branch=active_branch,
                selected_branch=active_branch,
                commit_sha=head_sha,
            )

        yield {
            "type": "meta",
            "repository": repo_full,
            "branch": active_branch,
            "commit_sha": head_sha,
            "coverage_status": coverage.get("status"),
            "inspection_status": coverage.get("inspection_status"),
            "metrics": {
                "discovered": metrics.get("total_discovered", 0),
                "retrieved": metrics.get("total_retrieved", 0),
                "inspected": metrics.get("total_inspected", 0),
                "analysed": metrics.get("total_analysed", 0),
                "failed": metrics.get("total_failed", 0),
            },
        }

        # Pack stratified source & documentation excerpts within budget across ALL detected layers.
        excerpt_parts: list[str] = []
        used_chars = 0
        budget_chars = 36_000
        # Prioritize non-skill files first across README/backend/AI-ML/API/DB/frontend/infra/tests
        ordered_sources = sorted(
            retrieved_sources.keys(),
            key=lambda p: (
                1 if p.lower().startswith((".agents/", ".agent/")) else 0,
                0 if "readme" in p.lower() else 1,
                0 if any(tok in p.lower() for tok in ("backend/", "server/", "api/", "app/", "rag")) else 1,
                p,
            ),
        )
        for sp in ordered_sources:
            snippet = retrieved_sources[sp][:2400]
            block = f"#### `{sp}`\n```\n{snippet}\n```"
            if used_chars + len(block) > budget_chars:
                continue
            excerpt_parts.append(block)
            used_chars += len(block)

        synthesis_prompt = (
            f"You are Nexarion, an elite AI Software Architect and Staff-Level Systems Engineer.\n"
            f"Generate a comprehensive, authoritative inspection report for repository `{repo_full}` based strictly on the verified factual evidence below.\n\n"
            f"USER REQUEST: {user_prompt}\n\n"
            f"VERIFIED REPOSITORY METADATA:\n"
            f"- Repository: {repo_full}\n"
            f"- HTML URL: {overview.get('html_url') or f'https://github.com/{repo_full}'}\n"
            f"- Default/Active Branch: {active_branch}\n"
            f"- Head Commit SHA: {head_sha or 'N/A'}\n"
            f"- Visibility: {overview.get('visibility', 'public')}\n"
            f"- Description: {overview.get('description') or 'No description provided'}\n"
            f"- Coverage Status: {coverage.get('status', 'UNKNOWN')} ({coverage.get('inspection_status', '')})\n"
            f"- Verification Metrics: DISCOVERED={metrics.get('total_discovered', 0)}, "
            f"RETRIEVED={metrics.get('total_retrieved', 0)}, "
            f"INSPECTED={metrics.get('total_inspected', 0)}, "
            f"ANALYSED={metrics.get('total_analysed', 0)}, "
            f"FAILED={metrics.get('total_failed', 0)}\n"
            f"- Top-Level Directories (with file counts): {json.dumps(top_dir_counts)}\n"
            f"- Root Files: {', '.join(root_files[:40])}\n"
            f"- Detected Architectural Layers: {', '.join(overview.get('detected_layers', []))}\n"
            f"- Application Roots: {json.dumps(agent_reports.get('architecture', {}).get('application_roots', []), indent=2)}\n"
            f"- Key Entry Points: {', '.join(entry_points[:15])}\n"
            f"- Categorized Technology Stack (with file evidence): {json.dumps(tech_stack_detailed or tech_stack, indent=2)}\n\n"
            f"ARCHITECTURE & DOCUMENTATION DISCOVERY:\n"
            f"{json.dumps(agent_reports, indent=2)}\n\n"
            f"RETRIEVED SOURCE, CONFIG, INFRA & README EXCERPTS ({len(excerpt_parts)} files):\n"
            + "\n\n".join(excerpt_parts)
            + "\n\n"
            f"EVIDENCE-VALIDATED MULTI-AGENT FINDINGS ({len(verified_findings)} verified findings):\n"
            f"{json.dumps(verified_findings[:40], indent=2)}\n\n"
            f"MANDATORY COVERAGE TABLE (include accurately in your report):\n"
            f"{coverage_markdown}\n\n"
            f"MANDATORY REPORT STRUCTURE:\n"
            f"Format your response in clear, publication-grade GitHub Flavored Markdown:\n\n"
            f"# Repository Inspection: {repo_full}\n\n"
            f"## A. Repository Overview\n"
            f"Present repository name, active branch, commit SHA ({head_sha or 'N/A'}), root files, top-level directories, and overall purpose.\n\n"
            f"## B. Project Architecture\n"
            f"Cover ALL detected layers proportionally (Backend, AI/ML/RAG pipeline, API routes, Database/vector store, Frontend, Infrastructure/Deployment/CI, Tests, Documentation). Never claim a layer does not exist if files are listed above.\n\n"
            f"## C. Technology Stack\n"
            f"Break down Frontend, Backend, AI & Data, Infrastructure, and Testing citing concrete manifest/source files.\n\n"
            f"## D. Key Findings & Code Review\n"
            f"Distinguish clearly between Confirmed vulnerabilities, Potential vulnerabilities, Unsafe coding patterns, Informational observations, and Performance/Quality notes. Include exact file paths, line numbers, code evidence, and clickable GitHub links (`https://github.com/{owner}/{repo}/blob/{active_branch}/path#Lline`).\n\n"
            f"## E. Overall Assessment\n"
            f"Provide a candid engineering assessment of architecture quality, reliability, and production readiness.\n\n"
            f"## F. Recommended Next Steps\n"
            f"Provide a prioritized remediation roadmap (Immediate Fixes / Short-term Improvements / Long-term Architectural Goals).\n\n"
            f"## G. Verification Coverage & Metrics\n"
            f"Include the verified table above showing exact DISCOVERED, RETRIEVED, INSPECTED, and ANALYSED counts plus any failed or excluded paths and overall status (`{coverage.get('status')}`).\n\n"
            f"STRICT RULES:\n"
            f"- NEVER output raw JSON tool calls or internal dictionaries.\n"
            f"- NEVER claim files not listed in RETRIEVED/INSPECTED/ANALYSED were read.\n"
            f"- NEVER downgrade or misrepresent a `PARTIAL` inspection as `COMPLETE`."
        )

        payload = [
            {"role": "system", "content": self.base_system_prompt},
            {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
            {"role": "user", "content": synthesis_prompt},
        ]

        stream_iter = _stream_with_thinking_pref(
            self.llm_client, payload, enable_thinking=False
        )
        stream_state: dict[str, bool] = {}
        full_output: list[str] = []
        for chunk in _filter_stream_tool_leakage(stream_iter, stream_state):
            if chunk:
                full_output.append(chunk)
                yield {"type": "token", "chunk": chunk}

        combined_text = "".join(full_output)
        if not stream_state.get("emitted"):
            fallback_summary = (
                f"# Repository Inspection: `{repo_full}` (`{active_branch}`)\n\n"
                f"- **Head Commit:** `{head_sha or 'N/A'}`\n"
                f"- **Top-Level Directories:** {', '.join(f'`{d}`' for d in top_dirs[:15])}\n"
                f"- **Root Files:** {', '.join(f'`{f}`' for f in root_files[:15])}\n"
                f"- **Tech Stack:** {', '.join(tech_stack) or 'General'}\n"
                f"- **Verified Findings:** {len(verified_findings)}\n\n"
                f"{coverage_markdown}"
            )
            yield {"type": "token", "chunk": fallback_summary}
        elif coverage_markdown and "Inspection Coverage Verification" not in combined_text:
            # Ensure mandatory coverage verification table is always present even if LLM omitted it.
            yield {"type": "token", "chunk": f"\n\n---\n\n{coverage_markdown}"}
