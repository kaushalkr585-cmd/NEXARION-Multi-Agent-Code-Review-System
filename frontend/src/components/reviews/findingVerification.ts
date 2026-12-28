import type {
  Finding,
  FindingVerificationStatus,
  FindingVerificationSummary,
} from "../../types";

export type ReviewFindingFilter =
  | "ALL"
  | "TRUE"
  | "GROUNDED"
  | "CRITICAL"
  | "SECURITY"
  | "QUALITY"
  | "DUPLICATES"
  | "FALSE_POSITIVE";

const DIFF_STATUS_RANK: Record<string, number> = {
  in_diff_added: 3,
  in_diff_context: 2,
  near_diff: 1,
  unknown: 0,
  off_diff: 0,
};

const SEVERITY_RANK: Record<string, number> = {
  CRITICAL: 3,
  ERROR: 2,
  WARNING: 1,
  INFO: 0,
};

export function getVerificationStatus(
  finding: Finding
): FindingVerificationStatus {
  const raw = finding.verification_status;
  if (
    raw === "true_positive" ||
    raw === "false_positive" ||
    raw === "duplicate" ||
    raw === "unreviewed"
  ) {
    return raw;
  }
  return "unreviewed";
}

export function isDiffGrounded(finding: Finding): boolean {
  return (
    finding.diff_status === "in_diff_added" ||
    finding.diff_status === "in_diff_context" ||
    finding.diff_status === "near_diff"
  );
}

export function isDuplicateCandidate(finding: Finding): boolean {
  const status = getVerificationStatus(finding);
  return (
    status === "duplicate" ||
    (status === "unreviewed" && Boolean(finding.is_possible_duplicate))
  );
}

export function computeVerificationSummary(
  findings: Finding[],
  serverSummary?: FindingVerificationSummary | null
): FindingVerificationSummary {
  if (serverSummary && serverSummary.total_findings === findings.length) {
    return serverSummary;
  }

  let confirmedTrue = 0;
  let falsePositive = 0;
  let duplicate = 0;
  let unreviewed = 0;
  let groundedUnique = 0;
  let possibleDuplicate = 0;
  let offDiff = 0;

  for (const f of findings) {
    const status = getVerificationStatus(f);
    if (status === "true_positive") confirmedTrue += 1;
    else if (status === "false_positive") falsePositive += 1;
    else if (status === "duplicate") duplicate += 1;
    else unreviewed += 1;

    if (status === "duplicate" || (status === "unreviewed" && f.is_possible_duplicate)) {
      possibleDuplicate += 1;
    }

    if (
      status !== "false_positive" &&
      status !== "duplicate" &&
      !f.is_possible_duplicate &&
      isDiffGrounded(f)
    ) {
      groundedUnique += 1;
    }

    if (status === "unreviewed" && f.diff_status === "off_diff") {
      offDiff += 1;
    }
  }

  const reviewedDecisions = confirmedTrue + falsePositive;
  return {
    total_findings: findings.length,
    confirmed_true_count: confirmedTrue,
    false_positive_count: falsePositive,
    duplicate_count: duplicate,
    unreviewed_count: unreviewed,
    grounded_unique_count: groundedUnique,
    possible_duplicate_count: possibleDuplicate,
    off_diff_count: offDiff,
    precision:
      reviewedDecisions > 0
        ? Math.round((confirmedTrue / reviewedDecisions) * 1000) / 1000
        : null,
  };
}

export function matchesReviewFilter(
  finding: Finding,
  filter: ReviewFindingFilter
): boolean {
  const status = getVerificationStatus(finding);
  switch (filter) {
    case "ALL":
      return true;
    case "TRUE":
      return status === "true_positive";
    case "GROUNDED":
      return (
        status !== "false_positive" &&
        status !== "duplicate" &&
        !finding.is_possible_duplicate &&
        isDiffGrounded(finding)
      );
    case "CRITICAL":
      return finding.severity === "CRITICAL";
    case "SECURITY":
      return finding.category === "SECURITY";
    case "QUALITY":
      return finding.category === "QUALITY";
    case "DUPLICATES":
      return isDuplicateCandidate(finding);
    case "FALSE_POSITIVE":
      return status === "false_positive";
    default:
      return true;
  }
}

export function sortFindingsBySignal(findings: Finding[]): Finding[] {
  return [...findings].sort((a, b) => {
    const srcA = a.source_type === "static_rule" ? 1 : 0;
    const srcB = b.source_type === "static_rule" ? 1 : 0;
    if (srcB !== srcA) return srcB - srcA;

    const diffA = DIFF_STATUS_RANK[a.diff_status || "unknown"] ?? 0;
    const diffB = DIFF_STATUS_RANK[b.diff_status || "unknown"] ?? 0;
    if (diffB !== diffA) return diffB - diffA;

    const sevA = SEVERITY_RANK[a.severity] ?? 0;
    const sevB = SEVERITY_RANK[b.severity] ?? 0;
    if (sevB !== sevA) return sevB - sevA;

    return a.line_start - b.line_start;
  });
}

export function groupFindingsForOverview(findings: Finding[]): {
  confirmedTrue: Finding[];
  remainingUnreviewed: Finding[];
  duplicates: Finding[];
  falsePositives: Finding[];
} {
  const confirmedTrue: Finding[] = [];
  const remainingUnreviewed: Finding[] = [];
  const duplicates: Finding[] = [];
  const falsePositives: Finding[] = [];

  for (const f of findings) {
    const status = getVerificationStatus(f);
    if (status === "true_positive") {
      confirmedTrue.push(f);
    } else if (status === "false_positive") {
      falsePositives.push(f);
    } else if (status === "duplicate" || f.is_possible_duplicate) {
      duplicates.push(f);
    } else {
      remainingUnreviewed.push(f);
    }
  }

  return {
    confirmedTrue: sortFindingsBySignal(confirmedTrue),
    remainingUnreviewed: sortFindingsBySignal(remainingUnreviewed),
    duplicates: sortFindingsBySignal(duplicates),
    falsePositives: sortFindingsBySignal(falsePositives),
  };
}

export function getDiffStatusLabel(diffStatus?: string): {
  label: string;
  tone: "emerald" | "sky" | "amber" | "neutral";
} | null {
  switch (diffStatus) {
    case "in_diff_added":
      return { label: "Changed line", tone: "emerald" };
    case "in_diff_context":
      return { label: "Context line", tone: "sky" };
    case "near_diff":
      return { label: "Near diff (±3)", tone: "amber" };
    case "off_diff":
      return { label: "Not in diff", tone: "neutral" };
    default:
      return null;
  }
}

export function formatPrecisionPercent(precision?: number | null): string | null {
  if (precision === null || precision === undefined || Number.isNaN(precision)) {
    return null;
  }
  return `${Math.round(precision * 100)}%`;
}
