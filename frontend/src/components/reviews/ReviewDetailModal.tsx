import React, { useEffect, useMemo, useState } from "react";
import type {
  Finding,
  FindingVerificationStatus,
  Review,
} from "../../types";
import { CloseIcon, SecurityIcon } from "../icons/Icons";
import {
  computeVerificationSummary,
  formatPrecisionPercent,
  getAiVerdict,
  getAiVerdictLabel,
  getDiffStatusLabel,
  getSignalHeadline,
  getVerificationStatus,
  groupFindingsForOverview,
  matchesReviewFilter,
  type ReviewFindingFilter,
} from "./findingVerification";

interface ReviewDetailModalProps {
  review: Review | null;
  isOpen: boolean;
  isLoadingDetails?: boolean;
  detailError?: string | null;
  onRetryLoadDetails?: () => void;
  onUpdateFindingStatus?: (
    reviewId: string,
    findingId: string,
    status: FindingVerificationStatus
  ) => Promise<void>;
  onRunHybridVerification?: (reviewId: string) => Promise<void>;
  onClose: () => void;
}

const DIFF_BADGE_CLASSES: Record<"emerald" | "sky" | "amber" | "neutral", string> = {
  emerald: "bg-emerald-500/10 text-emerald-300 border border-emerald-500/25",
  sky: "bg-sky-500/10 text-sky-300 border border-sky-500/25",
  amber: "bg-amber-500/10 text-amber-300 border border-amber-500/25",
  neutral: "bg-white/5 text-neutral-400 border border-white/10",
};

const AI_VERDICT_BADGE_CLASSES: Record<"emerald" | "amber" | "rose", string> = {
  emerald: "bg-sky-500/15 text-sky-200 border border-sky-500/35",
  amber: "bg-amber-500/15 text-amber-200 border border-amber-500/35",
  rose: "bg-rose-500/15 text-rose-200 border border-rose-500/35",
};

const HEADLINE_VALUE_CLASSES: Record<"emerald" | "sky" | "neutral", string> = {
  emerald: "text-emerald-300 font-semibold text-sm",
  sky: "text-sky-300 font-semibold text-sm",
  neutral: "text-white font-semibold text-sm",
};

