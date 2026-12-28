from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from code_review.llm.factory import LLMClientProtocol, get_llm_client
from code_review.llm.nemotron_client import NemotronClient
from code_review.parsers.diff_parser import DiffFile, DiffLine, LineType, parse_diff

logger = logging.getLogger(__name__)

VALID_VERIFICATION_STATUSES = (
    "unreviewed",
    "true_positive",
    "false_positive",
    "duplicate",
)

VALID_AI_VERDICTS = (
    "likely_real",
    "needs_check",
    "likely_false_positive",
)

_STATIC_RULE_AGENTS = frozenset({"ast", "ruff", "bandit"})

_SEVERITY_ORDER = {
    "CRITICAL": 3,
    "ERROR": 2,
    "WARNING": 1,
    "INFO": 0,
}

_DIFF_STATUS_ORDER = {
    "in_diff_added": 3,
    "in_diff_context": 2,
    "near_diff": 1,
    "unknown": 0,
    "off_diff": 0,
}

_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "this",
        "that",
        "from",
        "into",
        "your",
        "should",
        "could",
        "would",
        "have",
        "has",
        "had",
        "not",
        "are",
        "was",
        "were",
        "use",
        "using",
        "used",
        "line",
        "lines",
        "file",
        "code",
        "issue",
        "issues",
        "potential",
        "possible",
        "missing",
        "check",
        "value",
        "values",
        "error",
        "warning",
        "review",
        "consider",
        "avoid",
        "ensure",
        "add",
        "remove",
        "fix",
        "may",
        "can",
        "will",
        "when",
        "where",
        "which",
        "there",
        "their",
        "than",
        "then",
        "also",
        "does",
        "without",
        "before",
        "after",
    }
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{3,}")
_MISSING_PKG_PATTERNS = (
    re.compile(
        r"""requires\s+(?:the\s+)?[`'"]?(@?[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)?)[`'"]?\s+(?:package|dependency|module|library)""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""missing\s+(?:package|dependency|module)\s+[`'"]?(@?[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)?)[`'"]?""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""[`'"]?(@?[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)?)[`'"]?\s+is\s+not\s+(?:installed|listed\s+in\s+(?:package\.json|requirements))""",
        re.IGNORECASE,
    ),
)
_MANIFEST_NAMES = frozenset(
    {
        "package.json",
        "requirements.txt",
        "requirements-dev.txt",
        "pyproject.toml",
    }
)
_MAX_SNIPPET_CHARS = 420
_MAX_CONTEXT_SNIPPET_CHARS = 1100
_MAX_MANIFEST_CHARS = 1400
_CRITIC_BATCH_SIZE = 10


