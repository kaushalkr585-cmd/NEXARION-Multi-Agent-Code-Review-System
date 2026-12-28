import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  computeVerificationSummary,
  formatPrecisionPercent,
  groupFindingsForOverview,
  matchesReviewFilter,
} from "./findingVerification.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

test("computeVerificationSummary counts true findings, duplicates, off-diff, and precision accurately", () => {
  const findings = [
    {
      id: "1",
      agent: "bandit",
      title: "SQLi",
      description: "SQL injection",
      severity: "CRITICAL",
      category: "SECURITY",
      file_path: "checkout.py",
      line_start: 13,
      verification_status: "true_positive",
      source_type: "static_rule",
      diff_status: "in_diff_added",
      is_possible_duplicate: false,
    },
    {
      id: "2",
      agent: "llm",
      title: "SQLi dup",
      description: "Duplicate SQLi",
      severity: "CRITICAL",
      category: "SECURITY",
      file_path: "checkout.py",
      line_start: 14,
      verification_status: "unreviewed",
      source_type: "llm",
      diff_status: "in_diff_added",
      is_possible_duplicate: true,
    },
    {
      id: "3",
      agent: "llm",
      title: "Hallucination",
      description: "Not in diff",
      severity: "WARNING",
      category: "QUALITY",
      file_path: "ghost.py",
      line_start: 42,
      verification_status: "false_positive",
      source_type: "llm",
      diff_status: "off_diff",
      is_possible_duplicate: false,
    },
    {
      id: "4",
      agent: "ruff",
      title: "Unused import",
      description: "Unused os import",
      severity: "INFO",
      category: "QUALITY",
      file_path: "checkout.py",
      line_start: 2,
      verification_status: "unreviewed",
      source_type: "static_rule",
      diff_status: "in_diff_context",
      is_possible_duplicate: false,
    },
  ];

  const summary = computeVerificationSummary(findings);
  assert.equal(summary.total_findings, 4);
  assert.equal(summary.confirmed_true_count, 1);
  assert.equal(summary.false_positive_count, 1);
  assert.equal(summary.unreviewed_count, 2);
  assert.equal(summary.grounded_unique_count, 2);
  assert.equal(summary.possible_duplicate_count, 1);
  assert.equal(summary.off_diff_count, 0);
  assert.equal(summary.precision, 0.5);
  assert.equal(formatPrecisionPercent(summary.precision), "50%");

  assert.equal(matchesReviewFilter(findings[0], "TRUE"), true);
  assert.equal(matchesReviewFilter(findings[1], "DUPLICATES"), true);
  assert.equal(matchesReviewFilter(findings[2], "FALSE_POSITIVE"), true);
  assert.equal(matchesReviewFilter(findings[3], "GROUNDED"), true);
  assert.equal(matchesReviewFilter(findings[1], "GROUNDED"), false);

  const grouped = groupFindingsForOverview(findings);
  assert.deepEqual(
    grouped.confirmedTrue.map((f) => f.id),
    ["1"]
  );
  assert.deepEqual(
    grouped.remainingUnreviewed.map((f) => f.id),
    ["4"]
  );
  assert.deepEqual(
    grouped.duplicates.map((f) => f.id),
    ["2"]
  );
  assert.deepEqual(
    grouped.falsePositives.map((f) => f.id),
    ["3"]
  );
});

test("ReviewDetailModal renders True Findings section, triage controls, and error state", () => {
  const modalPath = path.join(__dirname, "ReviewDetailModal.tsx");
  const content = fs.readFileSync(modalPath, "utf-8");

  assert.ok(content.includes('data-testid="true-findings-section"'));
  assert.ok(content.includes("True Findings"));
  assert.ok(content.includes("False Positive"));
  assert.ok(content.includes("Duplicate"));
  assert.ok(content.includes("code_snippet"));
  assert.ok(content.includes("detailError"));
  assert.ok(content.includes("onUpdateFindingStatus"));
  assert.ok(content.includes('"LLM"'));
});
