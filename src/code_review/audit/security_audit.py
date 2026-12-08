"""Security audit engine: redacted secret scanning, OSV dependency CVE lookup, and posture checks."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

import httpx

from code_review.agents.bandit_agent import BanditAgent
from code_review.audit.models import (
    DependencyVulnerabilityFinding,
    SecretScanFinding,
    SecurityAuditReport,
    SecurityPostureFinding,
)
from code_review.github.explorer import build_synthetic_diff_files, scan_web_and_node_security
from code_review.models.enums import Severity

logger = logging.getLogger(__name__)

OSV_QUERYBATCH_URL = "https://api.osv.dev/v1/querybatch"

_SECRET_PATTERNS: list[tuple[str, str, Literal["critical", "high", "medium"], re.Pattern[str], str]] = [
    (
        "SEC-KEY001",
        "private_key",
        "critical",
        re.compile(r"-----BEGIN\s+(?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
        "Remove embedded private keys from source control and rotate compromised key pairs immediately.",
    ),
    (
        "SEC-KEY002",
        "github_token",
        "critical",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "Revoke the exposed GitHub token and store credentials strictly in environment/vault secrets.",
    ),
    (
        "SEC-KEY003",
        "aws_access_key",
        "critical",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "Rotate the exposed AWS access key in IAM and migrate workloads to IAM roles / secret managers.",
    ),
    (
        "SEC-KEY004",
        "provider_api_key",
        "critical",
        re.compile(r"\b(?:sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}|nvapi-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z\-_]{30,}|xox[baprs]-[0-9A-Za-z-]{10,})\b"),
        "Revoke and rotate the leaked third-party API token and inject it via runtime environment variables.",
    ),
    (
        "SEC-KEY005",
        "database_url_with_creds",
        "high",
        re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^:\s'\"]+:[^@\s'\"]{4,}@[^/\s'\"]+"),
        "Remove hardcoded database credentials from connection URIs and supply DATABASE_URL via secrets.",
    ),
    (
        "SEC-KEY006",
        "hardcoded_secret_assignment",
        "high",
        re.compile(
            r"""(?i)\b(?:api_key|secret_key|jwt_secret|client_secret|access_token|auth_token|db_password|admin_password)\b\s*[:=]\s*['"]([^'"\n]{10,})['"]"""
        ),
        "Replace hardcoded secrets with environment variable configuration and rotate exposed credentials.",
    ),
]

_PLACEHOLDER_MARKERS = (
    "example",
    "placeholder",
    "changeme",
    "your_",
    "replace_me",
    "dummy",
    "redacted",
    "xxxx",
    "****",
)


def redact_secret_value(raw: str) -> str:
    """Mask a raw secret string so full credentials NEVER appear in logs, prompts, or reports."""
    val = (raw or "").strip()
    if not val:
        return "[REDACTED]"
    if "BEGIN" in val and "PRIVATE KEY" in val:
        return "[REDACTED_PRIVATE_KEY]"
    if "://" in val and "@" in val:
        scheme_rest = val.split("://", 1)
        after_at = scheme_rest[1].split("@", 1)[1]
        return f"{scheme_rest[0]}://[REDACTED_CREDS]@{after_at}"
    if len(val) <= 8:
        return "[REDACTED_SECRET]"
    return f"{val[:4]}...****...{val[-2:]}"


def _redact_line_match(line: str, pattern: re.Pattern[str]) -> str:
    def _repl(m: re.Match[str]) -> str:
        if m.lastindex and m.group(1):
            return m.group(0).replace(m.group(1), redact_secret_value(m.group(1)))
        return redact_secret_value(m.group(0))

    masked = pattern.sub(_repl, line.strip())
    return masked[:200]


def scan_files_for_secrets(files_map: dict[str, str]) -> list[SecretScanFinding]:
    """Scan repository source & config files for exposed secrets with strict redaction."""
    findings: list[SecretScanFinding] = []
    seen: set[tuple[str, int, str]] = set()

    for rel_path, content in files_map.items():
        if not content:
            continue
        lower_path = rel_path.lower()
        # Skip test fixture examples of secrets only by reducing false-positives on obvious placeholders
        is_example_template = lower_path.endswith((".example", ".sample", ".template"))

        for line_no, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            for rule_id, secret_type, severity, pattern, recommendation in _SECRET_PATTERNS:
                m = pattern.search(line)
                if not m:
                    continue
                captured = m.group(1) if (m.lastindex and m.group(1)) else m.group(0)
                if rule_id == "SEC-KEY005" and "://" in captured and "@" in captured:
                    creds_part = captured.split("://", 1)[1].split("@", 1)[0]
                    check_target = creds_part.split(":", 1)[1].lower() if ":" in creds_part else creds_part.lower()
                else:
                    check_target = captured.lower()
                if any(ph in check_target for ph in _PLACEHOLDER_MARKERS) or is_example_template:
                    continue
                if rule_id == "SEC-KEY006" and (
                    "os.environ" in line or "process.env" in line or "getenv" in line
                ):
                    continue
                key = (rel_path, line_no, rule_id)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    SecretScanFinding(
                        rule_id=rule_id,
                        secret_type=secret_type,
                        severity=severity,
                        file_path=rel_path,
                        line=line_no,
                        redacted_preview=_redact_line_match(line, pattern),
                        recommendation=recommendation,
                    )
                )

    sev_rank = {"critical": 0, "high": 1, "medium": 2}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 3), f.file_path, f.line))
    return findings[:100]


@dataclass(frozen=True)
class DeclaredDependency:
    ecosystem: Literal["npm", "PyPI", "Go", "crates.io"]
    name: str
    version: str
    manifest_path: str


_REQ_PIN_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*(?:==|~=)\s*([0-9][A-Za-z0-9_.*+-]*)")


def _clean_npm_version(raw: str) -> str | None:
    cleaned = re.sub(r"^[\^~>=<\s]+", "", (raw or "").strip())
    if not cleaned or cleaned in {"*", "latest"} or cleaned.startswith(("workspace:", "file:", "git+", "http")):
        return None
    m = re.match(r"^(\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?)", cleaned)
    return m.group(1) if m else None


def extract_dependencies_from_manifests(manifest_contents: dict[str, str]) -> list[DeclaredDependency]:
    """Extract pinned or concrete package versions across package.json, lockfiles, and requirements."""
    deps: list[DeclaredDependency] = []
    seen: set[tuple[str, str, str]] = set()

    def _add(eco: Literal["npm", "PyPI", "Go", "crates.io"], name: str, version: str, path: str) -> None:
        key = (eco, name.lower(), version)
        if key not in seen:
            seen.add(key)
            deps.append(DeclaredDependency(ecosystem=eco, name=name, version=version, manifest_path=path))

    for path, content in manifest_contents.items():
        if not content:
            continue
        fname = PurePosixPath(path.lower()).name

        if fname == "package-lock.json":
            try:
                data = json.loads(content)
                packages = data.get("packages") if isinstance(data.get("packages"), dict) else {}
                for pkg_key, meta in packages.items():
                    if not isinstance(meta, dict) or not pkg_key or "node_modules/" not in pkg_key:
                        continue
                    pkg_name = pkg_key.split("node_modules/")[-1]
                    ver = str(meta.get("version") or "").strip()
                    if pkg_name and ver:
                        _add("npm", pkg_name, ver, path)
            except Exception:
                continue
        elif fname == "package.json":
            try:
                data = json.loads(content)
                if not isinstance(data, dict):
                    continue
                combined = {
                    **(data.get("dependencies") if isinstance(data.get("dependencies"), dict) else {}),
                    **(data.get("devDependencies") if isinstance(data.get("devDependencies"), dict) else {}),
                }
                for name, raw_ver in combined.items():
                    if isinstance(raw_ver, str):
                        ver = _clean_npm_version(raw_ver)
                        if ver:
                            _add("npm", str(name), ver, path)
            except Exception:
                continue
        elif "requirements" in fname and fname.endswith(".txt"):
            for line in content.splitlines():
                stripped = line.split("#", 1)[0].strip()
                if not stripped:
                    continue
                m = _REQ_PIN_RE.match(stripped)
                if m:
                    _add("PyPI", m.group(1), m.group(2), path)

    return deps


def _map_osv_severity(vuln: dict[str, Any]) -> Literal["critical", "high", "medium", "low"]:
    db_spec = vuln.get("database_specific") if isinstance(vuln.get("database_specific"), dict) else {}
    raw_sev = str(db_spec.get("severity") or "").upper()
    if raw_sev == "CRITICAL":
        return "critical"
    if raw_sev == "HIGH":
        return "high"
    if raw_sev in {"MODERATE", "MEDIUM"}:
        return "medium"
    if raw_sev == "LOW":
        return "low"
    return "high"


def query_osv_vulnerabilities(
    deps: list[DeclaredDependency],
    *,
    timeout: float = 12.0,
    max_queries: int = 100,
) -> tuple[list[DependencyVulnerabilityFinding], str | None]:
    """Query OSV batch API for real CVE/GHSA advisories; returns (findings, warning_note)."""
    target_deps = deps[:max_queries]
    if not target_deps:
        return [], None

    payload = {
        "queries": [
            {
                "version": d.version,
                "package": {"name": d.name, "ecosystem": d.ecosystem},
            }
            for d in target_deps
        ]
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(OSV_QUERYBATCH_URL, json=payload)
            if resp.status_code >= 400:
                return [], f"OSV vulnerability lookup returned HTTP {resp.status_code}; dependency advisories incomplete."
            data = resp.json()
    except Exception as exc:
        return [], f"Live OSV advisory lookup unavailable ({exc}); dependency CVEs could not be verified online."

    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return [], None

    findings: list[DependencyVulnerabilityFinding] = []
    for dep, entry in zip(target_deps, results):
        if not isinstance(entry, dict):
            continue
        vulns = entry.get("vulns") or []
        for vuln in vulns[:5]:
            if not isinstance(vuln, dict):
                continue
            adv_id = str(vuln.get("id") or "OSV-ADVISORY")
            aliases = [str(a) for a in (vuln.get("aliases") or []) if a]
            display_id = next((a for a in aliases if a.startswith("CVE-")), adv_id)
            fixed_ver: str | None = None
            for aff in vuln.get("affected") or []:
                if not isinstance(aff, dict):
                    continue
                for rng in aff.get("ranges") or []:
                    if not isinstance(rng, dict):
                        continue
                    for ev in rng.get("events") or []:
                        if isinstance(ev, dict) and ev.get("fixed"):
                            fixed_ver = str(ev["fixed"])
                            break
                    if fixed_ver:
                        break
                if fixed_ver:
                    break

            findings.append(
                DependencyVulnerabilityFinding(
                    package_name=dep.name,
                    installed_version=dep.version,
                    ecosystem=dep.ecosystem,
                    advisory_id=display_id,
                    severity=_map_osv_severity(vuln),
                    summary=str(vuln.get("summary") or vuln.get("details") or "Known security vulnerability reported by OSV.")[:300],
                    fixed_version=fixed_ver,
                    manifest_path=dep.manifest_path,
                    source="osv_api",
                )
            )

    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 4), f.package_name))
    return findings[:100], None


def _check_posture_patterns(files_map: dict[str, str]) -> list[SecurityPostureFinding]:
    findings: list[SecurityPostureFinding] = []

    # 1. Reuse existing web/Node security rules from explorer.py
    for f in scan_web_and_node_security(files_map):
        sev: Literal["critical", "high", "medium", "low"] = (
            "high" if f.severity == Severity.ERROR else ("medium" if f.severity == Severity.WARNING else "low")
        )
        findings.append(
            SecurityPostureFinding(
                rule_id=f.rule_id or "SEC-WEB",
                severity=sev,
                category="sast",
                file_path=f.file,
                line=max(1, int(f.line or 1)),
                title=f.message[:140],
                detail=f.message,
                recommendation=f.suggestion or "Harden this pattern according to security best practices.",
            )
        )

    # 2. Reuse BanditAgent for Python files via synthetic diff
    py_map = {p: c for p, c in files_map.items() if p.lower().endswith(".py") and c.strip()}
    if py_map:
        try:
            diff_files = build_synthetic_diff_files(py_map)
            for bf in BanditAgent().review(diff_files):
                sev = "high" if bf.severity == Severity.ERROR else ("medium" if bf.severity == Severity.WARNING else "low")
                findings.append(
                    SecurityPostureFinding(
                        rule_id=bf.rule_id or "BANDIT",
                        severity=sev,
                        category="sast",
                        file_path=bf.file,
                        line=max(1, int(bf.line or 1)),
                        title=bf.message[:140],
                        detail=bf.message,
                        recommendation=bf.suggestion or "Resolve Bandit static security finding.",
                    )
                )
        except Exception as exc:
            logger.debug("BanditAgent pass in security audit skipped: %s", exc)

    # 3. Additional posture checks: CORS wildcards, TLS verify=False, Dockerfile root
    for rel_path, content in files_map.items():
        if not content:
            continue
        lower_path = rel_path.lower()
        name = PurePosixPath(lower_path).name

        if re.search(r"allow_origins\s*=\s*\[\s*['\"]\*['\"]\s*\][\s\S]{0,160}allow_credentials\s*=\s*True", content):
            findings.append(
                SecurityPostureFinding(
                    rule_id="SEC-CORS001",
                    severity="high",
                    category="cors",
                    file_path=rel_path,
                    line=1,
                    title="Permissive CORS wildcard combined with allow_credentials=True",
                    detail="Combining wildcard origins with credentials weakens cross-origin boundary protections.",
                    recommendation="Specify explicit trusted origins in CORS configuration instead of '*'.",
                )
            )
        if re.search(r"\bverify\s*=\s*False\b", content):
            line_no = next((i for i, ln in enumerate(content.splitlines(), 1) if "verify" in ln and "False" in ln), 1)
            findings.append(
                SecurityPostureFinding(
                    rule_id="SEC-TLS001",
                    severity="high",
                    category="sast",
                    file_path=rel_path,
                    line=line_no,
                    title="TLS certificate verification disabled (`verify=False`)",
                    detail="Disabling TLS certificate validation exposes outbound HTTPS traffic to MitM attacks.",
                    recommendation="Remove `verify=False` and supply trusted CA certificates instead.",
                )
            )
        if name.startswith("dockerfile"):
            if "USER " not in content:
                findings.append(
                    SecurityPostureFinding(
                        rule_id="SEC-DOCKER001",
                        severity="medium",
                        category="container",
                        file_path=rel_path,
                        line=1,
                        title="Container image lacks explicit non-root `USER` instruction",
                        detail="Running container workloads as default root increases blast radius if compromised.",
                        recommendation="Create and switch to a non-root user (`USER appuser`) before `CMD`/`ENTRYPOINT`.",
                    )
                )
            if re.search(r"(?i)^\s*(?:COPY|ADD)\s+\.env\b", content, re.MULTILINE):
                findings.append(
                    SecurityPostureFinding(
                        rule_id="SEC-DOCKER002",
                        severity="high",
                        category="exposure",
                        file_path=rel_path,
                        line=1,
                        title="Dockerfile copies `.env` file directly into image layer",
                        detail="Baking `.env` secrets into Docker layers permanently persists credentials in image history.",
                        recommendation="Remove `.env` from Docker build context via `.dockerignore` and inject env vars at runtime.",
                    )
                )

    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 4), f.file_path, f.line))
    return findings[:100]


def run_security_audit(
    files_map: dict[str, str],
    *,
    manifest_contents: dict[str, str] | None = None,
    check_online_osv: bool = True,
) -> SecurityAuditReport:
    """Run complete secret scanning, dependency CVE auditing, and static security posture checks."""
    combined_manifests = dict(manifest_contents or {})
    for p, content in files_map.items():
        if p not in combined_manifests:
            fname = PurePosixPath(p.lower()).name
            if fname in {"package.json", "package-lock.json", "pyproject.toml"} or (
                "requirements" in fname and fname.endswith(".txt")
            ):
                combined_manifests[p] = content

    secret_findings = scan_files_for_secrets(files_map)
    posture_findings = _check_posture_patterns(files_map)

    deps = extract_dependencies_from_manifests(combined_manifests)
    notes: list[str] = []
    vuln_findings: list[DependencyVulnerabilityFinding] = []
    dep_source = "none"

    if deps and check_online_osv:
        vuln_findings, osv_note = query_osv_vulnerabilities(deps)
        dep_source = "osv_api" if osv_note is None else "osv_unavailable"
        if osv_note:
            notes.append(osv_note)
    elif deps:
        dep_source = "inventory_only"
        notes.append("Online OSV advisory lookup was disabled; dependency inventory extracted only.")

    all_severities = (
        [f.severity for f in secret_findings]
        + [f.severity for f in vuln_findings]
        + [f.severity for f in posture_findings]
    )
    crit = sum(1 for s in all_severities if s == "critical")
    high = sum(1 for s in all_severities if s == "high")
    med = sum(1 for s in all_severities if s == "medium")
    low = sum(1 for s in all_severities if s == "low")

    status: Literal["COMPLETED", "PARTIAL", "FAILED"] = (
        "PARTIAL" if notes and deps and dep_source == "osv_unavailable" else "COMPLETED"
    )

    return SecurityAuditReport(
        status=status,
        files_scanned=len(files_map),
        dependencies_checked=len(deps),
        dependency_audit_source=dep_source,
        secret_findings=secret_findings,
        vulnerability_findings=vuln_findings,
        posture_findings=posture_findings,
        critical_count=crit,
        high_count=high,
        medium_count=med,
        low_count=low,
        notes=notes,
    )
