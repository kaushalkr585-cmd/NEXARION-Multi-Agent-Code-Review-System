import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  computeVerificationSummary,
  formatPrecisionPercent,
  getSignalHeadline,
  groupFindingsForOverview,
  matchesReviewFilter,
} from "./findingVerification.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

test("computeVerificationSummary counts true, likely real, needs check, duplicates, and precision accurately", () => {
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
      ai_verdict: "likely_real",
      ai_confidence: 0.94,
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
      agent: "llm",
      title: "Auth bypass",
      description: "Trusts header",
      severity: "CRITICAL",
      category: "SECURITY",
      file_path: "auth.py",
      line_start: 65,
      verification_status: "unreviewed",
      ai_verdict: "likely_real",
      ai_confidence: 0.92,
      source_type: "llm",
      diff_status: "in_diff_added",
      is_possible_duplicate: false,
    },
    {
      id: "5",
      agent: "llm",
      title: "Missing terser",
      description: "Requires terser package",
      severity: "ERROR",
      category: "QUALITY",
      file_path: "vite.config.js",
      line_start: 19,
      verification_status: "unreviewed",
      ai_verdict: "likely_false_positive",
      ai_confidence: 0.95,
      source_type: "llm",
      diff_status: "in_diff_added",
      is_possible_duplicate: false,
    },
    {
      id: "6",
      agent: "ruff",
      title: "Unused import",
      description: "Unused os import",
      severity: "INFO",
      category: "QUALITY",
      file_path: "checkout.py",
      line_start: 2,
      verification_status: "unreviewed",
      ai_verdict: "needs_check",
      ai_confidence: 0.5,
      source_type: "static_rule",
      diff_status: "in_diff_context",
      is_possible_duplicate: false,
    },
  ];

  const summary = computeVerificationSummary(findings);
  assert.equal(summary.total_findings, 6);
  assert.equal(summary.confirmed_true_count, 1);
  assert.equal(summary.false_positive_count, 1);
  assert.equal(summary.unreviewed_count, 4);
  assert.equal(summary.grounded_unique_count, 4);
  assert.equal(summary.possible_duplicate_count, 1);
  assert.equal(summary.ai_verified_count, 3);
  assert.equal(summary.likely_real_count, 1);
  assert.equal(summary.needs_check_count, 1);
  assert.equal(summary.likely_false_count, 1);
  assert.equal(summary.precision, 0.5);
  assert.equal(formatPrecisionPercent(summary.precision), "50%");

  assert.equal(matchesReviewFilter(findings[0], "TRUE"), true);
  assert.equal(matchesReviewFilter(findings[3], "LIKELY_REAL"), true);
  assert.equal(matchesReviewFilter(findings[5], "NEEDS_CHECK"), true);
  assert.equal(matchesReviewFilter(findings[4], "FALSE_POSITIVE"), true);
  assert.equal(matchesReviewFilter(findings[1], "DUPLICATES"), true);

  const grouped = groupFindingsForOverview(findings);
  assert.deepEqual(grouped.confirmedTrue.map((f) => f.id), ["1"]);
  assert.deepEqual(grouped.likelyReal.map((f) => f.id), ["4"]);
  assert.deepEqual(grouped.remainingUnreviewed.map((f) => f.id), ["6"]);
  assert.deepEqual(grouped.duplicates.map((f) => f.id), ["2"]);
  assert.deepEqual(grouped.likelyFalse.map((f) => f.id), ["5"]);
  assert.deepEqual(grouped.falsePositives.map((f) => f.id), ["3"]);
});

test("getSignalHeadline avoids scary 0 before triage and prioritizes manual truth", () => {
  const fresh = getSignalHeadline({
    total_findings: 18,
    confirmed_true_count: 0,
    false_positive_count: 0,
    duplicate_count: 0,
    unreviewed_count: 18,
    grounded_unique_count: 16,
    possible_duplicate_count: 2,
    off_diff_count: 0,
    ai_verified_count: 0,
    likely_real_count: 0,
  });
  assert.equal(fresh.label, "Diff-Grounded");
  assert.equal(fresh.value, "16");

  const criticRan = getSignalHeadline({
    total_findings: 18,
    confirmed_true_count: 0,
    false_positive_count: 0,
    duplicate_count: 0,
    unreviewed_count: 18,
    grounded_unique_count: 16,
    possible_duplicate_count: 2,
    off_diff_count: 0,
    ai_verified_count: 16,
    likely_real_count: 11,
    needs_check_count: 4,
    likely_false_count: 1,
  });
  assert.equal(criticRan.label, "Likely Real");
  assert.equal(criticRan.value, "11");
  assert.equal(criticRan.subtext, "4 check");

  const manual = getSignalHeadline({
    total_findings: 18,
    confirmed_true_count: 3,
    false_positive_count: 1,
    duplicate_count: 0,
    unreviewed_count: 14,
    grounded_unique_count: 16,
    possible_duplicate_count: 2,
    off_diff_count: 0,
    precision: 0.75,
  });
  assert.equal(manual.label, "True Findings");
  assert.equal(manual.value, "3");
  assert.equal(manual.subtext, "75% precision");
});

test("ReviewDetailModal renders hybrid Verify Findings controls, Cross-File Check, and error state", () => {
  const modalPath = path.join(__dirname, "ReviewDetailModal.tsx");
  const content = fs.readFileSync(modalPath, "utf-8");

  assert.ok(content.includes('data-testid="true-findings-section"'));
  assert.ok(content.includes('data-testid="verify-findings-button"'));
  assert.ok(content.includes("Verify Findings"));
  assert.ok(content.includes("onRunHybridVerification"));
  assert.ok(content.includes("Cross-File Check:"));
  assert.ok(content.includes("True Findings"));
  assert.ok(content.includes("False Positive"));
  assert.ok(content.includes("Duplicate"));
  assert.ok(content.includes("code_snippet"));
  assert.ok(content.includes("detailError"));
  assert.ok(content.includes("onUpdateFindingStatus"));
  assert.ok(content.includes('"LLM"'));
});