export const ReviewDetailModal: React.FC<ReviewDetailModalProps> = ({
  review,
  isOpen,
  isLoadingDetails = false,
  detailError = null,
  onRetryLoadDetails,
  onUpdateFindingStatus,
  onRunHybridVerification,
  onClose,
}) => {
  const [activeFilter, setActiveFilter] = useState<ReviewFindingFilter>("ALL");
  const [updatingFindingId, setUpdatingFindingId] = useState<string | null>(null);
  const [isVerifying, setIsVerifying] = useState(false);
  const [triageError, setTriageError] = useState<string | null>(null);

  useEffect(() => {
    setActiveFilter("ALL");
    setTriageError(null);
    setUpdatingFindingId(null);
    setIsVerifying(false);
  }, [review?.id]);

  const findings: Finding[] = review?.findings || [];
  const summary = useMemo(
    () => computeVerificationSummary(findings, review?.verification_summary),
    [findings, review?.verification_summary]
  );
  const precisionLabel = formatPrecisionPercent(summary.precision);
  const headline = useMemo(() => getSignalHeadline(summary), [summary]);

  const grouped = useMemo(() => groupFindingsForOverview(findings), [findings]);
  const filteredFindings = useMemo(
    () => findings.filter((f) => matchesReviewFilter(f, activeFilter)),
    [findings, activeFilter]
  );

  if (!isOpen || !review) return null;

  const hasAiVerification = (summary.ai_verified_count || 0) > 0;
  const likelyRealCount = summary.likely_real_count || 0;
  const needsCheckCount = summary.needs_check_count || 0;
  const likelyFalseCount = summary.likely_false_count || 0;
  const combinedFalseCount = summary.false_positive_count + likelyFalseCount;

  const handleToggleStatus = async (
    finding: Finding,
    target: Exclude<FindingVerificationStatus, "unreviewed">
  ) => {
    if (!onUpdateFindingStatus || updatingFindingId) return;
    const current = getVerificationStatus(finding);
    const nextStatus: FindingVerificationStatus =
      current === target ? "unreviewed" : target;
    setUpdatingFindingId(finding.id);
    setTriageError(null);
    try {
      await onUpdateFindingStatus(review.id, finding.id, nextStatus);
    } catch (err) {
      setTriageError(
        err instanceof Error
          ? err.message
          : "Could not save finding verification status. Please try again."
      );
    } finally {
      setUpdatingFindingId(null);
    }
  };

  const handleRunVerify = async () => {
    if (!onRunHybridVerification || isVerifying || findings.length === 0) return;
    setIsVerifying(true);
    setTriageError(null);
    try {
      await onRunHybridVerification(review.id);
    } catch (err) {
      setTriageError(
        err instanceof Error
          ? err.message
          : "Hybrid verification pass failed. Please try again."
      );
    } finally {
      setIsVerifying(false);
    }
  };

  const filterOptions: Array<{
    key: ReviewFindingFilter;
    label: string;
    count?: number;
  }> = [
    { key: "ALL", label: "ALL", count: findings.length || undefined },
    { key: "TRUE", label: "TRUE", count: summary.confirmed_true_count },
    ...(hasAiVerification
      ? [
          {
            key: "LIKELY_REAL" as ReviewFindingFilter,
            label: "LIKELY REAL",
            count: summary.confirmed_true_count + likelyRealCount,
          },
          {
            key: "NEEDS_CHECK" as ReviewFindingFilter,
            label: "NEEDS CHECK",
            count: needsCheckCount,
          },
        ]
      : []),
    { key: "GROUNDED", label: "GROUNDED", count: summary.grounded_unique_count },
    { key: "CRITICAL", label: "CRITICAL" },
    { key: "SECURITY", label: "SECURITY" },
    { key: "QUALITY", label: "QUALITY" },
    { key: "DUPLICATES", label: "DUPLICATES", count: summary.possible_duplicate_count },
    { key: "FALSE_POSITIVE", label: "FALSE", count: combinedFalseCount },
  ];

  const renderFindingCard = (
    finding: Finding,
    accent?: "emerald" | "sky" | "muted"
  ) => {
    const status = getVerificationStatus(finding);
    const aiVerdict = getAiVerdict(finding);
    const aiBadge = getAiVerdictLabel(aiVerdict, finding.ai_confidence);
    const diffBadge = getDiffStatusLabel(finding.diff_status);
    const consensusCount = finding.consensus_agents?.length || 0;
    const isBusy = updatingFindingId === finding.id;

    const cardSurface =
      accent === "emerald" || status === "true_positive"
        ? "bg-emerald-500/[0.05] border-emerald-500/30 hover:border-emerald-400/50"
        : accent === "sky" ||
          (status === "unreviewed" && aiVerdict === "likely_real")
        ? "bg-sky-500/[0.04] border-sky-500/25 hover:border-sky-400/45"
        : accent === "muted" ||
          status === "false_positive" ||
          status === "duplicate" ||
          (status === "unreviewed" && aiVerdict === "likely_false_positive")
        ? "bg-white/[0.02] border-white/10 opacity-85 hover:opacity-100 hover:border-white/20"
        : "bg-white/[0.03] border-white/10 hover:border-white/20";

    const isDeterministicCheck =
      finding.ai_verifier_model === "deterministic-manifest-check";

    return (
      <div
        key={finding.id}
        className={`p-4 rounded-xl border transition-all space-y-2.5 ${cardSurface}`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span
              className={`px-2 py-0.5 rounded font-mono font-semibold text-[10px] shrink-0 ${
                finding.severity === "CRITICAL"
                  ? "bg-red-500/15 text-red-300 border border-red-500/30"
                  : "bg-white/10 text-white"
              }`}
            >
              {finding.severity}
            </span>
            <span className="text-neutral-300 break-all">
              {finding.file_path}:{finding.line_start}
            </span>
            {finding.rule_id && (
              <span className="text-neutral-500">[{finding.rule_id}]</span>
            )}
          </div>
          <div className="flex items-center gap-1.5 text-neutral-400 text-[11px] shrink-0">
            <SecurityIcon className="w-3.5 h-3.5" />
            <span className="capitalize">{finding.agent}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
          {status === "true_positive" && (
            <span className="px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-200 border border-emerald-500/35 font-semibold">
              True Finding
            </span>
          )}
          {status === "false_positive" && (
            <span className="px-2 py-0.5 rounded-full bg-rose-500/15 text-rose-200 border border-rose-500/30 font-semibold">
              False Positive
            </span>
          )}
          {status === "duplicate" && (
            <span className="px-2 py-0.5 rounded-full bg-white/10 text-neutral-300 border border-white/15 font-semibold">
              Marked Duplicate
            </span>
          )}
          {aiBadge && status === "unreviewed" && !finding.is_possible_duplicate && (
            <span
              className={`px-2 py-0.5 rounded-full font-semibold ${AI_VERDICT_BADGE_CLASSES[aiBadge.tone]}`}
            >
              {aiBadge.label}
            </span>
          )}
          {diffBadge && (
            <span className={`px-2 py-0.5 rounded-full ${DIFF_BADGE_CLASSES[diffBadge.tone]}`}>
              {diffBadge.label}
            </span>
          )}
          <span className="px-2 py-0.5 rounded-full bg-white/5 text-neutral-300 border border-white/10">
            {finding.source_type === "static_rule" ? "Static rule" : "LLM finding"}
          </span>
          {consensusCount > 1 && (
            <span className="px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-300 border border-emerald-500/25">
              {consensusCount} agents agreed
            </span>
          )}
          {status === "unreviewed" && finding.is_possible_duplicate && (
            <span className="px-2 py-0.5 rounded-full bg-amber-500/10 text-amber-300 border border-amber-500/25">
              Possible duplicate
            </span>
          )}
        </div>

        <div className="text-sm font-medium text-white">{finding.title}</div>
        <div className="text-xs text-neutral-300 leading-relaxed font-sans">
          {finding.description}
        </div>

        {finding.ai_reason && !finding.is_possible_duplicate && (
          <div className="rounded-lg bg-white/[0.03] border border-white/10 px-3 py-2 text-[11px] leading-relaxed text-neutral-200 font-sans">
            <span className="font-mono text-[10px] uppercase tracking-wider text-neutral-400 mr-2">
              {isDeterministicCheck ? "Cross-File Check:" : "Verifier:"}
            </span>
            {finding.ai_reason}
          </div>
        )}

        {finding.code_snippet && (
          <pre className="overflow-x-auto rounded-lg bg-black/70 border border-white/10 px-3 py-2 text-[11px] leading-relaxed font-mono text-neutral-300">
            {finding.code_snippet}
          </pre>
        )}

        {finding.suggested_fix && (
          <div className="mt-2 p-3 rounded-lg bg-black/60 border border-white/10 font-mono text-xs">
            <div className="text-[10px] text-neutral-400 uppercase tracking-wider mb-1">
              Suggested Fix:
            </div>
            <div className="text-neutral-200">{finding.suggested_fix}</div>
          </div>
        )}

        {onUpdateFindingStatus && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/[0.06]">
            <span className="text-[10px] font-mono text-neutral-500">
              {status === "unreviewed"
                ? "Manual ground truth:"
                : "Click active label to reset"}
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={isBusy}
                onClick={() => handleToggleStatus(finding, "true_positive")}
                className={`px-2.5 py-1 rounded-md text-[11px] font-mono transition-colors cursor-pointer disabled:opacity-50 ${
                  status === "true_positive"
                    ? "bg-emerald-500/25 text-emerald-100 border border-emerald-400/50 font-semibold"
                    : "bg-white/[0.04] text-neutral-300 border border-white/10 hover:bg-emerald-500/15 hover:text-emerald-200 hover:border-emerald-500/30"
                }`}
              >
                True Finding
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() => handleToggleStatus(finding, "false_positive")}
                className={`px-2.5 py-1 rounded-md text-[11px] font-mono transition-colors cursor-pointer disabled:opacity-50 ${
                  status === "false_positive"
                    ? "bg-rose-500/20 text-rose-100 border border-rose-400/45 font-semibold"
                    : "bg-white/[0.04] text-neutral-300 border border-white/10 hover:bg-rose-500/15 hover:text-rose-200 hover:border-rose-500/30"
                }`}
              >
                False Positive
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() => handleToggleStatus(finding, "duplicate")}
                className={`px-2.5 py-1 rounded-md text-[11px] font-mono transition-colors cursor-pointer disabled:opacity-50 ${
                  status === "duplicate"
                    ? "bg-white/20 text-white border border-white/35 font-semibold"
                    : "bg-white/[0.04] text-neutral-400 border border-white/10 hover:bg-white/10 hover:text-white"
                }`}
              >
                Duplicate
              </button>
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-md animate-fade-in">
      <div className="relative w-full max-w-4xl max-h-[90vh] flex flex-col rounded-2xl bg-[#0F0F0F] border border-white/20 shadow-2xl overflow-hidden">
        <div className="flex items-start justify-between gap-4 p-4 sm:p-6 border-b border-white/10 bg-black/40">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-mono text-neutral-400 truncate max-w-[220px] sm:max-w-md">
                {review.repository_name} • {review.pr_identifier}
              </span>
              <span
                className={`inline-flex items-center gap-1.5 text-[10px] px-2.5 py-0.5 rounded-full font-mono font-medium tracking-wide whitespace-nowrap shrink-0 ${
                  review.has_critical
                    ? "bg-red-500/10 text-red-300 border border-red-500/30"
                    : "bg-emerald-500/10 text-emerald-300 border border-emerald-500/30"
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    review.has_critical ? "bg-red-400" : "bg-emerald-400"
                  }`}
                />
                {review.has_critical ? "CRITICAL RISK" : "CLEAN AUDIT"}
              </span>
            </div>
            <h2 className="text-base sm:text-lg font-semibold text-white break-words leading-snug">
              {review.title}
            </h2>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-neutral-400 hover:text-white hover:bg-white/10 transition-colors shrink-0 -mr-1 -mt-1 sm:mr-0 sm:mt-0"
            aria-label="Close modal"
          >
            <CloseIcon className="w-5 h-5" />
          </button>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 sm:gap-4 px-4 sm:px-6 py-3 border-b border-white/10 bg-neutral-900/40 text-xs font-mono">
          <div>
            <span className="text-neutral-500 block">Total Findings</span>
            <span className="text-white font-semibold text-sm">{review.finding_count}</span>
          </div>
          <div>
            <span className="text-neutral-500 block">{headline.label}</span>
            <div className="flex items-baseline gap-1.5">
              <span className={HEADLINE_VALUE_CLASSES[headline.tone]}>
                {isLoadingDetails ? "—" : headline.value}
              </span>
              {!isLoadingDetails && (
                <span className="text-[10px] text-neutral-400 truncate">
                  {headline.subtext}
                </span>
              )}
            </div>
          </div>
          <div>
            <span className="text-neutral-500 block">Review Duration</span>
            <span className="text-white font-semibold text-sm">{review.duration_seconds}s</span>
          </div>
          <div>
            <span className="text-neutral-500 block">Active Mode</span>
            <span className="text-white font-semibold text-sm">
              {!review.provider ||
              review.provider.toLowerCase() === "nvidia" ||
              review.provider.toLowerCase() === "llm"
                ? "LLM"
                : review.provider}
            </span>
          </div>
          <div>
            <span className="text-neutral-500 block">Agents Coordinated</span>
            <span className="text-white font-semibold text-sm">
              {review.agents_used?.length || 4}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2 px-4 sm:px-6 py-2.5 border-b border-white/10 bg-black/20 text-xs font-mono overflow-x-auto no-scrollbar">
          <span className="text-neutral-500 mr-1 shrink-0">Filter:</span>
          {filterOptions.map((opt) => (
            <button
              key={opt.key}
              onClick={() => setActiveFilter(opt.key)}
              className={`px-2.5 py-1 rounded-md text-[11px] font-mono whitespace-nowrap shrink-0 transition-colors cursor-pointer ${
                activeFilter === opt.key
                  ? opt.key === "CRITICAL"
                    ? "bg-red-500/20 text-red-200 font-semibold border border-red-500/30"
                    : opt.key === "TRUE"
                    ? "bg-emerald-500/20 text-emerald-200 font-semibold border border-emerald-500/35"
                    : opt.key === "LIKELY_REAL"
                    ? "bg-sky-500/20 text-sky-200 font-semibold border border-sky-500/35"
                    : "bg-white/20 text-white font-semibold"
                  : "text-neutral-400 hover:text-white hover:bg-white/5"
              }`}
            >
              {opt.label}
              {opt.count !== undefined && !isLoadingDetails ? ` (${opt.count})` : ""}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-5">
          {isLoadingDetails && (
            <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] p-3 text-xs text-neutral-300">
              <div className="w-3.5 h-3.5 border-2 border-white/20 border-t-white rounded-full animate-spin flex-shrink-0" />
              Loading diff and agent findings…
            </div>
          )}

          {detailError && !isLoadingDetails && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
              <span>{detailError}</span>
              {onRetryLoadDetails && (
                <button
                  type="button"
                  onClick={onRetryLoadDetails}
                  className="px-2.5 py-1 rounded-md bg-red-500/20 hover:bg-red-500/30 border border-red-400/30 font-mono text-[11px] text-white cursor-pointer"
                >
                  Retry
                </button>
              )}
            </div>
          )}

          {triageError && (
            <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-200">
              {triageError}
            </div>
          )}

          {review.diff_content && (
            <details className="rounded-xl bg-black/40 border border-white/10">
              <summary className="cursor-pointer px-4 py-3 text-xs font-mono text-neutral-200 hover:text-white">
                Inspect reviewed diff ({review.diff_content.split("\n").length} lines)
              </summary>
              <pre className="max-h-80 overflow-auto border-t border-white/10 p-4 text-[11px] leading-relaxed text-neutral-300 whitespace-pre-wrap break-all">
                {review.diff_content}
              </pre>
            </details>
          )}

          {!isLoadingDetails && findings.length > 0 && activeFilter === "ALL" && (
            <section
              aria-label="True Findings"
              data-testid="true-findings-section"
              className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.04] p-4 space-y-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-emerald-200">
                    True Findings
                  </h3>
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-emerald-500/15 text-emerald-200 border border-emerald-500/30">
                    {summary.confirmed_true_count} confirmed
                  </span>
                  {hasAiVerification && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-sky-500/15 text-sky-200 border border-sky-500/30">
                      {likelyRealCount} likely real
                    </span>
                  )}
                  {hasAiVerification && needsCheckCount > 0 && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-amber-500/15 text-amber-200 border border-amber-500/30">
                      {needsCheckCount} needs check
                    </span>
                  )}
                  {hasAiVerification && likelyFalseCount > 0 && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-rose-500/15 text-rose-200 border border-rose-500/30">
                      {likelyFalseCount} likely false
                    </span>
                  )}
                  {precisionLabel && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-white/10 text-white border border-white/15">
                      {precisionLabel} precision
                    </span>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {onRunHybridVerification && (
                    <button
                      type="button"
                      data-testid="verify-findings-button"
                      disabled={isVerifying}
                      onClick={handleRunVerify}
                      className="inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-[11px] font-mono bg-white text-black hover:bg-neutral-200 disabled:opacity-60 transition-colors cursor-pointer font-medium"
                    >
                      {isVerifying && (
                        <span className="w-3 h-3 border-2 border-black/25 border-t-black rounded-full animate-spin" />
                      )}
                      {isVerifying
                        ? "Verifying..."
                        : hasAiVerification
                        ? "Re-verify Findings"
                        : "Verify Findings"}
                    </button>
                  )}
                  {summary.confirmed_true_count === 0 &&
                    !hasAiVerification &&
                    summary.grounded_unique_count > 0 && (
                      <button
                        type="button"
                        onClick={() => setActiveFilter("GROUNDED")}
                        className="px-2.5 py-1 rounded-md text-[11px] font-mono bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-100 border border-emerald-500/30 transition-colors cursor-pointer"
                      >
                        Review grounded ({summary.grounded_unique_count})
                      </button>
                    )}
                </div>
              </div>

              {grouped.confirmedTrue.length > 0 || grouped.likelyReal.length > 0 ? (
                <div className="space-y-3">
                  {grouped.confirmedTrue.map((finding) =>
                    renderFindingCard(finding, "emerald")
                  )}
                  {grouped.likelyReal.length > 0 && (
                    <div className="space-y-2.5 pt-1">
                      {grouped.confirmedTrue.length > 0 && (
                        <div className="text-[11px] font-mono text-sky-300/90">
                          Hybrid Critic — Likely Real ({grouped.likelyReal.length})
                        </div>
                      )}
                      {grouped.likelyReal.map((finding) =>
                        renderFindingCard(finding, "sky")
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <p className="text-xs text-neutral-300 leading-relaxed">
                  Deterministic checks found{" "}
                  <span className="text-white font-medium">
                    {summary.grounded_unique_count} unique diff-grounded
                  </span>
                  ,{" "}
                  <span className="text-amber-300 font-medium">
                    {summary.possible_duplicate_count} possible duplicate
                  </span>
                  , and{" "}
                  <span className="text-neutral-300 font-medium">
                    {summary.off_diff_count} off-diff
                  </span>{" "}
                  findings. Click <span className="text-white font-medium">Verify Findings</span>{" "}
                  to run a batched critic pass (labels:{" "}
                  <span className="text-sky-300">Likely Real</span> /{" "}
                  <span className="text-amber-300">Needs Check</span> /{" "}
                  <span className="text-rose-300">Likely False</span>), or manually confirm cards below.
                </p>
              )}
            </section>
          )}

          {isLoadingDetails ? null : activeFilter === "ALL" ? (
            findings.length === 0 ? (
              detailError ? null : (
                <div className="py-12 text-center text-neutral-500 text-xs font-mono">
                  No findings were recorded for this review.
                </div>
              )
            ) : (
              <div className="space-y-6">
                {grouped.remainingUnreviewed.length > 0 && (
                  <section className="space-y-3">
                    <div className="flex items-center justify-between text-xs font-mono text-neutral-400">
                      <span>
                        {hasAiVerification
                          ? `Needs Manual Check (${grouped.remainingUnreviewed.length})`
                          : `Unreviewed Findings (${grouped.remainingUnreviewed.length})`}
                      </span>
                      <span className="text-[10px] text-neutral-500">
                        Sorted by verifier, static rules, diff match & severity
                      </span>
                    </div>
                    <div className="space-y-3">
                      {grouped.remainingUnreviewed.map((f) => renderFindingCard(f))}
                    </div>
                  </section>
                )}

                {grouped.duplicates.length > 0 && (
                  <section className="space-y-3">
                    <div className="text-xs font-mono text-amber-300/90">
                      Possible & Marked Duplicates ({grouped.duplicates.length})
                    </div>
                    <div className="space-y-3">
                      {grouped.duplicates.map((f) => renderFindingCard(f, "muted"))}
                    </div>
                  </section>
                )}

                {(grouped.likelyFalse.length > 0 || grouped.falsePositives.length > 0) && (
                  <section className="space-y-3">
                    <div className="text-xs font-mono text-neutral-400">
                      Likely & Confirmed False Positives (
                      {grouped.likelyFalse.length + grouped.falsePositives.length})
                    </div>
                    <div className="space-y-3">
                      {[...grouped.likelyFalse, ...grouped.falsePositives].map((f) =>
                        renderFindingCard(f, "muted")
                      )}
                    </div>
                  </section>
                )}
              </div>
            )
          ) : filteredFindings.length === 0 ? (
            <div className="py-12 text-center text-neutral-500 text-xs font-mono">
              {activeFilter === "TRUE"
                ? "No findings have been manually confirmed as True Findings yet. Use True Finding on any card to lock in ground truth."
                : activeFilter === "LIKELY_REAL"
                ? "No Likely Real findings yet. Run Verify Findings to execute the hybrid critic pass."
                : "No findings match the selected filter."}
            </div>
          ) : (
            <div className="space-y-3">
              {filteredFindings.map((f) =>
                renderFindingCard(
                  f,
                  activeFilter === "TRUE"
                    ? "emerald"
                    : activeFilter === "LIKELY_REAL"
                    ? "sky"
                    : undefined
                )
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