def _norm_path(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if cleaned.startswith(("a/", "b/")):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/").lower()


def _normalize_verification_status(raw: str | None) -> str:
    val = (raw or "unreviewed").strip().lower()
    if val in VALID_VERIFICATION_STATUSES:
        return val
    return "unreviewed"


def _normalize_ai_verdict(raw: str | None) -> str | None:
    if not raw:
        return None
    val = str(raw).strip().lower()
    if val in VALID_AI_VERDICTS:
        return val
    aliases = {
        "real": "likely_real",
        "true": "likely_real",
        "true_positive": "likely_real",
        "confirmed": "likely_real",
        "false": "likely_false_positive",
        "false_positive": "likely_false_positive",
        "invalid": "likely_false_positive",
        "uncertain": "needs_check",
        "needs_review": "needs_check",
        "inconclusive": "needs_check",
    }
    return aliases.get(val)


def _topic_tokens(text: str) -> set[str]:
    return {
        tok.lower()
        for tok in _TOKEN_RE.findall(text or "")
        if tok.lower() not in _STOPWORDS
    }


def _extract_attr(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


@dataclass
class _IndexedDiffFile:
    norm_path: str
    lines_by_target: dict[int, tuple[DiffLine, list[DiffLine], int]]
    all_target_text: str


def _build_diff_index(
    diff_content: str | None,
) -> tuple[dict[str, _IndexedDiffFile], dict[str, list[str]], dict[str, str]]:
    if not diff_content or not diff_content.strip():
        return {}, {}, {}

    parsed_files: list[DiffFile] = parse_diff(diff_content)
    by_path: dict[str, _IndexedDiffFile] = {}
    by_basename: dict[str, list[str]] = {}
    manifest_texts: dict[str, str] = {}

    for df in parsed_files:
        norm = _norm_path(df.path)
        if not norm:
            continue
        lines_by_target: dict[int, tuple[DiffLine, list[DiffLine], int]] = {}
        active_lines: list[str] = []
        for hunk in df.hunks:
            hunk_lines = list(hunk.lines)
            for idx, ln in enumerate(hunk_lines):
                if ln.target_line is None:
                    continue
                active_lines.append(ln.content)
                existing = lines_by_target.get(ln.target_line)
                if existing is None or (
                    existing[0].line_type != LineType.ADDED
                    and ln.line_type == LineType.ADDED
                ):
                    lines_by_target[ln.target_line] = (ln, hunk_lines, idx)

        joined_text = "\n".join(active_lines)
        by_path[norm] = _IndexedDiffFile(
            norm_path=norm,
            lines_by_target=lines_by_target,
            all_target_text=joined_text,
        )
        base = norm.rsplit("/", 1)[-1]
        by_basename.setdefault(base, []).append(norm)
        if base in _MANIFEST_NAMES:
            manifest_texts[norm] = joined_text

    return by_path, by_basename, manifest_texts


def _resolve_diff_file(
    raw_path: str,
    by_path: dict[str, _IndexedDiffFile],
    by_basename: dict[str, list[str]],
) -> _IndexedDiffFile | None:
    norm = _norm_path(raw_path)
    if not norm:
        return None
    if norm in by_path:
        return by_path[norm]

    suffix_matches = [
        p for p in by_path if p.endswith(f"/{norm}") or norm.endswith(f"/{p}")
    ]
    if len(suffix_matches) == 1:
        return by_path[suffix_matches[0]]

    base = norm.rsplit("/", 1)[-1]
    base_matches = by_basename.get(base, [])
    if len(base_matches) == 1:
        return by_path[base_matches[0]]

    return None


def _format_snippet(
    hunk_lines: list[DiffLine],
    center_idx: int,
    *,
    radius: int = 1,
    max_chars: int = _MAX_SNIPPET_CHARS,
) -> str | None:
    if not hunk_lines:
        return None
    start = max(0, center_idx - radius)
    end = min(len(hunk_lines), center_idx + radius + 1)
    formatted: list[str] = []
    for ln in hunk_lines[start:end]:
        prefix = (
            "+"
            if ln.line_type == LineType.ADDED
            else "-"
            if ln.line_type == LineType.REMOVED
            else " "
        )
        line_no = ln.target_line if ln.target_line is not None else ln.source_line
        no_str = f"{line_no:>4}" if line_no is not None else "    "
        formatted.append(f"{no_str} | {prefix} {ln.content}")
    snippet = "\n".join(formatted).strip("\n")
    if len(snippet) > max_chars:
        snippet = snippet[: max_chars - 3].rstrip() + "..."
    return snippet or None


def _check_diff_grounding(
    file_path: str,
    line_start: int,
    has_diff: bool,
    by_path: dict[str, _IndexedDiffFile],
    by_basename: dict[str, list[str]],
    *,
    snippet_radius: int = 1,
    max_snippet_chars: int = _MAX_SNIPPET_CHARS,
) -> tuple[str, str | None, str]:
    resolved_key = _norm_path(file_path)
    if not has_diff:
        return "unknown", None, resolved_key

    idx_file = _resolve_diff_file(file_path, by_path, by_basename)
    if idx_file is None:
        return "off_diff", None, resolved_key

    resolved_key = idx_file.norm_path
    exact = idx_file.lines_by_target.get(line_start)
    if exact is not None:
        ln, hunk_lines, center_idx = exact
        status = (
            "in_diff_added"
            if ln.line_type == LineType.ADDED
            else "in_diff_context"
        )
        return (
            status,
            _format_snippet(
                hunk_lines, center_idx, radius=snippet_radius, max_chars=max_snippet_chars
            ),
            resolved_key,
        )

    nearest_line: int | None = None
    nearest_dist = 4
    for target_no in idx_file.lines_by_target:
        dist = abs(target_no - line_start)
        if dist < nearest_dist:
            nearest_dist = dist
            nearest_line = target_no

    if nearest_line is not None:
        _, hunk_lines, center_idx = idx_file.lines_by_target[nearest_line]
        return (
            "near_diff",
            _format_snippet(
                hunk_lines, center_idx, radius=snippet_radius, max_chars=max_snippet_chars
            ),
            resolved_key,
        )

    return "off_diff", None, resolved_key


def _extract_claimed_missing_package(text: str) -> str | None:
    for pattern in _MISSING_PKG_PATTERNS:
        m = pattern.search(text or "")
        if m:
            pkg = m.group(1).strip().strip("`'\".,:;()")
            if len(pkg) >= 2 and pkg.lower() not in {"this", "that", "the", "a", "an"}:
                return pkg
    return None


def _check_dependency_in_manifests(
    title: str,
    description: str,
    manifest_texts: dict[str, str],
) -> tuple[str | None, str | None]:
    """
    Deterministic Layer-1 cross-file check: if a finding claims a package is missing
    and a manifest file (package.json, requirements*.txt, pyproject.toml) is present
    in the reviewed diff, check whether the package is already declared there.
    """
    if not manifest_texts:
        return None, None

    pkg = _extract_claimed_missing_package(f"{title} {description}")
    if not pkg:
        return None, None

    pkg_lower = pkg.lower()
    pkg_re = re.compile(
        rf"""(?:["']|^|\s){re.escape(pkg_lower)}(?:["']\s*:|[=<>!~\[\s]|$)""",
        re.IGNORECASE | re.MULTILINE,
    )
    for manifest_path, content in manifest_texts.items():
        if pkg_re.search(content):
            return (
                "likely_false_positive",
                f"Package '{pkg}' is already listed in reviewed {manifest_path}.",
            )

    return None, None


def _are_same_issue(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if not a["resolved_path"] or a["resolved_path"] != b["resolved_path"]:
        return False

    line_dist = abs(a["line_start"] - b["line_start"])
    if line_dist > 3:
        return False

    rule_a = (a["rule_id"] or "").strip().lower()
    rule_b = (b["rule_id"] or "").strip().lower()
    if rule_a and rule_b and rule_a == rule_b:
        return True

    tokens_a: set[str] = a["tokens"]
    tokens_b: set[str] = b["tokens"]
    if not tokens_a or not tokens_b:
        return False

    inter = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    if union and (inter / union) >= 0.42:
        return True

    min_len = min(len(tokens_a), len(tokens_b))
    if (
        a["category"] == b["category"]
        and line_dist <= 1
        and inter >= 2
        and (inter / max(1, min_len)) >= 0.45
    ):
        return True

    return False


def enrich_findings_with_verification(
    diff_content: str | None,
    findings: list[Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Combine Layer-1 deterministic checks (diff grounding, code snippets,
    cross-file manifest contradiction checks, duplicate/consensus clustering)
    with persisted Layer-2 AI critic verdicts and Layer-3 manual ground truth.
    Never stamps unreviewed findings as manually confirmed true.
    """
    has_diff = bool(diff_content and diff_content.strip())
    by_path, by_basename, manifest_texts = _build_diff_index(diff_content)

    prepared: list[dict[str, Any]] = []
    for idx, f in enumerate(findings):
        finding_id = str(_extract_attr(f, "id", ""))
        agent = str(_extract_attr(f, "agent", "unknown") or "unknown")
        title = str(_extract_attr(f, "title", "") or "")
        description = str(_extract_attr(f, "description", "") or "")
        severity = str(_extract_attr(f, "severity", "INFO") or "INFO").upper()
        category = str(_extract_attr(f, "category", "QUALITY") or "QUALITY").upper()
        file_path = str(_extract_attr(f, "file_path", "") or "")
        line_start = int(_extract_attr(f, "line_start", 1) or 1)
        line_end = _extract_attr(f, "line_end", None)
        suggested_fix = _extract_attr(f, "suggested_fix", None)
        rule_id = _extract_attr(f, "rule_id", None)
        evidence = _extract_attr(f, "evidence", None)
        verification_status = _normalize_verification_status(
            _extract_attr(f, "verification_status", "unreviewed")
        )

        raw_ai_verdict = _normalize_ai_verdict(_extract_attr(f, "ai_verdict", None))
        raw_ai_confidence = _extract_attr(f, "ai_confidence", None)
        raw_ai_reason = _extract_attr(f, "ai_reason", None)
        raw_ai_verified_at = _extract_attr(f, "ai_verified_at", None)
        raw_ai_verifier_model = _extract_attr(f, "ai_verifier_model", None)

        source_type = (
            "static_rule"
            if agent.strip().lower() in _STATIC_RULE_AGENTS
            else "llm"
        )
        diff_status, code_snippet, resolved_path = _check_diff_grounding(
            file_path=file_path,
            line_start=line_start,
            has_diff=has_diff,
            by_path=by_path,
            by_basename=by_basename,
        )

        det_verdict, det_reason = _check_dependency_in_manifests(
            title, description, manifest_texts
        )
        if det_verdict is not None:
            effective_verdict: str | None = det_verdict
            effective_confidence: float | None = 0.95
            effective_reason: str | None = det_reason
            effective_model: str | None = "deterministic-manifest-check"
        else:
            effective_verdict = raw_ai_verdict
            effective_confidence = (
                float(raw_ai_confidence)
                if raw_ai_confidence is not None
                else None
            )
            effective_reason = str(raw_ai_reason).strip() if raw_ai_reason else None
            effective_model = (
                str(raw_ai_verifier_model).strip()
                if raw_ai_verifier_model
                else None
            )

        prepared.append(
            {
                "idx": idx,
                "id": finding_id,
                "agent": agent,
                "title": title,
                "description": description,
                "severity": severity,
                "category": category,
                "file_path": file_path,
                "line_start": line_start,
                "line_end": line_end,
                "suggested_fix": suggested_fix,
                "rule_id": rule_id,
                "evidence": evidence,
                "verification_status": verification_status,
                "source_type": source_type,
                "diff_status": diff_status,
                "code_snippet": code_snippet,
                "resolved_path": resolved_path,
                "tokens": _topic_tokens(f"{title} {description}"),
                "is_possible_duplicate": False,
                "duplicate_of_id": None,
                "consensus_agents": [agent],
                "grounding_reasons": [],
                "ai_verdict": effective_verdict,
                "ai_confidence": effective_confidence,
                "ai_reason": effective_reason,
                "ai_verified_at": raw_ai_verified_at,
                "ai_verifier_model": effective_model,
                "deterministic_override": det_verdict is not None,
            }
        )

    def _canonical_sort_key(item: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
        v_status = item["verification_status"]
        manual_rank = (
            2
            if v_status == "true_positive"
            else 0
            if v_status in ("false_positive", "duplicate")
            else 1
        )
        source_rank = 1 if item["source_type"] == "static_rule" else 0
        diff_rank = _DIFF_STATUS_ORDER.get(item["diff_status"], 0)
        sev_rank = _SEVERITY_ORDER.get(item["severity"], 0)
        fix_rank = 1 if item["suggested_fix"] else 0
        return (-manual_rank, -source_rank, -diff_rank, -sev_rank, -fix_rank, item["idx"])

    clusters: list[tuple[dict[str, Any], set[str]]] = []
    for item in sorted(prepared, key=_canonical_sort_key):
        matched_cluster: tuple[dict[str, Any], set[str]] | None = None
        for canon, agent_set in clusters:
            if _are_same_issue(canon, item):
                matched_cluster = (canon, agent_set)
                break

        if matched_cluster is None:
            clusters.append((item, {item["agent"]}))
        else:
            canon, agent_set = matched_cluster
            item["is_possible_duplicate"] = True
            item["duplicate_of_id"] = canon["id"] or None
            agent_set.add(item["agent"])

    cluster_agents_by_canon_id: dict[str, list[str]] = {}
    for canon, agent_set in clusters:
        ordered_agents = sorted(agent_set, key=lambda a: a.lower())
        canon["consensus_agents"] = ordered_agents
        if canon["id"]:
            cluster_agents_by_canon_id[canon["id"]] = ordered_agents

    for item in prepared:
        if (
            item["duplicate_of_id"]
            and item["duplicate_of_id"] in cluster_agents_by_canon_id
        ):
            item["consensus_agents"] = cluster_agents_by_canon_id[
                item["duplicate_of_id"]
            ]

        reasons: list[str] = []
        if item["diff_status"] == "in_diff_added":
            reasons.append("Changed line")
        elif item["diff_status"] == "in_diff_context":
            reasons.append("Context line")
        elif item["diff_status"] == "near_diff":
            reasons.append("Near diff line (±3)")
        elif item["diff_status"] == "off_diff":
            reasons.append("Not in diff")

        reasons.append(
            "Static rule" if item["source_type"] == "static_rule" else "LLM finding"
        )
        if len(item["consensus_agents"]) > 1:
            reasons.append(f"{len(item['consensus_agents'])} agents agreed")
        if item["is_possible_duplicate"]:
            reasons.append("Possible duplicate")
        if item["deterministic_override"]:
            reasons.append("Manifest contradiction")
        item["grounding_reasons"] = reasons

    output_findings: list[dict[str, Any]] = []
    confirmed_true_count = 0
    false_positive_count = 0
    duplicate_count = 0
    unreviewed_count = 0
    grounded_unique_count = 0
    possible_duplicate_count = 0
    off_diff_count = 0
    ai_verified_count = 0
    likely_real_count = 0
    needs_check_count = 0
    likely_false_count = 0

    for item in prepared:
        v_status = item["verification_status"]
        if v_status == "true_positive":
            confirmed_true_count += 1
        elif v_status == "false_positive":
            false_positive_count += 1
        elif v_status == "duplicate":
            duplicate_count += 1
        else:
            unreviewed_count += 1

        if v_status == "duplicate" or (
            v_status == "unreviewed" and item["is_possible_duplicate"]
        ):
            possible_duplicate_count += 1

        if (
            v_status not in ("false_positive", "duplicate")
            and not item["is_possible_duplicate"]
            and item["diff_status"] in ("in_diff_added", "in_diff_context", "near_diff")
        ):
            grounded_unique_count += 1

        if v_status == "unreviewed" and item["diff_status"] == "off_diff":
            off_diff_count += 1

        ai_v = item["ai_verdict"]
        if ai_v is not None and v_status == "unreviewed" and not item["is_possible_duplicate"]:
            ai_verified_count += 1
            if ai_v == "likely_real":
                likely_real_count += 1
            elif ai_v == "needs_check":
                needs_check_count += 1
            elif ai_v == "likely_false_positive":
                likely_false_count += 1

        output_findings.append(
            {
                "id": item["id"],
                "agent": item["agent"],
                "title": item["title"],
                "description": item["description"],
                "severity": item["severity"],
                "category": item["category"],
                "file_path": item["file_path"],
                "line_start": item["line_start"],
                "line_end": item["line_end"],
                "suggested_fix": item["suggested_fix"],
                "rule_id": item["rule_id"],
                "evidence": item["evidence"],
                "verification_status": v_status,
                "source_type": item["source_type"],
                "diff_status": item["diff_status"],
                "is_possible_duplicate": item["is_possible_duplicate"],
                "duplicate_of_id": item["duplicate_of_id"],
                "consensus_agents": item["consensus_agents"],
                "code_snippet": item["code_snippet"],
                "grounding_reasons": item["grounding_reasons"],
                "ai_verdict": ai_v,
                "ai_confidence": item["ai_confidence"],
                "ai_reason": item["ai_reason"],
                "ai_verified_at": item["ai_verified_at"],
                "ai_verifier_model": item["ai_verifier_model"],
            }
        )

    reviewed_decisions = confirmed_true_count + false_positive_count
    precision = (
        round(confirmed_true_count / reviewed_decisions, 3)
        if reviewed_decisions > 0
        else None
    )

    summary = {
        "total_findings": len(output_findings),
        "confirmed_true_count": confirmed_true_count,
        "false_positive_count": false_positive_count,
        "duplicate_count": duplicate_count,
        "unreviewed_count": unreviewed_count,
        "grounded_unique_count": grounded_unique_count,
        "possible_duplicate_count": possible_duplicate_count,
        "off_diff_count": off_diff_count,
        "ai_verified_count": ai_verified_count,
        "likely_real_count": likely_real_count,
        "needs_check_count": needs_check_count,
        "likely_false_count": likely_false_count,
        "precision": precision,
    }
    return output_findings, summary


def _extract_json_array(raw_text: str) -> list[dict[str, Any]]:
    text = (raw_text or "").strip()
    if not text:
        return []
    # Strip markdown code fences if present
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        arr_match = re.search(r"\[[\s\S]*\]", text)
        obj_match = re.search(r"\{[\s\S]*\}", text)
        candidate = arr_match.group(0) if arr_match else (obj_match.group(0) if obj_match else "")
        if not candidate:
            return []
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return []

    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        for key in ("results", "verdicts", "findings", "items"):
            val = parsed.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
        if "id" in parsed and "verdict" in parsed:
            return [parsed]
    return []


_CRITIC_SYSTEM_PROMPT = (
    "You are an independent, skeptical senior code reviewer performing a second-pass "
    "falsification audit on candidate code review findings.\n"
    "Your goal is to TRY TO DISPROVE each finding using ONLY the provided diff snippet "
    "and manifest context. Do NOT rubber-stamp prior findings.\n\n"
    "Allowed verdicts:\n"
    '- "likely_real": The bug, security flaw, or concrete defect is directly proven by '
    "the visible code lines (e.g., trusting client headers for auth, SQL injection, "
    "missing validation causing wrong behavior, hardcoded secrets, broken logic).\n"
    '- "likely_false_positive": The visible code or manifest directly contradicts the '
    "claim (wrong line, already mitigated, safe pattern, dependency actually listed).\n"
    '- "needs_check": Cannot be proven or disproven solely from the visible diff '
    "(for example, missing cross-file info like whether an external package exists in an "
    "unshown package.json, or purely subjective style advice).\n\n"
    "Respond ONLY with a valid JSON object of the form:\n"
    '{"results": [{"id": "<finding_id>", "verdict": "likely_real|needs_check|likely_false_positive", '
    '"confidence": 0.0-1.0, "reason": "1 concise sentence citing concrete code evidence."}]}'
)


def run_hybrid_verification(
    diff_content: str | None,
    findings: list[Any],
    *,
    llm_client: LLMClientProtocol | None = None,
) -> dict[str, dict[str, Any]]:
    """
    Execute Layer-1 deterministic contradiction checks + Layer-2 batched
    NVIDIA Nemotron falsification critic on unique unreviewed findings.

    Returns a mapping: finding_id -> {
        "ai_verdict", "ai_confidence", "ai_reason", "ai_verified_at", "ai_verifier_model"
    }.
    Never modifies manual verification_status ground truth.
    """
    has_diff = bool(diff_content and diff_content.strip())
    by_path, by_basename, manifest_texts = _build_diff_index(diff_content)
    enriched, _ = enrich_findings_with_verification(diff_content, findings)

    now = datetime.now(timezone.utc)
    updates: dict[str, dict[str, Any]] = {}
    llm_candidates: list[dict[str, Any]] = []

    for item in enriched:
        fid = item["id"]
        if not fid:
            continue
        if item["verification_status"] in ("false_positive", "duplicate"):
            continue
        if item["is_possible_duplicate"]:
            continue

        det_verdict, det_reason = _check_dependency_in_manifests(
            item["title"], item["description"], manifest_texts
        )
        if det_verdict is not None:
            updates[fid] = {
                "ai_verdict": det_verdict,
                "ai_confidence": 0.95,
                "ai_reason": det_reason,
                "ai_verified_at": now,
                "ai_verifier_model": "deterministic-manifest-check",
            }
            continue

        _, wide_snippet, _ = _check_diff_grounding(
            file_path=item["file_path"],
            line_start=item["line_start"],
            has_diff=has_diff,
            by_path=by_path,
            by_basename=by_basename,
            snippet_radius=8,
            max_snippet_chars=_MAX_CONTEXT_SNIPPET_CHARS,
        )
        llm_candidates.append(
            {
                "id": fid,
                "file": item["file_path"],
                "line": item["line_start"],
                "severity": item["severity"],
                "category": item["category"],
                "agent": item["agent"],
                "rule_id": item["rule_id"],
                "diff_status": item["diff_status"],
                "consensus_agents": item["consensus_agents"],
                "title": item["title"],
                "description": item["description"][:420],
                "code_context": wide_snippet or "(line not visible in reviewed diff)",
            }
        )

    if not llm_candidates:
        return updates

    client = llm_client or get_llm_client(provider="llm", temperature=0.05)
    model_name = str(getattr(client, "model", "nemotron") or "nemotron")[:120]

    manifest_summary_parts: list[str] = []
    for path, content in list(manifest_texts.items())[:3]:
        snippet = content[:_MAX_MANIFEST_CHARS]
        manifest_summary_parts.append(f"### {path}\n{snippet}")
    manifest_block = (
        "\n\n".join(manifest_summary_parts)
        if manifest_summary_parts
        else "(no manifest files appeared in the reviewed diff)"
    )

    for start in range(0, len(llm_candidates), _CRITIC_BATCH_SIZE):
        batch = llm_candidates[start : start + _CRITIC_BATCH_SIZE]
        user_prompt = (
            "Reviewed manifest excerpts (from diff, may be partial):\n"
            f"{manifest_block}\n\n"
            "Candidate findings to critically verify:\n"
            f"{json.dumps(batch, ensure_ascii=False, indent=2)}\n\n"
            "Return JSON with one entry per finding id."
        )
        messages = [
            {"role": "system", "content": _CRITIC_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        if isinstance(client, NemotronClient):
            raw_reply = client.chat(
                messages,
                json_format=True,
                temperature=0.05,
                max_tokens=2048,
                enable_thinking=False,
            )
        else:
            raw_reply = client.chat(
                messages,
                json_format=True,
                temperature=0.05,
            )

        parsed_entries = _extract_json_array(raw_reply)
        by_returned_id: dict[str, dict[str, Any]] = {}
        for entry in parsed_entries:
            eid = str(entry.get("id", "")).strip()
            if eid:
                by_returned_id[eid] = entry

        for cand in batch:
            fid = cand["id"]
            entry = by_returned_id.get(fid)
            if not entry:
                logger.warning("Verifier response omitted finding id=%s", fid)
                updates[fid] = {
                    "ai_verdict": "needs_check",
                    "ai_confidence": 0.4,
                    "ai_reason": "Critic pass did not return a verdict for this finding; inspect manually.",
                    "ai_verified_at": now,
                    "ai_verifier_model": model_name,
                }
                continue

            verdict = _normalize_ai_verdict(entry.get("verdict")) or "needs_check"
            try:
                conf_raw = float(entry.get("confidence", 0.5))
                confidence = round(max(0.0, min(1.0, conf_raw)), 2)
            except (TypeError, ValueError):
                confidence = 0.5

            reason = str(entry.get("reason", "") or "").strip()
            if not reason:
                reason = "No specific evidence note returned; inspect the diff snippet."
            if len(reason) > 400:
                reason = reason[:397].rstrip() + "..."

            updates[fid] = {
                "ai_verdict": verdict,
                "ai_confidence": confidence,
                "ai_reason": reason,
                "ai_verified_at": now,
                "ai_verifier_model": model_name,
            }

    return updates
