import { CheckIcon, GitBranchIcon, GithubIcon } from "../icons/Icons";
import type { InspectionJob } from "../../types";

interface InspectionJobCardProps {
  job: InspectionJob;
  connectionLost?: boolean;
  onResume?: (jobId: string) => void;
  onRetryFailed?: (jobId: string) => void;
  onCancel?: (jobId: string) => void;
  onReconnect?: (jobId: string) => void;
}

const stages = [
  ["discovery", "Mapping the repository", "Repository structure"],
  ["retrieval", "Reading project files", "File retrieval"],
  ["inspection", "Inspecting the code", "Code inspection"],
  ["agent_analysis", "Checking security and code quality", "Security and quality checks"],
  ["evidence_validation", "Verifying findings against the code", "Evidence verification"],
  ["report_generation", "Writing your report", "Report sections"],
  ["persistence", "Saving your report", "Report saved"],
] as const;

export function RepositoryHeading({ repository, branch, commit_sha }: {
  repository: string;
  branch: string;
  commit_sha?: string | null;
}) {
  return (
    <div data-ask-nexarion-ignore="true" className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-[13px] leading-5 [overflow-wrap:anywhere]">
      <span className="flex items-center gap-2 min-w-0 font-medium text-neutral-200">
        <GithubIcon className="h-4 w-4 shrink-0" />
        <span>{repository}</span>
      </span>
      <span className="flex min-w-0 items-center gap-1.5 text-neutral-400">
        <GitBranchIcon className="h-3.5 w-3.5 shrink-0" />
        <span>{branch}</span>
      </span>
      {commit_sha && <code className="text-xs text-neutral-400">{commit_sha.slice(0, 7)}</code>}
    </div>
  );
}

function ProgressRow({ label, status, error }: { label: string; status: string; error?: string | null }) {
  return (
    <li className="flex gap-2.5 items-start py-1 text-[13px] leading-5">
      {status === "COMPLETED" ? (
        <CheckIcon className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
      ) : status === "RUNNING" ? (
        <span className="m-0.5 h-3.5 w-3.5 shrink-0 rounded-full border-2 border-white/20 border-t-white motion-safe:animate-spin" />
      ) : (
        <span className="m-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-current" />
      )}
      <span className={status === "RUNNING" ? "text-white" : "text-neutral-400"}>
        {label}
        <span className={["FAILED", "PARTIAL"].includes(status) ? "ml-1 text-amber-300" : "sr-only"}>
          {status.toLowerCase()}
        </span>
        {error && <span className="block text-amber-200">{error}</span>}
      </span>
    </li>
  );
}

const action = "min-h-10 px-3 rounded-xl text-[13px] font-medium text-neutral-200 bg-white/[0.06] hover:bg-white/10 transition-colors disabled:opacity-50";
const formatCount = (n: number) => n.toLocaleString();

