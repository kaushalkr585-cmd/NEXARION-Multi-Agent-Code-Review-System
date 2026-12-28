from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from code_review.parsers.diff_parser import DiffFile, DiffLine, LineType, parse_diff

VALID_VERIFICATION_STATUSES = (
    "unreviewed",
    "true_positive",
    "false_positive",
    "duplicate",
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
_MAX_SNIPPET_CHARS = 420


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


def _build_diff_index(
    diff_content: str | None,
) -> tuple[dict[str, _IndexedDiffFile], dict[str, list[str]]]:
    if not diff_content or not diff_content.strip():
        return {}, {}

    parsed_files: list[DiffFile] = parse_diff(diff_content)
    by_path: dict[str, _IndexedDiffFile] = {}
    by_basename: dict[str, list[str]] = {}

    for df in parsed_files:
        norm = _norm_path(df.path)
        if not norm:
            continue
        lines_by_target: dict[int, tuple[DiffLine, list[DiffLine], int]] = {}
        for hunk in df.hunks:
            hunk_lines = list(hunk.lines)
            for idx, ln in enumerate(hunk_lines):
                if ln.target_line is None:
                    continue
                # Prefer ADDED over CONTEXT if a line number ever collides
                existing = lines_by_target.get(ln.target_line)
                if existing is None or (
                    existing[0].line_type != LineType.ADDED
                    and ln.line_type == LineType.ADDED
                ):
                    lines_by_target[ln.target_line] = (ln, hunk_lines, idx)

        by_path[norm] = _IndexedDiffFile(
            norm_path=norm, lines_by_target=lines_by_target
        )
        base = norm.rsplit("/", 1)[-1]
        by_basename.setdefault(base, []).append(norm)

    return by_path, by_basename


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

    # Unique suffix match (handles truncated prefixes)
    suffix_matches = [
        p for p in by_path if p.endswith(f"/{norm}") or norm.endswith(f"/{p}")
    ]
    if len(suffix_matches) == 1:
        return by_path[suffix_matches[0]]

    # Unique basename fallback
    base = norm.rsplit("/", 1)[-1]
    base_matches = by_basename.get(base, [])
    if len(base_matches) == 1:
        return by_path[base_matches[0]]

    return None


def _format_snippet(hunk_lines: list[DiffLine], center_idx: int) -> str | None:
    if not hunk_lines:
        return None
    start = max(0, center_idx - 1)
    end = min(len(hunk_lines), center_idx + 2)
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
    if len(snippet) > _MAX_SNIPPET_CHARS:
        snippet = snippet[: _MAX_SNIPPET_CHARS - 3].rstrip() + "..."
    return snippet or None


def _check_diff_grounding(
    file_path: str,
    line_start: int,
    has_diff: bool,
    by_path: dict[str, _IndexedDiffFile],
    by_basename: dict[str, list[str]],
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
        return status, _format_snippet(hunk_lines, center_idx), resolved_key

    # Check within ±3 lines for slight line-number drift (common in LLM reviews)
    nearest_line: int | None = None
    nearest_dist = 4
    for target_no in idx_file.lines_by_target:
        dist = abs(target_no - line_start)
        if dist < nearest_dist:
            nearest_dist = dist
            nearest_line = target_no

    if nearest_line is not None:
        _, hunk_lines, center_idx = idx_file.lines_by_target[nearest_line]
        return "near_diff", _format_snippet(hunk_lines, center_idx), resolved_key

    return "off_diff", None, resolved_key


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
    Attach deterministic diff-grounding checks, duplicate-cluster hints,
    consensus agents, and diff snippets to findings, plus an aggregate
    verification summary. Never marks unreviewed findings as confirmed true.
    """
    has_diff = bool(diff_content and diff_content.strip())
    by_path, by_basename = _build_diff_index(diff_content)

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

    # Sync sorted unique consensus agent list across each cluster
    cluster_agents_by_canon_id: dict[str, list[str]] = {}
    for canon, agent_set in clusters:
        ordered_agents = sorted(agent_set, key=lambda a: a.lower())
        canon["consensus_agents"] = ordered_agents
        if canon["id"]:
            cluster_agents_by_canon_id[canon["id"]] = ordered_agents

    for item in prepared:
        if item["duplicate_of_id"] and item["duplicate_of_id"] in cluster_agents_by_canon_id:
            item["consensus_agents"] = cluster_agents_by_canon_id[item["duplicate_of_id"]]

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
        item["grounding_reasons"] = reasons

    # Build output payloads preserving original order
    output_findings: list[dict[str, Any]] = []
    confirmed_true_count = 0
    false_positive_count = 0
    duplicate_count = 0
    unreviewed_count = 0
    grounded_unique_count = 0
    possible_duplicate_count = 0
    off_diff_count = 0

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
        "precision": precision,
    }
    return output_findings, summary
