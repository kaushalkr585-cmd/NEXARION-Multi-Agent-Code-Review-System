"""Milestone 7 tests for AST architecture, coupling, circular imports, and duplication audit."""

from __future__ import annotations

from code_review.audit import run_architecture_audit


class TestArchitectureAudit:
    def test_detects_python_and_js_cycles_duplicates_and_error_handling(self) -> None:
        dup_block = (
            "    total_score = 0\n"
            "    for record in items:\n"
            "        if record.get('active') and record.get('weight', 0) > 1:\n"
            "            total_score += int(record['weight']) * 2\n"
            "        elif record.get('fallback'):\n"
            "            total_score += 1\n"
        )
        files = {
            "backend/a.py": (
                "from backend import b\n"
                "def compute_alpha(items):\n"
                + dup_block
                + "    try:\n"
                "        return total_score\n"
                "    except:\n"
                "        pass\n"
            ),
            "backend/b.py": (
                "from backend import a\n"
                "def compute_beta(items):\n"
                + dup_block
                + "    return total_score\n"
            ),
            "frontend/src/one.ts": (
                "import { two } from './two';\n"
                "export async function one() {\n"
                "  try { return two(); } catch (err) { }\n"
                "}\n"
            ),
            "frontend/src/two.ts": (
                "import { one } from './one';\n"
                "export function two() { return Boolean(one); }\n"
            ),
        }

        report = run_architecture_audit(files)
        assert report.status == "COMPLETED"
        assert report.files_analyzed == 4
        assert report.circular_dependencies_count >= 2
        assert report.duplication_clusters >= 1
        assert report.average_complexity is not None and report.average_complexity > 1.0

        categories = {f.category for f in report.findings}
        rules = {f.rule_id for f in report.findings}
        assert "circular_dependency" in categories
        assert "duplication" in categories
        assert "error_handling" in categories
        assert "ARCH-CYC-JS001" in rules
        assert "ARCH-ERR-JS001" in rules
        assert "ARCH-ERR001" in rules
        assert "ARCH-DUP001" in rules

    def test_empty_source_map_skips_cleanly(self) -> None:
        report = run_architecture_audit({"README.md": "# Only docs"})
        assert report.status == "SKIPPED"
        assert report.files_analyzed == 0
