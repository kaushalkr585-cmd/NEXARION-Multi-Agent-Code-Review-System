"""Isolated temporary workspace management and hardened command execution."""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from code_review.github.access_guard import sanitize_audit_text
from code_review.github.service import GitHubService, is_sensitive_repo_path

logger = logging.getLogger(__name__)

MAX_EXTRACT_FILES = 15_000
MAX_EXTRACT_BYTES = 250 * 1024 * 1024

# Explicit allowlist of safe environment keys exposed to sandboxed build/audit subprocesses.
_ALLOWED_ENV_KEYS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "LANG",
    "LC_ALL",
    "TZ",
)


def build_sanitized_env(
    sandbox_root: Path,
    *,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Construct a minimal, secret-free subprocess environment isolated to sandbox_root."""
    home_dir = sandbox_root / ".sandbox_home"
    tmp_dir = sandbox_root / ".sandbox_tmp"
    home_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    env: dict[str, str] = {}
    for key in _ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val:
            env[key] = val

    env.update(
        {
            "HOME": str(home_dir),
            "USERPROFILE": str(home_dir),
            "TMP": str(tmp_dir),
            "TEMP": str(tmp_dir),
            "TMPDIR": str(tmp_dir),
            "npm_config_cache": str(sandbox_root / ".npm_cache"),
            "npm_config_update_notifier": "false",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "NODE_ENV": "production",
            "CI": "true",
            "NEXT_TELEMETRY_DISABLED": "1",
            "DISABLE_OPENCOLLECTIVE": "1",
        }
    )
    if extra:
        for k, v in extra.items():
            if not k or any(
                sec in k.upper()
                for sec in ("TOKEN", "SECRET", "PASSWORD", "KEY", "DATABASE_URL", "PRIVATE")
            ):
                continue
            env[k] = str(v)
    return env


def resolve_sandbox_subpath(sandbox_root: Path, relative_path: str) -> Path:
    """Resolve a repository subpath safely, guaranteeing containment within sandbox_root."""
    root_resolved = sandbox_root.resolve()
    clean = (relative_path or ".").replace("\\", "/").strip()
    if clean in ("", "."):
        return root_resolved
    target = (root_resolved / clean).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Sandbox path traversal rejected: {relative_path}") from exc
    return target


def extract_tarball_safely(
    archive_bytes: bytes,
    dest_dir: Path,
    *,
    max_files: int = MAX_EXTRACT_FILES,
    max_bytes: int = MAX_EXTRACT_BYTES,
) -> dict[str, Any]:
    """Extract a GitHub gzipped tarball safely with ZipSlip, symlink, and sensitive-file protection."""
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)

    extracted_files = 0
    extracted_bytes = 0
    skipped_sensitive = 0
    skipped_links = 0

    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        members = tf.getmembers()
        # Strip GitHub's single top-level wrapper folder (e.g. `owner-repo-sha/`)
        first_parts = {
            PurePosixPath(m.name).parts[0]
            for m in members
            if m.name and PurePosixPath(m.name).parts and m.name != "."
        }
        strip_prefix = len(first_parts) == 1

        for member in members:
            if member.issym() or member.islnk() or member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                skipped_links += 1
                continue
            parts = PurePosixPath(member.name.replace("\\", "/")).parts
            if strip_prefix and len(parts) > 1:
                parts = parts[1:]
            elif strip_prefix and len(parts) == 1:
                continue
            if not parts or any(p in ("", ".", "..") for p in parts) or parts[0].startswith("/"):
                continue

            rel_posix = "/".join(parts)
            if rel_posix.startswith(".git/") or rel_posix == ".git":
                continue
            if is_sensitive_repo_path(rel_posix):
                skipped_sensitive += 1
                continue

            target = (dest_resolved / rel_posix).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError:
                continue

            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isreg():
                continue

            extracted_files += 1
            if extracted_files > max_files:
                raise ValueError(f"Repository archive exceeded maximum extracted file count ({max_files}).")
            extracted_bytes += max(0, int(member.size))
            if extracted_bytes > max_bytes:
                raise ValueError(f"Repository archive exceeded maximum uncompressed byte limit ({max_bytes}).")

            target.parent.mkdir(parents=True, exist_ok=True)
            src_fh = tf.extractfile(member)
            if src_fh is None:
                continue
            with src_fh, open(target, "wb") as out_fh:
                shutil.copyfileobj(src_fh, out_fh)

    return {
        "extracted_files": extracted_files,
        "extracted_bytes": extracted_bytes,
        "skipped_sensitive": skipped_sensitive,
        "skipped_links": skipped_links,
    }


@dataclass
class CommandExecutionResult:
    command: str
    cwd: str
    exit_code: int | None
    timed_out: bool
    duration_ms: int
    stdout: str
    stderr: str

    @property
    def combined_output(self) -> str:
        joined = "\n".join(part for part in (self.stdout.strip(), self.stderr.strip()) if part)
        return sanitize_audit_text(joined, max_len=24_000)


def run_sandboxed_command(
    args: list[str],
    *,
    cwd: Path,
    sandbox_root: Path,
    timeout_seconds: int = 180,
    extra_env: dict[str, str] | None = None,
) -> CommandExecutionResult:
    """Execute a command strictly inside sandbox_root using shell=False and sanitized environment."""
    resolved_cwd = cwd.resolve()
    resolved_root = sandbox_root.resolve()
    try:
        resolved_cwd.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"Refusing to run command outside sandbox: {cwd}") from exc

    env = build_sanitized_env(resolved_root, extra=extra_env)
    cmd_str = " ".join(args)
    started = time.perf_counter()

    try:
        proc = subprocess.run(
            args,
            cwd=str(resolved_cwd),
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
        duration_ms = int((time.perf_counter() - started) * 1000)
        return CommandExecutionResult(
            command=cmd_str,
            cwd=str(resolved_cwd),
            exit_code=proc.returncode,
            timed_out=False,
            duration_ms=duration_ms,
            stdout=sanitize_audit_text(proc.stdout or "", max_len=16_000),
            stderr=sanitize_audit_text(proc.stderr or "", max_len=16_000),
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        stdout_txt = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr_txt = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CommandExecutionResult(
            command=cmd_str,
            cwd=str(resolved_cwd),
            exit_code=None,
            timed_out=True,
            duration_ms=duration_ms,
            stdout=sanitize_audit_text(stdout_txt, max_len=12_000),
            stderr=sanitize_audit_text(stderr_txt or f"Command timed out after {timeout_seconds}s", max_len=12_000),
        )


class IsolatedAuditWorkspace:
    """Manages an ephemeral temporary sandbox directory for isolated repository builds/audits."""

    def __init__(self, *, prefix: str = "nexarion_audit_", retain_dir: bool = False) -> None:
        self.base_dir = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
        self.repo_dir = (self.base_dir / "repo").resolve()
        self.repo_dir.mkdir(parents=True, exist_ok=True)
        self.retain_dir = retain_dir
        self.extract_stats: dict[str, Any] = {}

    def __enter__(self) -> IsolatedAuditWorkspace:
        return self

    def __exit__(self, *args: Any) -> None:
        if not self.retain_dir:
            self.cleanup()

    def materialize_from_github(
        self,
        service: GitHubService,
        owner: str,
        repo: str,
        *,
        ref: str | None = None,
    ) -> dict[str, Any]:
        archive_bytes = service.download_repository_archive(owner, repo, ref=ref)
        self.extract_stats = extract_tarball_safely(archive_bytes, self.repo_dir)
        return self.extract_stats

    def materialize_from_local_dir(self, source_dir: Path) -> dict[str, Any]:
        """Stage a copy of a local directory (excluding .git and sensitive files) into the sandbox."""
        src = source_dir.resolve()
        copied = 0
        for item in src.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(src).as_posix()
            if rel.startswith(".git/") or rel == ".git" or is_sensitive_repo_path(rel):
                continue
            if "node_modules/" in rel:
                # Copy pre-staged node_modules safely in test/fixture mode only when regular file
                pass
            target = (self.repo_dir / rel).resolve()
            target.relative_to(self.repo_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            copied += 1
        self.extract_stats = {"extracted_files": copied, "extracted_bytes": 0, "skipped_sensitive": 0}
        return self.extract_stats

    def cleanup(self) -> None:
        try:
            shutil.rmtree(self.base_dir, ignore_errors=True)
        except Exception as exc:
            logger.debug("Cleanup warning for %s: %s", self.base_dir, exc)
