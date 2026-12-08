"""Milestone 5 tests for JavaScript/Vite/Next/Webpack bundle analysis."""

from __future__ import annotations

import json

from code_review.audit import (
    BuildArtifactFile,
    ProjectIntelligenceReport,
    RepositoryBuildSummary,
    TargetBuildResult,
    WorkspaceBuildTarget,
    analyze_bundle_for_target,
    analyze_repository_bundles,
)


class TestBundleAnalyzer:
    def test_measured_build_artifacts_detect_oversized_sourcemaps_and_single_bundle(self) -> None:
        build_res = TargetBuildResult(
            root_path="frontend",
            ecosystem="node",
            package_manager="npm",
            bundler="vite",
            status="SUCCESS",
            output_dir="dist",
            total_artifacts=3,
            total_size_bytes=420_000,
            total_gzip_bytes=120_000,
            js_bytes=360_000,
            css_bytes=40_000,
            sourcemap_count=1,
            artifacts=[
                BuildArtifactFile(
                    relative_path="assets/index-abc123.js",
                    size_bytes=360_000,
                    gzip_size_bytes=105_000,
                    extension=".js",
                    asset_type="js",
                ),
                BuildArtifactFile(
                    relative_path="assets/index-abc123.css",
                    size_bytes=40_000,
                    gzip_size_bytes=9_000,
                    extension=".css",
                    asset_type="css",
                ),
                BuildArtifactFile(
                    relative_path="assets/index-abc123.js.map",
                    size_bytes=20_000,
                    gzip_size_bytes=6_000,
                    extension=".map",
                    asset_type="sourcemap",
                ),
            ],
        )
        pkg_json = json.dumps(
            {
                "dependencies": {
                    "react": "^18.3.1",
                    "moment": "^2.30.0",
                    "dayjs": "^1.11.0",
                }
            }
        )
        src_files = {"frontend/src/App.tsx": "import moment from 'moment';\nexport const App = () => null;\n"}

        report = analyze_bundle_for_target(
            target_root="frontend",
            bundler="vite",
            build_result=build_res,
            package_json_text=pkg_json,
            source_files=src_files,
        )

        assert report.status == "COMPLETED"
        assert report.measurement_mode == "measured_build_artifacts"
        assert report.total_js_bytes == 360_000
        assert report.total_css_bytes == 40_000
        assert report.oversized_chunk_count == 1
        assert report.sourcemap_count == 1
        assert report.code_splitting_detected is False

        rule_ids = {f.rule_id for f in report.findings}
        assert {"BND-SIZE001", "BND-MAP001", "BND-SPLIT001", "BND-HEAVY001", "BND-DUP001", "BND-TREE001"} <= rule_ids

    def test_static_manifest_only_fallback_when_build_skipped(self) -> None:
        target = WorkspaceBuildTarget(
            root_path=".",
            ecosystem="node",
            package_manager="npm",
            bundler="next",
            manifest_path="package.json",
            has_build_script=True,
        )
        intel = ProjectIntelligenceReport(
            repository="org/next-app",
            branch="main",
            build_targets=[target],
        )
        build_summary = RepositoryBuildSummary(
            repository="org/next-app",
            branch="main",
            overall_status="SKIPPED",
            targets=[
                TargetBuildResult(
                    root_path=".",
                    bundler="next",
                    status="SKIPPED",
                    skipped_reason="Node unavailable",
                )
            ],
        )
        manifests = {
            "package.json": json.dumps({"dependencies": {"next": "^15.0.0", "lodash": "^4.17.21"}})
        }
        src = {"src/app/page.tsx": "import dynamic from 'next/dynamic';\n"}

        report = analyze_repository_bundles(
            intel,
            build_summary=build_summary,
            manifest_contents=manifests,
            source_files=src,
        )
        assert report.status == "PARTIAL"
        assert report.measurement_mode == "static_manifest_only"
        assert report.bundler == "next"
        assert report.code_splitting_detected is True
        assert report.dynamic_import_count == 1
        assert report.heavy_dependencies_detected[0]["package"] == "lodash"
