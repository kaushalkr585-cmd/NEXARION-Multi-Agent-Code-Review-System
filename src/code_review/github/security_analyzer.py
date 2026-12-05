"""Context-aware static security, reliability, and evidence-validation analyzers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from code_review.models import AgentType, Category, Finding, Severity

_SANITIZER_RE = re.compile(
    r"\b(?:DOMPurify\.sanitize|sanitizeHtml|escapeHtml|he\.encode|xss\s*\(|createTextNode|textContent)\b",
    re.IGNORECASE,
)
_STATIC_LITERAL_ONLY_RE = re.compile(
    r"""^\s*(?:'[^'${}]*'|"[^"${}]*"|`[^`${}]*`)\s*;?\s*$"""
)
_NUMERIC_ONLY_INTERP_RE = re.compile(
    r"\$\{\s*(?:Number|parseInt|parseFloat|Math\.\w+)\([^}]+\)|\$\{\s*[a-zA-Z_]\w*(?:Count|Index|Total|Size|Length|Width|Height|Ms|Seconds)\s*\}"
)
_UNTRUSTED_TAINT_RE = re.compile(
    r"(?:req\.(?:body|query|params|headers)|searchParams|location\.(?:search|hash|href)|window\.name"
    r"|document\.(?:URL|cookie|referrer)|localStorage|sessionStorage|response\.|res\.|data\.|payload"
    r"|userInput|rawHtml|markdown|htmlContent|props\.|item\.|message\.|error\.)",
    re.IGNORECASE,
)


def classify_dom_sink_usage(line: str, context_window: str) -> dict[str, Any] | None:
    """Distinguish real DOM XSS sinks from static HTML/SVG literals or sanitized usage.

    Returns None when sanitized, or dict(severity, classification, message, suggestion).
    """
    stripped = line.strip()
    if _SANITIZER_RE.search(stripped) or _SANITIZER_RE.search(context_window):
        return None

    # React dangerouslySetInnerHTML={{ __html: ... }}
    if "dangerouslySetInnerHTML" in stripped:
        if _UNTRUSTED_TAINT_RE.search(context_window):
            return {
                "severity": Severity.ERROR,
                "classification": "Confirmed vulnerability",
                "message": "Untrusted or dynamic content passed to React 'dangerouslySetInnerHTML' creates a Cross-Site Scripting (XSS) risk.",
                "suggestion": "Sanitize HTML with DOMPurify.sanitize() or render structured JSX elements.",
            }
        return {
            "severity": Severity.WARNING,
            "classification": "Potential vulnerability",
            "message": "Use of React 'dangerouslySetInnerHTML' requires verification that input is strictly sanitized.",
            "suggestion": "Wrap HTML with DOMPurify.sanitize() or avoid raw HTML injection.",
        }

    # document.write(...)
    if re.search(r"\bdocument\.write\s*\(", stripped):
        return {
            "severity": Severity.ERROR,
            "classification": "Confirmed vulnerability" if _UNTRUSTED_TAINT_RE.search(context_window) else "Unsafe coding pattern",
            "message": "document.write() blocks parsing and introduces DOM injection risk.",
            "suggestion": "Replace document.write() with safe DOM node APIs (createElement + textContent).",
        }

    # .innerHTML = <rhs> / .outerHTML = <rhs>
    match = re.search(r"\.(?:innerHTML|outerHTML)\s*=\s*(.+)$", stripped)
    if not match:
        return {
            "severity": Severity.WARNING,
            "classification": "Unsafe coding pattern",
            "message": "Direct DOM HTML assignment sink detected.",
            "suggestion": "Prefer textContent or sanitized DOM construction.",
        }

    rhs = match.group(1).strip()

    # Empty string reset (el.innerHTML = "" / '') is benign clearing, not XSS.
    if rhs in {"''", '""', "``", "'';", '"";', "``;"}:
        return None

    # Purely static HTML/SVG literal with zero interpolation or string concatenation.
    if _STATIC_LITERAL_ONLY_RE.match(rhs) or (rhs.endswith(";") and _STATIC_LITERAL_ONLY_RE.match(rhs[:-1])):
        return {
            "severity": Severity.INFO,
            "classification": "Informational observation",
            "message": "Static HTML/SVG string assigned via innerHTML (no dynamic user input detected; not exploitable XSS).",
            "suggestion": "Use SVG DOM helpers or textContent where convenient, though static literals carry minimal risk.",
        }

    # Purely numeric interpolation without untrusted sources.
    if "${" in rhs and not _UNTRUSTED_TAINT_RE.search(context_window):
        cleaned = _NUMERIC_ONLY_INTERP_RE.sub("", rhs)
        if "${" not in cleaned and "+" not in cleaned:
            return {
                "severity": Severity.INFO,
                "classification": "Informational observation",
                "message": "innerHTML receives numeric/counter interpolation only; verify no untrusted strings are added.",
                "suggestion": "Prefer textContent for numeric or plain-text values.",
            }

    # Explicit untrusted/external data flowing into sink.
    if _UNTRUSTED_TAINT_RE.search(context_window):
        return {
            "severity": Severity.ERROR,
            "classification": "Confirmed vulnerability",
            "message": "Untrusted or external data assigned to innerHTML/outerHTML without sanitization (DOM XSS risk).",
            "suggestion": "Render with textContent or sanitize with DOMPurify.sanitize() before assignment.",
        }

    # Dynamic expression whose origin isn't confirmed static or numeric.
    if "+" in rhs or "${" in rhs or re.match(r"^[a-zA-Z_$][\w$.()]*;?\s*$", rhs):
        return {
            "severity": Severity.WARNING,
            "classification": "Potential vulnerability",
            "message": "Dynamic expression assigned to innerHTML/outerHTML; taint source requires validation.",
            "suggestion": "Use textContent or ensure the upstream expression is HTML-escaped / DOMPurify-sanitized.",
        }

    return {
        "severity": Severity.INFO,
        "classification": "Unsafe coding pattern",
        "message": "Direct innerHTML/outerHTML assignment detected.",
        "suggestion": "Prefer textContent/innerText or DOM node creation.",
    }


