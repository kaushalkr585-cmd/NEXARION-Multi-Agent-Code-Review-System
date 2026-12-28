import { useRef, useState, type ReactNode } from "react";
import type { Finding, Review } from "../../types";
import {
  AgentIcon, CloseIcon, Code2Icon, FileCodeIcon, HistoryIcon, PrIcon,
} from "../icons/Icons";
import type { groupFindingsForOverview, ReviewFindingFilter } from "./findingVerification";

export function Chevron() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="size-4 shrink-0 transition-transform group-open:rotate-180 group-aria-expanded:rotate-180">
      <path d="m5 8 5 5 5-5" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function MobileReviewBar({ review, onClose }: { review: Review; onClose: () => void }) {
  return (
    <div className="flex shrink-0 items-center gap-2 border-b border-white/10 pl-4 pr-2 pt-[env(safe-area-inset-top)] text-[13px] md:hidden">
      <PrIcon className="size-4 shrink-0 text-neutral-400" />
      <span className="truncate font-medium text-neutral-200" title={review.repository_name}>
        {review.repository_name}
      </span>
      {review.pr_identifier && (
        <span className="max-w-[35%] truncate text-neutral-400">{review.pr_identifier}</span>
      )}
      <button type="button" onClick={onClose} aria-label="Close review" className="my-1 ml-auto grid size-11 shrink-0 place-items-center rounded-full text-neutral-300 active:bg-white/10">
        <CloseIcon className="size-5" />
      </button>
    </div>
  );
}

export function MobileReviewHeading({ review, mode }: { review: Review; mode: string }) {
  const prefix = `GitHub PR ${review.pr_identifier}: `;
  const title = review.title.startsWith(prefix) ? review.title.slice(prefix.length) : review.title;
  const agents = review.agents_used?.length;
  return (
    <header className="px-4 pb-4 pt-5 md:hidden">
      <div className={`flex items-center gap-2 text-xs font-medium ${review.has_critical ? "text-rose-300" : "text-emerald-300"}`}>
        <span className="size-1.5 rounded-full bg-current" />
        {review.has_critical ? "Critical risk" : review.finding_count ? "No critical findings" : "Clean review"}
      </div>
      <h2 className="mt-2 text-xl font-semibold leading-snug tracking-tight">{title || review.title}</h2>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs tabular-nums text-neutral-400">
        <span className="inline-flex items-center gap-1.5"><HistoryIcon />{review.duration_seconds}s</span>
        {!!agents && <span className="inline-flex items-center gap-1.5"><AgentIcon />{agents} {agents === 1 ? "agent" : "agents"}</span>}
        <span className="inline-flex min-w-0 items-center gap-1.5"><Code2Icon className="size-4 shrink-0" />{mode}</span>
      </div>
    </header>
  );
}

interface BreakdownProps {
  groups: ReturnType<typeof groupFindingsForOverview>;
  needsCheck: number;
  precision: string | null;
  children: ReactNode;
}

export function MobileBreakdown({ groups, needsCheck, precision, children }: BreakdownProps) {
  const segments = [
    { name: "Confirmed", count: groups.confirmedTrue.length, color: "bg-emerald-400" },
    { name: "Likely real", count: groups.likelyReal.length, color: "bg-sky-400" },
    { name: "Needs check", count: needsCheck, color: "bg-amber-400" },
    { name: "Likely false", count: groups.likelyFalse.length, color: "bg-rose-400" },
    { name: "Unreviewed", count: groups.remainingUnreviewed.length - needsCheck, color: "bg-neutral-400" },
    { name: "Duplicates", count: groups.duplicates.length, color: "bg-violet-400" },
    { name: "False positives", count: groups.falsePositives.length, color: "bg-rose-300" },
  ].filter(({ count }) => count > 0);
  return (
    <section aria-label="Verification summary" className="mx-4 rounded-2xl border border-white/10 bg-[#151517] px-4 pb-4 pt-2 md:hidden">
      <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-2">
        <h3 className="text-sm font-semibold tracking-tight">Verification</h3>
        {children}
      </div>
      <div aria-hidden="true" className="mb-3 mt-2 flex h-1.5 gap-0.5 overflow-hidden rounded-full">
        {segments.map(({ name, color, count }) => (
          <span key={name} className={color} style={{ flex: count }} />
        ))}
      </div>
      <dl className="grid grid-cols-2 gap-x-5 gap-y-2 text-xs leading-5 tabular-nums">
        {segments.map(({ name, color, count }) => (
          <div key={name} className="flex items-center justify-between gap-1">
            <dt className="flex items-center gap-2 text-neutral-300">
              <span className={`size-1.5 shrink-0 rounded-full ${color}`} />{name}
            </dt>
            <dd className="font-semibold">{count}</dd>
          </div>
        ))}
      </dl>
      {precision && (
        <div className="mt-3 flex items-center justify-between border-t border-white/[0.08] pt-3 text-xs text-neutral-400">
          Manual review precision <span className="font-medium tabular-nums text-neutral-200">{precision}</span>
        </div>
      )}
    </section>
  );
}

