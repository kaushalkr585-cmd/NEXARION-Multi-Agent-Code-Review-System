import React from "react";
import type { InspectionJob } from "../../types";

interface InspectionJobCardProps {
  job: InspectionJob;
  connectionLost?: boolean;
  onResume?: (jobId: string) => void;
  onRetryFailed?: (jobId: string) => void;
  onCancel?: (jobId: string) => void;
  onReconnect?: (jobId: string) => void;
}

const STATUS_BADGE: Record<string, string> = {
  PENDING: "bg-zinc-800 text-zinc-200 border-zinc-600/60",
  RUNNING: "bg-sky-950/60 text-sky-200 border-sky-500/40",
  COMPLETED: "bg-emerald-950/50 text-emerald-200 border-emerald-500/40",
  PARTIAL: "bg-amber-950/50 text-amber-200 border-amber-500/40",
  FAILED: "bg-red-950/50 text-red-200 border-red-500/40",
  CANCELLED: "bg-zinc-900 text-zinc-400 border-zinc-700",
};

const SECTION_STATUS_DOT: Record<string, string> = {
  COMPLETED: "bg-emerald-400",
  RUNNING: "bg-sky-400 animate-pulse",
  FAILED: "bg-red-400",
  PENDING: "bg-zinc-600",
};

export const InspectionJobCard: React.FC<InspectionJobCardProps> = ({
  job,
  connectionLost = false,
  onResume,
  onRetryFailed,
  onCancel,
  onReconnect,
}) => {
  const isActive = job.status === "PENDING" || job.status === "RUNNING";
  const canResume = job.status === "PARTIAL" || job.status === "FAILED" || job.status === "CANCELLED";
  const hasFailedSections =
    (job.metrics?.failed_report_sections ?? 0) > 0 ||
    (job.report_sections || []).some((s) => s.status === "FAILED");

  const stageLabel = (job.current_stage || "discovery").replace(/_/g, " ");
  const checkpointLabel = job.last_completed_checkpoint
    ? job.last_completed_checkpoint.replace(/_/g, " ")
    : "none yet";

  return (
    <div
      data-ask-nexarion-ignore="true"
      className="mb-3 rounded-xl border border-white/15 bg-black/40 p-3 text-xs font-mono text-neutral-300"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-white/10">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span
            className={`px-2 py-0.5 rounded-md border text-[10px] font-semibold tracking-wide ${
              STATUS_BADGE[job.status] || STATUS_BADGE.PENDING
            }`}
          >
            {job.status}
          </span>
          <span className="text-neutral-200 truncate">
            Stage: <strong className="text-white">{stageLabel}</strong>
          </span>
          <span className="text-neutral-500">
            Checkpoint: <span className="text-neutral-300">{checkpointLabel}</span>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {isActive && onCancel && (
            <button
              type="button"
              onClick={() => onCancel(job.id)}
              className="px-2 py-1 rounded-md bg-white/10 hover:bg-red-500/20 border border-white/15 hover:border-red-400/40 text-neutral-200 hover:text-red-200 text-[11px] transition-colors cursor-pointer"
            >
              Cancel Inspection
            </button>
          )}
          {connectionLost && isActive && onReconnect && (
            <button
              type="button"
              onClick={() => onReconnect(job.id)}
              className="px-2 py-1 rounded-md bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/40 text-sky-100 text-[11px] transition-colors cursor-pointer"
            >
              Reconnect
            </button>
          )}
          {(canResume || hasFailedSections) && onRetryFailed && (
            <button
              type="button"
              onClick={() => onRetryFailed(job.id)}
              className="px-2 py-1 rounded-md bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/40 text-amber-100 text-[11px] transition-colors cursor-pointer"
            >
              Retry Failed Stage
            </button>
          )}
          {canResume && onResume && (
            <button
              type="button"
              onClick={() => onResume(job.id)}
              className="px-2 py-1 rounded-md bg-white/10 hover:bg-white/20 border border-white/20 text-white text-[11px] transition-colors cursor-pointer"
            >
              Resume Inspection
            </button>
          )}
        </div>
      </div>

      {/* Real file verification & report section counts (never fake percentages) */}
      <div className="mt-2 grid grid-cols-2 sm:grid-cols-5 gap-2 text-[11px]">
        <div className="rounded-lg bg-white/[0.03] px-2 py-1 border border-white/[0.06]">
          <div className="text-neutral-500 text-[10px]">Discovered</div>
          <div className="text-white font-semibold">{job.metrics?.discovered ?? 0}</div>
        </div>
        <div className="rounded-lg bg-white/[0.03] px-2 py-1 border border-white/[0.06]">
          <div className="text-neutral-500 text-[10px]">Retrieved</div>
          <div className="text-white font-semibold">{job.metrics?.retrieved ?? 0}</div>
        </div>
        <div className="rounded-lg bg-white/[0.03] px-2 py-1 border border-white/[0.06]">
          <div className="text-neutral-500 text-[10px]">Inspected</div>
          <div className="text-white font-semibold">{job.metrics?.inspected ?? 0}</div>
        </div>
        <div className="rounded-lg bg-white/[0.03] px-2 py-1 border border-white/[0.06]">
          <div className="text-neutral-500 text-[10px]">Analysed</div>
          <div className="text-white font-semibold">{job.metrics?.analysed ?? 0}</div>
        </div>
        <div className="rounded-lg bg-white/[0.03] px-2 py-1 border border-white/[0.06]">
          <div className="text-neutral-500 text-[10px]">Sections</div>
          <div className="text-white font-semibold">
            {job.metrics?.completed_report_sections ?? 0} / {job.metrics?.total_report_sections ?? 11}
          </div>
        </div>
      </div>

      {job.metrics?.completed_agents && job.metrics.completed_agents.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
          <span className="text-neutral-500">Agents:</span>
          {job.metrics.completed_agents.map((ag) => (
            <span
              key={ag}
              className="px-1.5 py-0.5 rounded bg-white/[0.05] border border-white/10 text-neutral-300"
            >
              {ag}
            </span>
          ))}
        </div>
      )}

      {job.report_sections && job.report_sections.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5 text-[10px]">
          {job.report_sections.map((sec) => (
            <span
              key={sec.key}
              title={sec.error_message || `${sec.title}: ${sec.status}`}
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-white/[0.03] border border-white/10 text-neutral-300"
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  SECTION_STATUS_DOT[sec.status] || SECTION_STATUS_DOT.PENDING
                }`}
              />
              <span>{sec.title}</span>
            </span>
          ))}
        </div>
      )}

      {job.metrics?.current_section && job.status === "RUNNING" && (
        <div className="mt-2 text-[11px] text-sky-300">
          Generating section: {job.metrics.current_section}...
        </div>
      )}

      {connectionLost && isActive && (
        <div className="mt-2 rounded-lg border border-sky-500/30 bg-sky-950/30 px-2.5 py-1.5 text-[11px] text-sky-200 font-sans">
          Browser stream connection interrupted while the backend inspection job continues running cleanly from checkpoint{" "}
          <strong>{checkpointLabel}</strong>. Reconnecting automatically or click <strong>Reconnect</strong>.
        </div>
      )}

      {job.error_message && (job.status === "PARTIAL" || job.status === "FAILED") && (
        <div className="mt-2 rounded-lg border border-amber-500/30 bg-amber-950/25 px-2.5 py-1.5 text-[11px] text-amber-200 font-sans">
          {job.error_message}
        </div>
      )}
    </div>
  );
};