def scan_python_and_infra_security(files_map: dict[str, str]) -> list[tuple[Finding, str]]:
    """Targeted security & reliability scan for Python backends, RAG services, and Docker/Compose/Caddy."""
    results: list[tuple[Finding, str]] = []

    for rel_path, content in files_map.items():
        if not content:
            continue
        norm = rel_path.replace("\\", "/")
        lower = norm.lower()
        suffix = Path(lower).suffix
        lines = content.splitlines()

        if suffix == ".py":
            # Wildcard CORS with credentials
            if re.search(r"allow_origins\s*=\s*\[\s*['\"]\*['\"]\s*\]", content) and re.search(
                r"allow_credentials\s*=\s*True", content
            ):
                line_no = next((i for i, ln in enumerate(lines, 1) if "allow_origins" in ln), 1)
                results.append((
                    Finding(
                        file=norm,
                        line=line_no,
                        severity=Severity.ERROR,
                        category=Category.SECURITY,
                        agent=AgentType.BANDIT,
                        rule_id="SEC-PY001",
                        message="FastAPI CORS allows '*' origins alongside allow_credentials=True.",
                        suggestion="Restrict allow_origins to explicit trusted frontend origins.",
                    ),
                    "Confirmed vulnerability",
                ))

            # Blocking sync calls inside async def handlers
            in_async = False
            for idx, ln in enumerate(lines, 1):
                stripped = ln.strip()
                if stripped.startswith("async def "):
                    in_async = True
                    continue
                if re.match(r"^(?:def|class)\s+", stripped):
                    in_async = False
                    continue
                if in_async and re.search(r"\b(?:time\.sleep|requests\.(?:get|post|put|delete))\s*\(", stripped):
                    results.append((
                        Finding(
                            file=norm,
                            line=idx,
                            severity=Severity.WARNING,
                            category=Category.PERFORMANCE,
                            agent=AgentType.AST,
                            rule_id="PERF-PY001",
                            message="Blocking synchronous call inside async function can stall the FastAPI event loop.",
                            suggestion="Use await asyncio.sleep() / async httpx.AsyncClient or run_in_threadpool.",
                        ),
                        "Performance / Scalability",
                    ))

            # Broad exception swallowing in application/RAG modules
            for idx in range(len(lines) - 1):
                cur = lines[idx].strip()
                nxt = lines[idx + 1].strip()
                if re.match(r"^except(?:\s+Exception(?:\s+as\s+\w+)?)?:\s*$", cur) and nxt == "pass":
                    # Only flag non-test files to avoid noisy test cleanup warnings
                    if "/tests/" not in f"/{lower}" and not Path(lower).name.startswith("test_"):
                        results.append((
                            Finding(
                                file=norm,
                                line=idx + 1,
                                severity=Severity.WARNING,
                                category=Category.BUG_RISK,
                                agent=AgentType.RUFF,
                                rule_id="REL-PY001",
                                message="Silent 'except ...: pass' suppresses errors and complicates production debugging.",
                                suggestion="Log the exception with context or handle expected exception types explicitly.",
                            ),
                            "Unsafe coding pattern",
                        ))

        # Compose / Env security checks
        name = Path(lower).name
        if name.startswith(("docker-compose", "compose.")) and ".example" not in name:
            for idx, ln in enumerate(lines, 1):
                if re.search(r"(?:PASSWORD|SECRET_KEY|API_KEY)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{6,}", ln) and "${" not in ln:
                    results.append((
                        Finding(
                            file=norm,
                            line=idx,
                            severity=Severity.WARNING,
                            category=Category.SECURITY,
                            agent=AgentType.BANDIT,
                            rule_id="SEC-INF001",
                            message="Hardcoded credential/secret value in Docker Compose configuration.",
                            suggestion="Reference environment variables (${VAR_NAME}) or Docker secrets instead of inline values.",
                        ),
                        "Potential vulnerability",
                    ))

    return results


