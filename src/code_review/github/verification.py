"""Four-stage file verification tracker and mandatory coverage validation gate."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from code_review.github.discovery import LAYER_NAMES, classify_file_layer, is_manifest_path


class FileStage(str, Enum):
    """Strict progression stages for repository files during inspection."""

    DISCOVERED = "DISCOVERED"
    RETRIEVED = "RETRIEVED"
    INSPECTED = "INSPECTED"
    ANALYSED = "ANALYSED"


_STAGE_ORDER: dict[FileStage, int] = {
    FileStage.DISCOVERED: 1,
    FileStage.RETRIEVED: 2,
    FileStage.INSPECTED: 3,
    FileStage.ANALYSED: 4,
}


class InspectionStatus(str, Enum):
    """Lifecycle status of an end-to-end repository inspection."""

    DISCOVERING = "DISCOVERING"
    DISCOVERED = "DISCOVERED"
    RETRIEVING = "RETRIEVING"
    BUILDING_CONTEXT = "BUILDING_CONTEXT"
    ANALYSING = "ANALYSING"
    VALIDATING_COVERAGE = "VALIDATING_COVERAGE"
    PARTIALLY_INSPECTED = "PARTIALLY_INSPECTED"
    FULLY_INSPECTED = "FULLY_INSPECTED"
    FAILED = "FAILED"


@dataclass
class FileVerificationRecord:
    path: str
    layer: str
    stage: FileStage = FileStage.DISCOVERED
    blob_sha: str = ""
    size: int = 0
    is_manifest: bool = False
    retrieved_chars: int = 0
    truncated: bool = False
    error: str | None = None
    excluded_reason: str | None = None
    agents_applied: list[str] = field(default_factory=list)


class FileVerificationTracker:
    """Tracks every repository path across DISCOVERED -> RETRIEVED -> INSPECTED -> ANALYSED."""

    def __init__(self, repository: str, branch: str, commit_sha: str | None = None) -> None:
        self.repository = repository
        self.branch = branch
        self.commit_sha = commit_sha
        self.records: dict[str, FileVerificationRecord] = {}
        self.excluded: dict[str, str] = {}
        self.excluded_summary: dict[str, int] = {}

    @staticmethod
    def _norm(path: str) -> str:
        return path.replace("\\", "/").strip("/")

    def _ensure_record(
        self,
        path: str,
        *,
        blob_sha: str = "",
        size: int = 0,
    ) -> FileVerificationRecord:
        norm = self._norm(path)
        rec = self.records.get(norm)
        if rec is None:
            rec = FileVerificationRecord(
                path=norm,
                layer=classify_file_layer(norm),
                stage=FileStage.DISCOVERED,
                blob_sha=blob_sha,
                size=size,
                is_manifest=is_manifest_path(norm),
            )
            self.records[norm] = rec
        else:
            if blob_sha and not rec.blob_sha:
                rec.blob_sha = blob_sha
            if size and not rec.size:
                rec.size = size
        return rec

    def record_discovered(self, entries: list[dict[str, Any]]) -> None:
        for entry in entries:
            if entry.get("type", "blob") != "blob":
                continue
            path = str(entry.get("path") or "").strip()
            if not path:
                continue
            self._ensure_record(
                path,
                blob_sha=str(entry.get("sha") or ""),
                size=int(entry.get("size") or 0),
            )

    def record_excluded(self, excluded_paths: list[dict[str, str]] | None, summary: dict[str, int] | None) -> None:
        if summary:
            for k, v in summary.items():
                self.excluded_summary[k] = int(v)
        if excluded_paths:
            for item in excluded_paths:
                p = self._norm(str(item.get("path") or ""))
                reason = str(item.get("reason") or "excluded")
                if p:
                    self.excluded[p] = reason

    def record_retrieved(
        self,
        path: str,
        *,
        content: str,
        blob_sha: str = "",
        size: int | None = None,
        truncated: bool = False,
    ) -> FileVerificationRecord:
        rec = self._ensure_record(
            path,
            blob_sha=blob_sha,
            size=size if size is not None else len(content),
        )
        if _STAGE_ORDER[rec.stage] < _STAGE_ORDER[FileStage.RETRIEVED]:
            rec.stage = FileStage.RETRIEVED
        rec.retrieved_chars = max(rec.retrieved_chars, len(content))
        rec.truncated = bool(truncated)
        rec.error = None
        return rec

    def record_retrieval_failure(self, path: str, reason: str) -> FileVerificationRecord:
        rec = self._ensure_record(path)
        rec.error = reason
        return rec

    def record_inspected(self, path: str) -> bool:
        """Advance a RETRIEVED file to INSPECTED. Rejects files not yet RETRIEVED."""
        norm = self._norm(path)
        rec = self.records.get(norm)
        if rec is None or _STAGE_ORDER[rec.stage] < _STAGE_ORDER[FileStage.RETRIEVED]:
            return False
        if _STAGE_ORDER[rec.stage] < _STAGE_ORDER[FileStage.INSPECTED]:
            rec.stage = FileStage.INSPECTED
        return True

    def record_analysed(self, path: str, agent_id: str) -> bool:
        """Advance an INSPECTED file to ANALYSED for the given agent. Rejects unretrieved files."""
        norm = self._norm(path)
        rec = self.records.get(norm)
        if rec is None or _STAGE_ORDER[rec.stage] < _STAGE_ORDER[FileStage.RETRIEVED]:
            return False
        # Inspect must precede analyse; only advance if already inspected or mark inspected when content exists.
        if _STAGE_ORDER[rec.stage] < _STAGE_ORDER[FileStage.INSPECTED]:
            rec.stage = FileStage.INSPECTED
        rec.stage = FileStage.ANALYSED
        if agent_id and agent_id not in rec.agents_applied:
            rec.agents_applied.append(agent_id)
        return True

    def is_stage_at_least(self, path: str, min_stage: FileStage) -> bool:
        rec = self.records.get(self._norm(path))
        if rec is None:
            return False
        return _STAGE_ORDER[rec.stage] >= _STAGE_ORDER[min_stage]

    def compute_stage_metrics(self) -> dict[str, Any]:
        """Compute accurate, non-conflated counts per stage and per architectural layer."""
        total_discovered = len(self.records)
        total_retrieved = 0
        total_inspected = 0
        total_analysed = 0
        failed_files: list[dict[str, str]] = []
        retrieved_files: list[str] = []
        inspected_files: list[str] = []
        analysed_files: list[str] = []
        uninspected_files: list[str] = []

        by_layer: dict[str, dict[str, int]] = {}
        for layer in LAYER_NAMES:
            by_layer[layer] = {
                "discovered": 0,
                "retrieved": 0,
                "inspected": 0,
                "analysed": 0,
                "failed": 0,
            }

        for rec in self.records.values():
            bucket = by_layer.setdefault(
                rec.layer,
                {"discovered": 0, "retrieved": 0, "inspected": 0, "analysed": 0, "failed": 0},
            )
            bucket["discovered"] += 1
            rank = _STAGE_ORDER[rec.stage]
            if rank >= _STAGE_ORDER[FileStage.RETRIEVED]:
                total_retrieved += 1
                bucket["retrieved"] += 1
                retrieved_files.append(rec.path)
            else:
                uninspected_files.append(rec.path)
            if rank >= _STAGE_ORDER[FileStage.INSPECTED]:
                total_inspected += 1
                bucket["inspected"] += 1
                inspected_files.append(rec.path)
            if rank >= _STAGE_ORDER[FileStage.ANALYSED]:
                total_analysed += 1
                bucket["analysed"] += 1
                analysed_files.append(rec.path)
            if rec.error:
                bucket["failed"] += 1
                failed_files.append({"path": rec.path, "error": rec.error})

        active_layers = {k: v for k, v in by_layer.items() if v["discovered"] > 0}
        return {
            "repository": self.repository,
            "branch": self.branch,
            "commit_sha": self.commit_sha,
            "total_discovered": total_discovered,
            "total_retrieved": total_retrieved,
            "total_inspected": total_inspected,
            "total_analysed": total_analysed,
            "total_failed": len(failed_files),
            "total_excluded": sum(self.excluded_summary.values()),
            "excluded_summary": dict(self.excluded_summary),
            "coverage_by_layer": active_layers,
            "retrieved_files": sorted(retrieved_files),
            "inspected_files": sorted(inspected_files),
            "analysed_files": sorted(analysed_files),
            "uninspected_files": sorted(uninspected_files),
            "failed_files": failed_files,
        }


# Application layers whose presence requires retrieved + analysed coverage for COMPLETE status.
_CORE_ANALYSED_LAYERS: tuple[str, ...] = (
    "Backend",
    "Frontend",
    "API",
    "Database",
    "AI/ML",
    "Infrastructure",
    "Tests",
)
_DOC_INSPECTED_LAYERS: tuple[str, ...] = ("Documentation",)


class CoverageValidationGate:
    """Validates whether repository inspection coverage satisfies COMPLETE, PARTIAL, or FAILED."""

    @staticmethod
    def validate(
        tracker: FileVerificationTracker,
        *,
        tree_truncated: bool = False,
        fallback_used: bool = False,
        readme_paths: list[str] | None = None,
        agent_errors: list[str] | None = None,
    ) -> dict[str, Any]:
        metrics = tracker.compute_stage_metrics()
        by_layer: dict[str, dict[str, int]] = metrics["coverage_by_layer"]
        warnings: list[str] = []
        missing_layers: list[str] = []
        partial_reasons: list[str] = []

        if metrics["total_discovered"] == 0:
            return {
                "status": "FAILED",
                "inspection_status": InspectionStatus.FAILED.value,
                "passed": False,
                "warnings": ["No repository files were discovered."],
                "missing_layers": [],
                "partial_reasons": ["No files discovered in repository tree."],
                "coverage_table": [],
                "metrics": metrics,
            }

        if metrics["total_retrieved"] == 0:
            return {
                "status": "FAILED",
                "inspection_status": InspectionStatus.FAILED.value,
                "passed": False,
                "warnings": ["Zero repository files were retrieved from GitHub."],
                "missing_layers": list(by_layer.keys()),
                "partial_reasons": ["No files could be retrieved from GitHub."],
                "coverage_table": [],
                "metrics": metrics,
            }

        if tree_truncated and not fallback_used:
            partial_reasons.append("GitHub tree API returned truncated=True without complete subtree resolution.")

        # Check every core application layer present in the repo.
        for layer in _CORE_ANALYSED_LAYERS:
            counts = by_layer.get(layer)
            if not counts or counts["discovered"] == 0:
                continue
            if counts["retrieved"] == 0 or counts["analysed"] == 0:
                missing_layers.append(layer)
                partial_reasons.append(
                    f"Detected {layer} layer ({counts['discovered']} files) has "
                    f"{counts['retrieved']} retrieved / {counts['analysed']} analysed."
                )

        # Documentation: if README/docs exist, at least one must be retrieved & inspected.
        for layer in _DOC_INSPECTED_LAYERS:
            counts = by_layer.get(layer)
            if not counts or counts["discovered"] == 0:
                continue
            if counts["retrieved"] == 0 or counts["inspected"] == 0:
                missing_layers.append(layer)
                partial_reasons.append(
                    f"Detected {layer} layer ({counts['discovered']} files) was not retrieved/inspected."
                )

        # Verify README explicitly if detected at root.
        for rp in (readme_paths or []):
            norm_rp = rp.replace("\\", "/").strip("/")
            if "/" not in norm_rp and not tracker.is_stage_at_least(norm_rp, FileStage.INSPECTED):
                partial_reasons.append(f"Root documentation file `{norm_rp}` was not retrieved/inspected.")

        if metrics["total_failed"] > 0:
            warnings.append(
                f"{metrics['total_failed']} file(s) failed to retrieve: "
                + ", ".join(f["path"] for f in metrics["failed_files"][:8])
            )

        if agent_errors:
            warnings.extend(agent_errors)
            if metrics["total_analysed"] == 0:
                partial_reasons.append("All analysis agents failed before producing verified file coverage.")

        if metrics["total_analysed"] == 0 and metrics["total_inspected"] == 0:
            status = "FAILED"
            inspection_status = InspectionStatus.FAILED.value
        elif partial_reasons or missing_layers:
            status = "PARTIAL"
            inspection_status = InspectionStatus.PARTIALLY_INSPECTED.value
        else:
            status = "COMPLETE"
            inspection_status = InspectionStatus.FULLY_INSPECTED.value

        coverage_table: list[dict[str, Any]] = []
        for layer in LAYER_NAMES:
            counts = by_layer.get(layer)
            if not counts:
                continue
            if counts["analysed"] > 0:
                layer_status = "ANALYSED"
            elif counts["inspected"] > 0:
                layer_status = "INSPECTED"
            elif counts["retrieved"] > 0:
                layer_status = "RETRIEVED"
            else:
                layer_status = "DISCOVERED_ONLY"
            coverage_table.append(
                {
                    "layer": layer,
                    "discovered": counts["discovered"],
                    "retrieved": counts["retrieved"],
                    "inspected": counts["inspected"],
                    "analysed": counts["analysed"],
                    "failed": counts["failed"],
                    "status": layer_status,
                }
            )

        return {
            "status": status,
            "inspection_status": inspection_status,
            "passed": status == "COMPLETE",
            "warnings": warnings,
            "missing_layers": missing_layers,
            "partial_reasons": partial_reasons,
            "coverage_table": coverage_table,
            "metrics": metrics,
        }

    @staticmethod
    def format_coverage_markdown(validation: dict[str, Any]) -> str:
        """Render the mandatory Markdown coverage verification table."""
        rows = validation.get("coverage_table", [])
        metrics = validation.get("metrics", {})
        status = validation.get("status", "UNKNOWN")
        lines = [
            f"### Inspection Coverage Verification (`{status}`)",
            "",
            "| Layer | Discovered | Retrieved | Inspected | Analysed | Failed | Status |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        for row in rows:
            lines.append(
                f"| {row['layer']} | {row['discovered']} | {row['retrieved']} | "
                f"{row['inspected']} | {row['analysed']} | {row['failed']} | `{row['status']}` |"
            )
        lines.append(
            f"| **Total** | **{metrics.get('total_discovered', 0)}** | "
            f"**{metrics.get('total_retrieved', 0)}** | "
            f"**{metrics.get('total_inspected', 0)}** | "
            f"**{metrics.get('total_analysed', 0)}** | "
            f"**{metrics.get('total_failed', 0)}** | **`{status}`** |"
        )
        excluded = metrics.get("excluded_summary") or {}
        if excluded:
            summary_bits = ", ".join(f"{k}: {v}" for k, v in sorted(excluded.items()))
            lines.append("")
            lines.append(f"Excluded paths ({metrics.get('total_excluded', 0)}): {summary_bits}")
        reasons = validation.get("partial_reasons") or []
        if reasons:
            lines.append("")
            lines.append("**Coverage notes / gaps:**")
            for r in reasons:
                lines.append(f"- {r}")
        return "\n".join(lines)
