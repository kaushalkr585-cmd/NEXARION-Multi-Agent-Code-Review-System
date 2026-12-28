import type {
  Finding,
  FindingAiVerdict,
  FindingVerificationStatus,
  FindingVerificationSummary,
} from "../../types";

export type ReviewFindingFilter =
  | "ALL"
  | "TRUE"
  | "LIKELY_REAL"
  | "NEEDS_CHECK"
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

const AI_VERDICT_RANK: Record<string, number> = {
  likely_real: 3,
  needs_check: 2,
  likely_false_positive: 0,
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

export function getAiVerdict(finding: Finding): FindingAiVerdict | null {
  const raw = finding.ai_verdict;
  if (
    raw === "likely_real" ||
    raw === "needs_check" ||
    raw === "likely_false_positive"
  ) {
    return raw;
  }
  return null;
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
  if (
    serverSummary &&
    serverSummary.total_findings === findings.length &&
    serverSummary.ai_verified_count !== undefined
  ) {
    return serverSummary;
  }

  let confirmedTrue = 0;
  let falsePositive = 0;
  let duplicate = 0;
  let unreviewed = 0;
  let groundedUnique = 0;
  let possibleDuplicate = 0;
  let offDiff = 0;
  let aiVerified = 0;
  let likelyReal = 0;
  let needsCheck = 0;
  let likelyFalse = 0;

  for (const f of findings) {
    const status = getVerificationStatus(f);
    if (status === "true_positive") confirmedTrue += 1;
    else if (status === "false_positive") falsePositive += 1;
    else if (status === "duplicate") duplicate += 1;
    else unreviewed += 1;

    if (
      status === "duplicate" ||
      (status === "unreviewed" && f.is_possible_duplicate)
    ) {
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

    const aiVerdict = getAiVerdict(f);
    if (aiVerdict && status === "unreviewed" && !f.is_possible_duplicate) {
      aiVerified += 1;
      if (aiVerdict === "likely_real") likelyReal += 1;
      else if (aiVerdict === "needs_check") needsCheck += 1;
      else if (aiVerdict === "likely_false_positive") likelyFalse += 1;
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
    ai_verified_count: aiVerified,
    likely_real_count: likelyReal,
    needs_check_count: needsCheck,
    likely_false_count: likelyFalse,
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
  const aiVerdict = getAiVerdict(finding);
  switch (filter) {
    case "ALL":
      return true;
    case "TRUE":
      return status === "true_positive";
    case "LIKELY_REAL":
      return (
        status === "true_positive" ||
        (status === "unreviewed" &&
          !finding.is_possible_duplicate &&
          aiVerdict === "likely_real")
      );
    case "NEEDS_CHECK":
      return (
        status === "unreviewed" &&
        !finding.is_possible_duplicate &&
        aiVerdict === "needs_check"
      );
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
      return (
        status === "false_positive" ||
        (status === "unreviewed" &&
          !finding.is_possible_duplicate &&
          aiVerdict === "likely_false_positive")
      );
    default:
      return true;
  }
}

export function sortFindingsBySignal(findings: Finding[]): Finding[] {
  return [...findings].sort((a, b) => {
    const aiA = AI_VERDICT_RANK[getAiVerdict(a) || ""] ?? 1;
    const aiB = AI_VERDICT_RANK[getAiVerdict(b) || ""] ?? 1;
    if (aiB !== aiA) return aiB - aiA;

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
  likelyReal: Finding[];
  remainingUnreviewed: Finding[];
  duplicates: Finding[];
  falsePositives: Finding[];
  likelyFalse: Finding[];
} {
  const confirmedTrue: Finding[] = [];
  const likelyReal: Finding[] = [];
  const remainingUnreviewed: Finding[] = [];
  const duplicates: Finding[] = [];
  const falsePositives: Finding[] = [];
  const likelyFalse: Finding[] = [];

  for (const f of findings) {
    const status = getVerificationStatus(f);
    const aiVerdict = getAiVerdict(f);
    if (status === "true_positive") {
      confirmedTrue.push(f);
    } else if (status === "false_positive") {
      falsePositives.push(f);
    } else if (status === "duplicate" || f.is_possible_duplicate) {
      duplicates.push(f);
    } else if (aiVerdict === "likely_real") {
      likelyReal.push(f);
    } else if (aiVerdict === "likely_false_positive") {
      likelyFalse.push(f);
    } else {
      remainingUnreviewed.push(f);
    }
  }

  return {
    confirmedTrue: sortFindingsBySignal(confirmedTrue),
    likelyReal: sortFindingsBySignal(likelyReal),
    remainingUnreviewed: sortFindingsBySignal(remainingUnreviewed),
    duplicates: sortFindingsBySignal(duplicates),
    falsePositives: sortFindingsBySignal(falsePositives),
    likelyFalse: sortFindingsBySignal(likelyFalse),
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

export function getAiVerdictLabel(
  verdict?: string | null,
  confidence?: number | null
): {
  label: string;
  tone: "emerald" | "amber" | "rose";
} | null {
  const pct =
    typeof confidence === "number" && !Number.isNaN(confidence)
      ? ` · ${Math.round(confidence * 100)}%`
      : "";
  switch (verdict) {
    case "likely_real":
      return { label: `Likely Real${pct}`, tone: "emerald" };
    case "needs_check":
      return { label: `Needs Check${pct}`, tone: "amber" };
    case "likely_false_positive":
      return { label: `Likely False${pct}`, tone: "rose" };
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

export function getSignalHeadline(summary: FindingVerificationSummary): {
  label: string;
  value: string;
  subtext: string;
  tone: "emerald" | "sky" | "neutral";
} {
  const precisionLabel = formatPrecisionPercent(summary.precision);
  const aiVerified = summary.ai_verified_count || 0;
  const likelyReal = summary.likely_real_count || 0;
  const needsCheck = summary.needs_check_count || 0;

  if (summary.confirmed_true_count > 0) {
    return {
      label: "True Findings",
      value: String(summary.confirmed_true_count),
      subtext: precisionLabel
        ? `${precisionLabel} precision`
        : likelyReal > 0
        ? `+${likelyReal} likely real`
        : "confirmed",
      tone: "emerald",
    };
  }

  if (aiVerified > 0) {
    return {
      label: "Likely Real",
      value: String(likelyReal),
      subtext: `${needsCheck} check`,
      tone: "sky",
    };
  }

  return {
    label: "Diff-Grounded",
    value: String(summary.grounded_unique_count),
    subtext: "0 confirmed",
    tone: "neutral",
  };
}