def validate_findings_evidence(
    findings: list[dict[str, Any]],
    retrieved_files: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Evidence Validation Agent: reject any finding lacking verified file & line proof.

    Returns (verified_findings, rejected_findings).
    """
    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()
    line_cache: dict[str, list[str]] = {
        path: content.splitlines() for path, content in retrieved_files.items()
    }

    for item in findings:
        rel_path = str(item.get("file") or "").replace("\\", "/").strip("/")
        if rel_path not in line_cache:
            rejected.append({**item, "rejection_reason": "file_not_retrieved"})
            continue
        lines = line_cache[rel_path]
        line_no = int(item.get("line") or 0)
        if line_no < 1 or (lines and line_no > len(lines)):
            rejected.append({**item, "rejection_reason": "line_out_of_bounds"})
            continue
        actual_line = lines[line_no - 1].strip() if lines else ""
        dedup_key = (rel_path, line_no, str(item.get("rule_id") or item.get("message") or ""))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        out = dict(item)
        if not out.get("evidence"):
            out["evidence"] = actual_line[:240]
        if not out.get("classification"):
            sev = str(out.get("severity") or "").upper()
            cat = str(out.get("category") or "").upper()
            if cat == "SECURITY":
                out["classification"] = (
                    "Confirmed vulnerability" if sev in {"CRITICAL", "ERROR"}
                    else "Potential vulnerability" if sev == "WARNING"
                    else "Informational observation"
                )
            elif cat in {"PERFORMANCE", "ARCHITECTURE"}:
                out["classification"] = "Performance & architecture"
            else:
                out["classification"] = "Code quality & reliability"
        out["evidence_verified"] = True
        verified.append(out)

    return verified, rejected