const FILTER_NAMES: Record<ReviewFindingFilter, string> = {
  ALL: "All findings", TRUE: "Confirmed", LIKELY_REAL: "Likely real + confirmed",
  NEEDS_CHECK: "Needs check", GROUNDED: "Diff-grounded", CRITICAL: "Critical",
  SECURITY: "Security", QUALITY: "Quality", DUPLICATES: "Duplicates",
  FALSE_POSITIVE: "Likely + confirmed false",
};

interface FilterProps {
  options: { key: ReviewFindingFilter; count?: number }[];
  active: ReviewFindingFilter;
  count: number;
  onChange: (value: ReviewFindingFilter) => void;
}

export function MobileFilter({ options, active, count, onChange }: FilterProps) {
  const listStart = useRef<HTMLDivElement>(null);
  return (
    <>
      <div ref={listStart} className="md:hidden" />
      <div className="sticky top-0 z-10 flex items-center justify-between gap-2 bg-[#0b0b0c] px-4 py-2 md:hidden">
        <h3 className="flex shrink-0 items-center gap-2 text-base font-semibold tracking-tight">
          Findings <span className="rounded-md bg-white/[0.08] px-1.5 py-0.5 text-xs font-medium tabular-nums text-neutral-300">{count}</span>
        </h3>
        <label className="relative flex min-h-11 min-w-0 items-center gap-2 rounded-xl px-2 text-xs font-medium text-neutral-200 focus-within:ring-2 focus-within:ring-white/60">
          <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="size-4 shrink-0 text-neutral-400">
            <path d="M2 5h16M5 10h10m-7 5h4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
          <span className="truncate">{FILTER_NAMES[active]}</span>
          <Chevron />
          <select
            aria-label="Filter findings"
            className="absolute inset-0 h-full w-full cursor-pointer text-base opacity-0 [color-scheme:dark]"
            value={active}
            onChange={(event) => {
              // Return to the first match when the filter is pinned over a long list.
              listStart.current?.scrollIntoView({ block: "nearest" });
              onChange(event.target.value as ReviewFindingFilter);
            }}
          >
            {options.map((opt) => (
              <option key={opt.key} value={opt.key}>
                {FILTER_NAMES[opt.key]}{opt.count !== undefined ? ` (${opt.count})` : ""}
              </option>
            ))}
          </select>
        </label>
      </div>
    </>
  );
}

const SEVERITY_COLOR = {
  CRITICAL: "text-rose-300", ERROR: "text-orange-300", WARNING: "text-amber-300", INFO: "text-sky-300",
};

// Desktop displays the same finding body inline. Only the phone preview toggles it.
export function FindingDisclosure({ finding, verdict, children }: {
  finding: Finding;
  verdict?: string;
  children: ReactNode;
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <>
      <button
        type="button"
        className="group block w-full p-4 text-left md:hidden"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <span className="flex items-center gap-2 text-xs font-medium text-neutral-400">
          <span className={`flex items-center gap-1.5 capitalize ${SEVERITY_COLOR[finding.severity]}`}>
            <span className="size-1.5 rounded-full bg-current" />{finding.severity.toLowerCase()}
          </span>
          {verdict && <span className="border-l border-white/15 pl-2">{verdict}</span>}
          <span className="ml-auto"><Chevron /></span>
        </span>
        <span className="my-2 block text-[15px] font-semibold leading-snug tracking-tight text-white">{finding.title}</span>
        <span className="flex items-start gap-1.5 font-mono text-xs leading-5 text-neutral-400">
          <FileCodeIcon className="mt-0.5 size-4 shrink-0" />
          <span>{finding.file_path}<span className="text-neutral-300">:{finding.line_start}</span></span>
        </span>
      </button>
      <div className={`space-y-2.5 px-4 pb-4 md:p-0 ${expanded ? "" : "hidden md:block"}`}>
        {children}
      </div>
    </>
  );
}
