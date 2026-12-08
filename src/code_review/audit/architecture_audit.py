"""AST architecture, module coupling, circular dependency, and code quality analyzer."""

from __future__ import annotations

import ast
import hashlib
import logging
import re
from pathlib import Path, PurePosixPath
from typing import Literal

from code_review.agents.ast_agent import ASTAgent, _calculate_complexity
from code_review.agents.ruff_agent import RuffAgent
from code_review.analysis.dependency_graph import DependencyGraph
from code_review.analysis.symbol_table import build_file_symbol_table
from code_review.audit.models import (
    ArchitectureAuditReport,
    ArchitectureFinding,
    ModuleCouplingMetric,
)
from code_review.github.explorer import build_synthetic_diff_files
from code_review.models.enums import Severity

logger = logging.getLogger(__name__)

_JS_TS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_SOURCE_AUDIT_EXTS = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs")

_JS_RELATIVE_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]+\s+from\s+)?['"](\.[^'"]+)['"]"""
)
_JS_EMPTY_CATCH_RE = re.compile(
    r"""(?:catch\s*\([^)]*\)\s*\{\s*(?://[^\n]*)?\}|\.catch\s*\(\s*\([^)]*\)\s*=>\s*\{\s*\}\s*\))"""
)


def _resolve_js_relative_import(source_file: str, spec: str, known_set: set[str]) -> str | None:
    base_dir = PurePosixPath(source_file).parent
    raw_joined = (base_dir / spec).as_posix()
    # Normalize '..' parts cleanly
    parts: list[str] = []
    for seg in raw_joined.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    stem = "/".join(parts)
    for suffix in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.tsx", "/index.js", "/index.jsx"):
        cand = f"{stem}{suffix}"
        if cand in known_set:
            return cand
    return None


def _find_cycles_in_adj(adj: dict[str, set[str]]) -> list[tuple[str, str]]:
    visited: dict[str, int] = {}
    cycle_pairs: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def dfs(node: str, stack: list[str]) -> None:
        visited[node] = 1
        stack.append(node)
        for nbr in sorted(adj.get(node, ())):
            if visited.get(nbr) == 1:
                idx = stack.index(nbr)
                cycle = stack[idx:]
                if len(cycle) >= 2:
                    pair = tuple(sorted((cycle[0], cycle[-1])))
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)  # type: ignore[arg-type]
                        cycle_pairs.append((cycle[0], cycle[-1]))
            elif visited.get(nbr, 0) == 0:
                dfs(nbr, stack)
        stack.pop()
        visited[node] = 2

    for node in sorted(adj):
        if visited.get(node, 0) == 0:
            dfs(node, [])

    return cycle_pairs


def _detect_duplicate_blocks(
    files_map: dict[str, str],
    *,
    window_lines: int = 6,
) -> tuple[int, list[ArchitectureFinding]]:
    """Detect non-trivial duplicated multi-line logic blocks across distinct files."""
    buckets: dict[str, list[tuple[str, int]]] = {}
    findings: list[ArchitectureFinding] = []

    for rel_path, content in files_map.items():
        if not content or not rel_path.lower().endswith(_SOURCE_AUDIT_EXTS):
            continue
        norm_lines: list[tuple[int, str]] = []
        for idx, line in enumerate(content.splitlines(), start=1):
            s = line.strip()
            if (
                not s
                or len(s) < 8
                or s.startswith(("#", "//", "/*", "*", "import ", "from ", "export "))
                or s in {"{", "}", "};", "],", "),"}
            ):
                continue
            norm_lines.append((idx, re.sub(r"\s+", " ", s)))

        if len(norm_lines) < window_lines:
            continue

        for i in range(0, len(norm_lines) - window_lines + 1):
            chunk = norm_lines[i : i + window_lines]
            joined = "\n".join(txt for _, txt in chunk)
            if len(joined) < 120:
                continue
            digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]
            buckets.setdefault(digest, []).append((rel_path, chunk[0][0]))

    clusters = 0
    seen_file_pairs: set[tuple[str, str]] = set()
    for _digest, occurrences in buckets.items():
        distinct_files: dict[str, int] = {}
        for fp, ln in occurrences:
            distinct_files.setdefault(fp, ln)
        if len(distinct_files) < 2:
            continue
        sorted_files = sorted(distinct_files.items())
        pair_key = (sorted_files[0][0], sorted_files[1][0])
        if pair_key in seen_file_pairs:
            continue
        seen_file_pairs.add(pair_key)
        clusters += 1
        f1, l1 = sorted_files[0]
        f2, l2 = sorted_files[1]
        findings.append(
            ArchitectureFinding(
                rule_id="ARCH-DUP001",
                severity="medium",
                category="duplication",
                file_path=f1,
                line=l1,
                title=f"Duplicated {window_lines}+ line logic block shared with `{f2}`",
                detail=f"Nearly identical logic appears in `{f1}:{l1}` and `{f2}:{l2}`.",
                recommendation="Extract shared helper module/utility to avoid divergent bug fixes.",
            )
        )
        if len(findings) >= 15:
            break

    return clusters, findings


