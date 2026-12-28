import React, { useEffect, useMemo, useState } from "react";
import type {
  Finding,
  FindingVerificationStatus,
  Review,
} from "../../types";
import { CloseIcon, DiffIcon, RegenerateIcon, SecurityIcon } from "../icons/Icons";
import {
  Chevron, FindingDisclosure, MobileBreakdown, MobileFilter, MobileReviewBar, MobileReviewHeading,
} from "./MobileReview";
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
    setTriageError(null);
    setUpdatingFindingId(null);
    setIsVerifying(false);
  }, [review?.id]);

  useEffect(() => {
    setActiveFilter("ALL");
  }, [review?.id, isOpen]);

  const findings: Finding[] = review?.findings || [];
  const summary = useMemo(
    () => computeVerificationSummary(findings, review?.verification_summary),
    [findings, review?.verification_summary]
  );
  const precisionLabel = formatPrecisionPercent(summary.precision);
  const headline = useMemo(() => getSignalHeadline(summary), [summary]);

  const grouped = useMemo(() => groupFindingsForOverview(findings), [findings]);
  const hasAiVerification = (summary.ai_verified_count || 0) > 0;
  useEffect(() => {
    if (!hasAiVerification && (activeFilter === "LIKELY_REAL" || activeFilter === "NEEDS_CHECK")) {
      setActiveFilter("ALL");
    }
  }, [activeFilter, hasAiVerification]);
  const filteredFindings = useMemo(
    () => findings.filter((f) => matchesReviewFilter(f, activeFilter)),
    [findings, activeFilter]
  );

  if (!isOpen || !review) return null;

  const mode = !review.provider || ["nvidia", "llm"].includes(review.provider.toLowerCase())
    ? "LLM"
    : review.provider;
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

  const verifySpinner = (
    <span className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent" />
  );

  const renderFindingCard = (
    finding: Finding,
    accent?: "emerald" | "sky" | "muted"
  ) => {
    const status = getVerificationStatus(finding);
    const aiVerdict = getAiVerdict(finding);
    const aiBadge = getAiVerdictLabel(aiVerdict, finding.ai_confidence);
    const diffBadge = getDiffStatusLabel(finding.diff_status);
    const consensusCount = finding.consensus_agents?.length || 0;
    const isBusy = updatingFindingId !== null;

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
    const verdict = status === "true_positive" ? "Confirmed"
      : status === "false_positive" ? "False positive"
      : status === "duplicate" ? "Duplicate"
      : finding.is_possible_duplicate ? "Possible duplicate"
      : aiBadge?.label ?? "Unreviewed";

    return (
      <div
        key={finding.id}
        className={`rounded-2xl border transition-colors max-md:border-white/10 max-md:bg-[#151517] max-md:opacity-100 md:rounded-xl md:p-4 ${cardSurface}`}
      >
        <FindingDisclosure finding={finding} verdict={verdict}>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono max-md:border-t max-md:border-white/10 max-md:pt-3">
            <div className="hidden md:flex flex-wrap items-center gap-2 min-w-0">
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
            <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-neutral-400 text-xs md:text-[11px]">
              <SecurityIcon className="w-3.5 h-3.5 shrink-0" />
              <span className="capitalize">{finding.agent.toLowerCase() === "llm" ? "LLM" : finding.agent}</span>
              {finding.source_type === "static_rule" && <span className="md:hidden">· Static rule</span>}
              {finding.rule_id && <span className="md:hidden">· {finding.rule_id}</span>}
              {diffBadge && <span className="md:hidden">· {diffBadge.label}</span>}
              {consensusCount > 1 && <span className="md:hidden">· {consensusCount} agents agreed</span>}
            </div>
          </div>

          <div className="hidden md:flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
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

          <div className="hidden md:block text-sm font-medium text-white">{finding.title}</div>
          <div className="text-sm md:text-xs text-neutral-300 leading-relaxed font-sans">
            {finding.description}
          </div>

          {finding.ai_reason && !finding.is_possible_duplicate && (
            <div className="rounded-lg bg-white/[0.03] border border-white/10 px-3 py-2 text-[13px] md:text-[11px] leading-relaxed text-neutral-200 font-sans">
              <span className="font-mono text-[10px] uppercase tracking-wider text-neutral-400 mr-2">
                {isDeterministicCheck ? "Cross-File Check:" : "Verifier:"}
              </span>
              {finding.ai_reason}
            </div>
          )}

          {finding.code_snippet && (
            <pre className="max-w-full overflow-x-auto rounded-lg bg-black/70 border border-white/10 px-3 py-2 text-xs md:text-[11px] leading-relaxed font-mono text-neutral-300">
              {finding.code_snippet}
            </pre>
          )}

          {finding.suggested_fix && (
            <div className="mt-2 p-3 rounded-lg bg-black/60 border border-white/10 font-mono text-xs">
              <div className="text-[10px] text-neutral-400 uppercase tracking-wider mb-1">
                Suggested Fix:
              </div>
              <div className="whitespace-pre-wrap text-neutral-200">{finding.suggested_fix}</div>
            </div>
          )}

          {onUpdateFindingStatus && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/[0.06]">
              <span className="text-xs text-neutral-400 md:text-[10px] md:font-mono">
                {status === "unreviewed"
                  ? "Your verdict"
                  : "Select the active verdict again to reset"}
              </span>
              <div className="grid w-full grid-cols-3 gap-1.5 max-md:[&>button]:min-h-11 max-md:[&>button]:px-1 max-md:[&>button]:font-sans max-md:[&>button]:text-xs md:flex md:w-auto md:flex-wrap md:items-center">
                <button
                  type="button"
                  aria-pressed={status === "true_positive"}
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
                  aria-pressed={status === "false_positive"}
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
                  aria-pressed={status === "duplicate"}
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
        </FindingDisclosure>
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center md:p-4 bg-black/80 backdrop-blur-md animate-fade-in">
      <div role="dialog" aria-modal="true" aria-label="Review details" className="relative flex h-full w-full max-w-4xl flex-col overflow-hidden bg-[#0b0b0c] shadow-2xl [overflow-wrap:anywhere] md:h-auto md:max-h-[90dvh] md:rounded-2xl md:border md:border-white/20 md:bg-[#0F0F0F]">
        <MobileReviewBar review={review} onClose={onClose} />
        <div className="hidden md:flex items-start justify-between gap-4 p-6 border-b border-white/10 bg-black/40">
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

        <div className="hidden md:grid grid-cols-5 gap-4 px-6 py-3 border-b border-white/10 bg-neutral-900/40 text-xs font-mono">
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
              {mode}
            </span>
          </div>
          <div>
            <span className="text-neutral-500 block">Agents Coordinated</span>
            <span className="text-white font-semibold text-sm">
              {review.agents_used?.length || 4}
            </span>
          </div>
        </div>

        <div className="hidden md:flex shrink-0 items-center gap-2 px-6 py-2.5 border-b border-white/10 bg-black/20 text-xs font-mono overflow-x-auto">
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

        <div key={review.id} className="min-h-0 flex-1 overflow-y-auto overscroll-contain pb-[calc(1.5rem+env(safe-area-inset-bottom))] md:flex md:flex-col md:gap-5 md:p-6 md:[&>*]:shrink-0">
          <MobileReviewHeading review={review} mode={mode} />
          {isLoadingDetails && (
            <div role="status" className="max-md:mx-4 flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] p-3 text-xs text-neutral-300">
              <div className="w-3.5 h-3.5 border-2 border-white/20 border-t-white rounded-full animate-spin flex-shrink-0" />
              Loading diff and agent findings…
            </div>
          )}

          {detailError && !isLoadingDetails && (
            <div role="alert" className="max-md:mx-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
              <span>{detailError}</span>
              {onRetryLoadDetails && (
                <button
                  type="button"
                  onClick={onRetryLoadDetails}
                  className="max-md:min-h-11 px-2.5 py-1 rounded-md bg-red-500/20 hover:bg-red-500/30 border border-red-400/30 font-mono text-[11px] text-white cursor-pointer"
                >
                  Retry
                </button>
              )}
            </div>
          )}

          {triageError && (
            <div role="alert" className="max-md:mx-4 max-md:mb-3 rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-200">
              {triageError}
            </div>
          )}

          {!isLoadingDetails && findings.length > 0 && (
            <MobileBreakdown groups={grouped} needsCheck={needsCheckCount} precision={precisionLabel}>
              {onRunHybridVerification && (
                <button
                  type="button"
                  disabled={isVerifying}
                  onClick={handleRunVerify}
                  className="inline-flex min-h-11 items-center gap-1.5 text-xs font-medium text-neutral-200 active:text-white disabled:opacity-60"
                >
                  {isVerifying ? verifySpinner : <RegenerateIcon />}
                  {isVerifying ? "Verifying…" : hasAiVerification ? "Re-verify" : "Verify"}
                </button>
              )}
            </MobileBreakdown>
          )}

          {review.diff_content && (
            <details className="group border-white/10 max-md:mx-4 max-md:mt-2 max-md:border-b md:rounded-xl md:border md:bg-black/40">
              <summary className="flex min-h-12 cursor-pointer list-none items-center gap-2 text-[13px] font-medium text-neutral-200 hover:text-white md:px-4 md:font-mono md:text-xs [&::-webkit-details-marker]:hidden">
                <DiffIcon className="size-4 shrink-0 text-neutral-400" />
                Reviewed diff
                <span className="ml-auto text-xs font-normal tabular-nums text-neutral-400">
                  {review.diff_content.split("\n").length.toLocaleString()} lines
                </span>
                <Chevron />
              </summary>
              <pre className="max-h-80 overflow-auto border-t border-white/10 p-4 text-[11px] leading-relaxed text-neutral-300 whitespace-pre-wrap break-all">
                {review.diff_content}
              </pre>
            </details>
          )}

          {!isLoadingDetails && findings.length > 0 && (
            <MobileFilter
              options={filterOptions}
              active={activeFilter}
              count={filteredFindings.length}
              onChange={setActiveFilter}
            />
          )}

          {!isLoadingDetails && findings.length > 0 && activeFilter === "ALL" && (
            <section
              aria-label="True Findings"
              data-testid="true-findings-section"
              className="px-4 md:space-y-3 md:rounded-xl md:border md:border-emerald-500/25 md:bg-emerald-500/[0.04] md:p-4"
            >
              <div className="hidden md:flex flex-wrap items-center justify-between gap-2">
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
                      {isVerifying && verifySpinner}
                      {isVerifying ? "Verifying…" : hasAiVerification ? "Re-verify Findings" : "Verify Findings"}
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
                    <div className="flex flex-col gap-3 md:gap-2.5 md:pt-1">
                      {grouped.confirmedTrue.length > 0 && (
                        <div className="hidden md:block text-[11px] font-mono text-sky-300/90">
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
                <p className="hidden md:block text-xs text-neutral-300 leading-relaxed">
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
                <div className="px-4 py-12 text-center text-neutral-400 text-sm md:text-xs md:font-mono">
                  No findings were recorded for this review.
                </div>
              )
            ) : (
              <div className={`space-y-3 px-4 md:space-y-6 md:px-0 ${grouped.confirmedTrue.length || grouped.likelyReal.length ? "max-md:mt-3" : ""}`}>
                {grouped.remainingUnreviewed.length > 0 && (
                  <section className="md:space-y-3">
                    <div className="hidden md:flex items-center justify-between text-xs font-mono text-neutral-400">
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
                  <section className="md:space-y-3">
                    <div className="hidden md:block text-xs font-mono text-amber-300/90">
                      Possible & Marked Duplicates ({grouped.duplicates.length})
                    </div>
                    <div className="space-y-3">
                      {grouped.duplicates.map((f) => renderFindingCard(f, "muted"))}
                    </div>
                  </section>
                )}

                {(grouped.likelyFalse.length > 0 || grouped.falsePositives.length > 0) && (
                  <section className="md:space-y-3">
                    <div className="hidden md:block text-xs font-mono text-neutral-400">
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
            <div className="px-4 py-12 text-center text-neutral-400 text-sm md:text-xs md:font-mono">
              <span className="md:hidden">No findings match this filter.</span>
              <span className="hidden md:inline">
              {activeFilter === "TRUE"
                ? "No findings have been manually confirmed as True Findings yet. Use True Finding on any card to lock in ground truth."
                : activeFilter === "LIKELY_REAL"
                ? "No Likely Real findings yet. Run Verify Findings to execute the hybrid critic pass."
                : "No findings match the selected filter."}
              </span>
            </div>
          ) : (
            <div className="space-y-3 max-md:px-4">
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