export function InspectionJobCard({
  job, connectionLost, onResume, onRetryFailed, onCancel, onReconnect,
}: InspectionJobCardProps) {
  const active = job.status === "PENDING" || job.status === "RUNNING";
  const running = active && !connectionLost && !job.cancel_requested;
  const completed = job.status === "COMPLETED";
  const canResume = !active && !completed;
  const { metrics, stage_states: states } = job;
  const sections = job.report_sections ?? [];
  const failed = metrics.failed_report_sections || sections.some((s) => s.status === "FAILED");
  const current = Math.max(0, stages.findIndex(([key]) => key === job.current_stage));
  const finished = stages.filter(([key]) => states?.[key]?.status === "COMPLETED").length;
  const sectionProgress = job.current_stage === "report_generation" && metrics.total_report_sections
    && states?.report_generation?.status !== "COMPLETED"
    ? metrics.completed_report_sections / metrics.total_report_sections : 0;
  const progress = (finished + sectionProgress) / stages.length;
  const heading = active
    ? connectionLost ? "Reconnecting to your audit…" : job.cancel_requested ? "Stopping audit…"
      : job.status === "PENDING" ? "Preparing your audit…" : stages[current][1]
    : completed ? "Audit complete" : job.status === "PARTIAL" ? "Partial report available"
    : job.status === "CANCELLED" ? "Audit stopped" : "Audit interrupted";
  const counts = [
    ["Files found", metrics.discovered],
    ["Retrieved", metrics.retrieved],
    ["Inspected", metrics.inspected],
    ["Analyzed", metrics.analysed],
    ["Failed", metrics.failed_files],
  ] as const;
  const sectionLabel = `${metrics.completed_report_sections} of ${metrics.total_report_sections} sections`;
  const visibleStart = Math.min(Math.max(0, current - 1), stages.length - 3);

  return (
    <section
      aria-label="Repository audit"
      data-ask-nexarion-ignore="true"
      className="mb-4 w-full max-w-2xl rounded-2xl border border-white/10 bg-gradient-to-b from-[#131416] to-[#0d0e10] px-4 pt-4 sm:px-5 sm:pt-5 text-sm leading-relaxed text-neutral-400 [overflow-wrap:anywhere]"
    >
      <RepositoryHeading {...job} />
      <div className="mt-4 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div role="status" className="flex items-center gap-2 text-base font-medium tracking-tight text-neutral-100">
          {completed && <CheckIcon className="h-5 w-5 shrink-0 text-emerald-400" />}
          {heading}
        </div>
        {active && onCancel && (
          <button type="button" disabled={job.cancel_requested} onClick={() => onCancel(job.id)}
            className="min-h-10 -my-1 px-2 text-[13px] text-neutral-400 transition-colors hover:text-red-300 disabled:opacity-50">
            Cancel
          </button>
        )}
      </div>
      {running && (
        <div className="mt-3 h-1 overflow-hidden rounded-full bg-white/10" role="progressbar"
          aria-label="Audit stages completed" aria-valuemax={stages.length}
          aria-valuenow={progress ? finished : undefined}>
          <div className={progress
            ? "h-full rounded-full bg-emerald-300 motion-safe:transition-[width] duration-500"
            : "audit-indeterminate h-full w-1/3 rounded-full bg-gradient-to-r from-transparent via-emerald-300 to-transparent"}
            style={progress ? { width: `${progress * 100}%` } : undefined} />
        </div>
      )}
      <div className="mt-2 flex flex-wrap gap-x-4 text-[13px] tabular-nums">
        {metrics.discovered > 0 && <span>{formatCount(metrics.discovered)} files found</span>}
        {metrics.inspected > 0 && <span>{formatCount(metrics.inspected)} inspected</span>}
        {(metrics.completed_report_sections > 0 || job.current_stage === "report_generation") && <span>{sectionLabel}</span>}
      </div>
      {running && (
        <ul className="my-3">
          {stages.slice(visibleStart, visibleStart + 3).map(([key, , label]) => (
            <ProgressRow key={key} label={label} status={states?.[key]?.status ?? "PENDING"} />
          ))}
        </ul>
      )}
      {active && connectionLost && <p className="my-2">Your audit can continue in the background. Reconnect for live updates.</p>}
      {canResume && job.error_message && <p className="my-2 text-amber-200">{job.error_message}</p>}
      {(canResume || (active && connectionLost) || (!active && failed)) && (
        <div className="my-3 flex flex-wrap gap-2">
          {active && connectionLost && onReconnect && <button type="button" className={action} onClick={() => onReconnect(job.id)}>Reconnect</button>}
          {canResume && onResume && <button type="button" className={action} onClick={() => onResume(job.id)}>Resume audit</button>}
          {!active && (canResume || failed) && onRetryFailed && <button type="button" className={action} onClick={() => onRetryFailed(job.id)}>Retry failed stage</button>}
        </div>
      )}
      <details className="group/progress mt-3 border-t border-white/[0.08]">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 min-h-12 text-[13px] text-neutral-300 hover:text-white [&::-webkit-details-marker]:hidden">
          <span className="group-open/progress:hidden">View detailed progress</span>
          <span className="hidden group-open/progress:inline">Hide detailed progress</span>
          <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4 motion-safe:transition-transform group-open/progress:rotate-180">
            <path d="m4 6 4 4 4-4" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinecap="round" />
          </svg>
        </summary>
        <div className="pb-4 space-y-3">
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5 text-[13px]">
            {counts.map(([title, count]) => (
              <div key={title}><dt>{title}</dt><dd className="text-base text-neutral-100 tabular-nums">{formatCount(count)}</dd></div>
            ))}
          </dl>
          {metrics.completed_agents.length > 0 && <p>Completed checks · {metrics.completed_agents.join(", ")}</p>}
          {metrics.failed_agents?.map(({ agent, error_message }) => <p className="text-amber-200" key={agent}>{agent} · {error_message || "Check failed"}</p>)}
          <ul className="border-t border-white/10 pt-3">
            {stages.map(([key, , label]) => <ProgressRow key={key} label={label} status={states?.[key]?.status ?? "PENDING"} error={states?.[key]?.error_message} />)}
          </ul>
          {sections.length > 0 && (
            <div className="border-t border-white/10 pt-3">
              <p className="mb-1 font-medium text-neutral-200">{sectionLabel} complete</p>
              <ol>{sections.map((s) => <ProgressRow key={s.key} label={s.title.replace(/^\d+\.\s*/, "")} status={s.status} error={s.error_message} />)}</ol>
            </div>
          )}
        </div>
      </details>
    </section>
  );
}