def run_architecture_audit(files_map: dict[str, str]) -> ArchitectureAuditReport:
    """Analyze repository AST complexity, cycles, coupling, duplication, and error handling."""
    source_map = {
        p: content
        for p, content in files_map.items()
        if content and Path(p).suffix.lower() in _SOURCE_AUDIT_EXTS
    }
    if not source_map:
        return ArchitectureAuditReport(
            status="SKIPPED",
            notes=["No supported source code files retrieved for AST & architecture analysis."],
        )

    findings: list[ArchitectureFinding] = []
    notes: list[str] = []
    total_loc = sum(len(c.splitlines()) for c in source_map.values())

    fan_out: dict[str, int] = {p: 0 for p in source_map}
    fan_in: dict[str, int] = {p: 0 for p in source_map}
    cycles_count = 0

    # 1. Python symbol table, circular dependencies, complexity, bare except & Ruff checks
    py_map = {p: c for p, c in source_map.items() if p.lower().endswith(".py")}
    complexities: list[int] = []
    if py_map:
        file_tables = {p: build_file_symbol_table(code, file_path=p) for p, code in py_map.items()}
        dep_graph = DependencyGraph(file_tables)

        py_adj: dict[str, set[str]] = {p: set() for p in py_map}
        for src_path, table in file_tables.items():
            targets: set[str] = set()
            for imp in table.imports:
                tgt = dep_graph.resolve_module_file(src_path, imp)
                if not tgt and imp.module and imp.imported_name and imp.imported_name != "*":
                    combined_mod = f"{imp.module.strip()}.{imp.imported_name.strip()}"
                    tgt = dep_graph._module_to_file.get(combined_mod)
                if tgt and tgt != src_path:
                    targets.add(tgt)
            py_adj[src_path] = targets
            fan_out[src_path] = len(targets)
            for tgt in targets:
                fan_in[tgt] = fan_in.get(tgt, 0) + 1

        for cf in dep_graph.check_circular_dependencies():
            cycles_count += 1
            findings.append(
                ArchitectureFinding(
                    rule_id=cf.rule_id or "ARCH-CYC-PY",
                    severity="high",
                    category="circular_dependency",
                    file_path=cf.file,
                    line=max(1, int(cf.line or 1)),
                    title="Circular Python module dependency detected",
                    detail=cf.message,
                    recommendation=cf.suggestion or "Invert dependencies or extract shared interfaces into a neutral module.",
                )
            )
        if cycles_count == 0:
            for mod_a, mod_b in _find_cycles_in_adj(py_adj):
                cycles_count += 1
                findings.append(
                    ArchitectureFinding(
                        rule_id="ARCH-CYC-PY",
                        severity="high",
                        category="circular_dependency",
                        file_path=mod_a,
                        line=1,
                        title=f"Circular Python module dependency between `{mod_a}` and `{mod_b}`",
                        detail=f"Modules `{mod_a}` and `{mod_b}` form a cyclic import graph.",
                        recommendation="Invert dependencies or extract shared interfaces into a neutral module.",
                    )
                )

        for p, code in py_map.items():
            try:
                tree = ast.parse(code, filename=p)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        complexities.append(_calculate_complexity(node))
                    elif isinstance(node, ast.ExceptHandler):
                        is_bare = node.type is None
                        is_swallowed = (
                            len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
                        )
                        if is_bare or is_swallowed:
                            findings.append(
                                ArchitectureFinding(
                                    rule_id="ARCH-ERR001",
                                    severity="high" if is_bare else "medium",
                                    category="error_handling",
                                    file_path=p,
                                    line=node.lineno,
                                    title="Bare or silently swallowed exception handler",
                                    detail=f"`{p}:{node.lineno}` uses a bare `except:` or swallows errors with `pass`.",
                                    recommendation="Catch specific exception types and log or propagate context explicitly.",
                                )
                            )
            except SyntaxError:
                pass

        diff_files = build_synthetic_diff_files(py_map)
        for af in ASTAgent().review(diff_files):
            sev: Literal["high", "medium", "low"] = (
                "high" if af.severity == Severity.ERROR else ("medium" if af.severity == Severity.WARNING else "low")
            )
            findings.append(
                ArchitectureFinding(
                    rule_id=af.rule_id or "AST",
                    severity=sev,
                    category="complexity",
                    file_path=af.file,
                    line=max(1, int(af.line or 1)),
                    title=af.message[:140],
                    detail=af.message,
                    recommendation=af.suggestion or "Refactor into smaller single-purpose functions.",
                )
            )
        try:
            for rf in RuffAgent().review(diff_files):
                if rf.rule_id in {"F401", "F841", "E722"}:
                    cat: Literal["dead_code", "error_handling", "quality"] = (
                        "error_handling" if rf.rule_id == "E722" else "dead_code"
                    )
                    findings.append(
                        ArchitectureFinding(
                            rule_id=rf.rule_id or "RUFF",
                            severity="medium" if cat == "error_handling" else "low",
                            category=cat,
                            file_path=rf.file,
                            line=max(1, int(rf.line or 1)),
                            title=rf.message[:140],
                            detail=rf.message,
                            recommendation=rf.suggestion or "Remove unused code or handle errors explicitly.",
                        )
                    )
        except Exception as exc:
            notes.append(f"Ruff lint pass skipped: {exc}")

    # 2. JS/TS internal dependency graph, cycles & empty catch detection
    js_map = {p: c for p, c in source_map.items() if p.lower().endswith(_JS_TS_EXTS)}
    if js_map:
        js_set = set(js_map.keys())
        js_adj: dict[str, set[str]] = {p: set() for p in js_map}
        for src_path, content in js_map.items():
            for spec in _JS_RELATIVE_IMPORT_RE.findall(content):
                resolved = _resolve_js_relative_import(src_path, spec, js_set)
                if resolved and resolved != src_path:
                    js_adj[src_path].add(resolved)
                    fan_in[resolved] = fan_in.get(resolved, 0) + 1
            fan_out[src_path] = len(js_adj[src_path])

            for match in _JS_EMPTY_CATCH_RE.finditer(content):
                line_no = content[: match.start()].count("\n") + 1
                findings.append(
                    ArchitectureFinding(
                        rule_id="ARCH-ERR-JS001",
                        severity="medium",
                        category="error_handling",
                        file_path=src_path,
                        line=line_no,
                        title="Swallowed JavaScript/TypeScript exception in empty catch block",
                        detail=f"`{src_path}:{line_no}` discards errors in an empty catch handler.",
                        recommendation="Log contextual error details or surface recovery feedback to the caller.",
                    )
                )

        for mod_a, mod_b in _find_cycles_in_adj(js_adj):
            cycles_count += 1
            findings.append(
                ArchitectureFinding(
                    rule_id="ARCH-CYC-JS001",
                    severity="high",
                    category="circular_dependency",
                    file_path=mod_a,
                    line=1,
                    title=f"Circular JS/TS module import between `{mod_a}` and `{mod_b}`",
                    detail=f"Import cycle involving `{mod_a}` and `{mod_b}` can cause undefined runtime exports or bundler bloat.",
                    recommendation="Extract shared types/utilities into a lower-level module to break the cycle.",
                )
            )

    # 3. High coupling / giant file detection
    coupling_metrics: list[ModuleCouplingMetric] = []
    for p, content in source_map.items():
        loc = len(content.splitlines())
        fout = fan_out.get(p, 0)
        fin = fan_in.get(p, 0)
        metric = ModuleCouplingMetric(
            file_path=p,
            fan_out=fout,
            fan_in=fin,
            lines_of_code=loc,
        )
        coupling_metrics.append(metric)

        if fout >= 8:
            findings.append(
                ArchitectureFinding(
                    rule_id="ARCH-COUP001",
                    severity="medium",
                    category="coupling",
                    file_path=p,
                    line=1,
                    title=f"High module fan-out coupling ({fout} internal dependencies)",
                    detail=f"`{p}` directly depends on {fout} internal modules, increasing ripple risk on changes.",
                    recommendation="Decompose orchestration responsibilities or inject narrower interfaces.",
                )
            )
        if loc > 700:
            findings.append(
                ArchitectureFinding(
                    rule_id="ARCH-SIZE001",
                    severity="medium",
                    category="complexity",
                    file_path=p,
                    line=1,
                    title=f"Oversized module `{p}` ({loc} lines)",
                    detail=f"`{p}` spans {loc} lines, reducing cohesion and maintainability.",
                    recommendation="Split cohesive concerns into focused submodules.",
                )
            )

    coupling_metrics.sort(key=lambda m: (-(m.fan_out + m.fan_in), -m.lines_of_code, m.file_path))

    # 4. Cross-file duplicate block detection
    dup_clusters, dup_findings = _detect_duplicate_blocks(source_map)
    findings.extend(dup_findings)

    avg_complexity = (
        round(sum(complexities) / len(complexities), 2) if complexities else None
    )

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 3), f.file_path, f.line, f.rule_id))

    return ArchitectureAuditReport(
        status="COMPLETED",
        files_analyzed=len(source_map),
        total_lines_of_code=total_loc,
        circular_dependencies_count=cycles_count,
        high_coupling_modules=coupling_metrics[:15],
        duplication_clusters=dup_clusters,
        average_complexity=avg_complexity,
        findings=findings[:120],
        notes=notes,
    )
