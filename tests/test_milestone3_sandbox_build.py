"""Milestone 3 tests for isolated sandbox security, tarball extraction, and build runner."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

from code_review.audit import (
    IsolatedAuditWorkspace,
    RuntimeEnvironmentCapabilities,
    WorkspaceBuildTarget,
    execute_repository_builds_in_workspace,
    probe_runtime_capabilities,
    run_target_build,
    scan_build_output_directory,
)
from code_review.audit.models import ProjectIntelligenceReport
from code_review.audit.sandbox import (
    build_sanitized_env,
    extract_tarball_safely,
    resolve_sandbox_subpath,
    run_sandboxed_command,
)


def _make_tar_gz(entries: dict[str, bytes], *, symlinks: list[tuple[str, str]] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        for link_name, target in (symlinks or []):
            sinfo = tarfile.TarInfo(name=link_name)
            sinfo.type = tarfile.SYMTYPE
            sinfo.linkname = target
            tf.addfile(sinfo)
    return buf.getvalue()


class TestSandboxSecurityControls:
    def test_sanitized_env_strips_all_secrets(self, tmp_path: Path) -> None:
        secret_vars = {
            "DATABASE_URL": "postgres://user:pass@localhost/db",
            "JWT_SECRET": "super_jwt_secret",
            "GITHUB_TOKEN": "ghp_secret_value",
            "NVIDIA_API_KEY": "nvapi-secret",
            "AWS_SECRET_ACCESS_KEY": "aws_secret",
        }
        with patch.dict(os.environ, secret_vars, clear=False):
            env = build_sanitized_env(
                tmp_path,
                extra={"SAFE_FLAG": "1", "MY_API_KEY": "should_be_stripped"},
            )

        for k in secret_vars:
            assert k not in env
        assert "MY_API_KEY" not in env
        assert env["SAFE_FLAG"] == "1"
        assert env["NODE_ENV"] == "production"
        assert Path(env["HOME"]).resolve().is_relative_to(tmp_path.resolve())

    def test_tarball_extraction_blocks_zipslip_symlinks_and_sensitive_files(self, tmp_path: Path) -> None:
        raw = _make_tar_gz(
            {
                "owner-repo-123/README.md": b"# Hello",
                "owner-repo-123/.env": b"SECRET=123",
                "owner-repo-123/.git/config": b"[core]",
                "owner-repo-123/../../evil.txt": b"pwned",
                "owner-repo-123/src/app.ts": b"export const x = 1;",
            },
            symlinks=[("owner-repo-123/bad_link", "/etc/passwd")],
        )
        dest = tmp_path / "repo"
        stats = extract_tarball_safely(raw, dest)

        assert (dest / "README.md").is_file()
        assert (dest / "src" / "app.ts").is_file()
        assert not (dest / ".env").exists()
        assert not (dest / ".git").exists()
        assert not (dest / "bad_link").exists()
        assert not (tmp_path / "evil.txt").exists()
        assert stats["skipped_sensitive"] >= 1
        assert stats["skipped_links"] >= 1

    def test_resolve_subpath_and_timeout_guard(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            resolve_sandbox_subpath(tmp_path, "../../etc/passwd")

        with pytest.raises(ValueError):
            run_sandboxed_command(["echo", "hi"], cwd=tmp_path.parent, sandbox_root=tmp_path)

        timeout_res = run_sandboxed_command(
            [sys.executable, "-c", "import time; time.sleep(3)"],
            cwd=tmp_path,
            sandbox_root=tmp_path,
            timeout_seconds=1,
        )
        assert timeout_res.timed_out is True
        assert timeout_res.exit_code is None


class TestProductionBuildRunner:
    def test_skipped_when_node_unavailable(self, tmp_path: Path) -> None:
        target = WorkspaceBuildTarget(
            root_path="frontend",
            ecosystem="node",
            package_manager="npm",
            bundler="vite",
            manifest_path="frontend/package.json",
            has_build_script=True,
        )
        rt = RuntimeEnvironmentCapabilities(node_available=False, npm_available=False)
        res = run_target_build(tmp_path, tmp_path, target, runtime=rt)
        assert res.status == "SKIPPED"
        assert "unavailable" in (res.skipped_reason or "").lower()

    def test_real_isolated_npm_build_and_artifact_scan(self) -> None:
        if not shutil.which("node") or not shutil.which("npm"):
            pytest.skip("Node.js/npm not installed on this machine")

        runtime = probe_runtime_capabilities()
        with IsolatedAuditWorkspace() as ws:
            fe_dir = ws.repo_dir / "frontend"
            (fe_dir / "node_modules").mkdir(parents=True, exist_ok=True)
            (fe_dir / "build_script.mjs").write_text(
                (
                    "import fs from 'fs';\n"
                    "import path from 'path';\n"
                    "fs.mkdirSync('dist/assets', { recursive: true });\n"
                    "fs.writeFileSync('dist/index.html', '<html><body>Hi</body></html>');\n"
                    "fs.writeFileSync('dist/assets/index.js', 'console.log(\"hello\");'.repeat(40));\n"
                    "fs.writeFileSync('dist/assets/style.css', 'body{color:#fff}'.repeat(10));\n"
                    "fs.writeFileSync('dist/assets/index.js.map', '{}');\n"
                ),
                encoding="utf-8",
            )
            pkg = {
                "name": "demo-fe",
                "scripts": {"build": "node build_script.mjs"},
                "dependencies": {"react": "^18.0.0"},
            }
            (fe_dir / "package.json").write_text(json.dumps(pkg), encoding="utf-8")

            target = WorkspaceBuildTarget(
                root_path="frontend",
                ecosystem="node",
                package_manager="npm",
                bundler="vite",
                manifest_path="frontend/package.json",
                scripts=pkg["scripts"],
                has_build_script=True,
            )
            intel = ProjectIntelligenceReport(
                repository="octo/demo",
                branch="main",
                build_targets=[target],
                runtime=runtime,
            )

            summary = execute_repository_builds_in_workspace(ws, intel)
            assert summary.overall_status == "SUCCESS"
            assert len(summary.targets) == 1
            t_res = summary.targets[0]
            assert t_res.status == "SUCCESS"
            assert t_res.output_dir == "dist"
            assert t_res.total_artifacts == 4
            assert t_res.js_bytes > 0
            assert t_res.css_bytes > 0
            assert t_res.total_gzip_bytes > 0
            assert t_res.sourcemap_count == 1
            ws_base = ws.base_dir

        # Ephemeral workspace cleaned up cleanly on context exit
        assert not ws_base.exists()

    def test_failed_build_captures_errors(self, tmp_path: Path) -> None:
        if not shutil.which("node") or not shutil.which("npm"):
            pytest.skip("Node.js/npm not installed on this machine")

        runtime = probe_runtime_capabilities()
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "fail.mjs").write_text(
            "console.error('error TS2322: Type mismatch'); process.exit(2);\n",
            encoding="utf-8",
        )
        pkg = {"name": "fail-fe", "scripts": {"build": "node fail.mjs"}}
        (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")

        target = WorkspaceBuildTarget(
            root_path=".",
            ecosystem="node",
            package_manager="npm",
            bundler="tsc",
            manifest_path="package.json",
            scripts=pkg["scripts"],
            has_build_script=True,
        )
        res = run_target_build(tmp_path, tmp_path, target, runtime=runtime)
        assert res.status == "FAILED"
        assert any("TS2322" in e for e in res.errors)

    def test_scan_build_output_empty_returns_zeros(self, tmp_path: Path) -> None:
        out_dir, artifacts, metrics = scan_build_output_directory(tmp_path)
        assert out_dir is None
        assert artifacts == []
        assert metrics["total_size_bytes"] == 0
