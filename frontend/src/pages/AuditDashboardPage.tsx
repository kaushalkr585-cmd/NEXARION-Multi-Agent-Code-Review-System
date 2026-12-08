import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { AuditJob, AuditLogEntry, GitHubRepo, User } from "../types";
import { auditApi, githubApi } from "../services/api";
import {
  filterAuditFindings,
  formatBytes,
  parseRepoInputSlug,
  summarizeFindingCounts,
} from "../utils/auditUtils";
import { GaugeIcon, GithubIcon, SecurityIcon } from "../components/icons/Icons";

interface AuditDashboardPageProps {
  user: User | null;
  githubConnected: boolean;
  onConnectGitHub: () => void;
  onOpenAuth: () => void;
}

const STAGE_LABELS: Record<string, string> = {
  github_retrieval: "GitHub Retrieval",
  project_intelligence: "Project Intelligence",
  production_build: "Isolated Build",
  lighthouse_performance: "Lighthouse Audit",
  bundle_analysis: "Bundle Analysis",
  security_audit: "Security & CVEs",
  architecture_quality: "AST Architecture",
};

const SEVERITY_BADGE: Record<string, string> = {
  critical: "bg-red-500/20 text-red-200 border-red-400/40",
  high: "bg-orange-500/20 text-orange-200 border-orange-400/40",
  medium: "bg-amber-500/20 text-amber-200 border-amber-400/40",
  low: "bg-sky-500/20 text-sky-200 border-sky-400/40",
};

const DOMAIN_BADGE: Record<string, string> = {
  security: "bg-rose-500/15 text-rose-200 border-rose-400/30",
  performance: "bg-emerald-500/15 text-emerald-200 border-emerald-400/30",
  bundle: "bg-indigo-500/15 text-indigo-200 border-indigo-400/30",
  architecture: "bg-purple-500/15 text-purple-200 border-purple-400/30",
};

export const AuditDashboardPage: React.FC<AuditDashboardPageProps> = React.memo(
  ({ user, githubConnected, onConnectGitHub, onOpenAuth }) => {
    const [repoInput, setRepoInput] = useState("");
    const [branchInput, setBranchInput] = useState("main");
    const [targetUrlInput, setTargetUrlInput] = useState("");
    const [runBuild, setRunBuild] = useState(true);
    const [runLighthouse, setRunLighthouse] = useState(true);
    const [checkOnlineOsv, setCheckOnlineOsv] = useState(true);
    const [formFactor, setFormFactor] = useState<"desktop" | "mobile">("desktop");

    const [connectedRepos, setConnectedRepos] = useState<GitHubRepo[]>([]);
    const [recentAudits, setRecentAudits] = useState<AuditJob[]>([]);
    const [activeJob, setActiveJob] = useState<AuditJob | null>(null);
    const [logs, setLogs] = useState<AuditLogEntry[]>([]);

    const [isStarting, setIsStarting] = useState(false);
    const [pageError, setPageError] = useState<string | null>(null);

    const [domainFilter, setDomainFilter] = useState("all");
    const [severityFilter, setSeverityFilter] = useState("all");
    const [searchQuery, setSearchQuery] = useState("");

    const pollTimerRef = useRef<number | null>(null);

    const stopPolling = useCallback(() => {
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    }, []);

    const loadRecentAudits = useCallback(async () => {
      if (!user) return;
      try {
        const res = await auditApi.listAudits(undefined, 12);
        setRecentAudits(res.items || []);
        if (!activeJob && res.items?.length) {
          const first = res.items[0];
          const full = await auditApi.getAuditReport(first.id);
          setActiveJob(full.job);
          const logRes = await auditApi.getAuditLogs(first.id, 0);
          setLogs(logRes.logs || []);
        }
      } catch (err) {
        console.debug("Failed listing recent audits:", err);
      }
    }, [user, activeJob]);

    useEffect(() => {
      if (!user) return;
      void loadRecentAudits();
    }, [user, loadRecentAudits]);

    useEffect(() => {
      if (!user || !githubConnected) {
        setConnectedRepos([]);
        return;
      }
      githubApi
        .listRepos()
        .then((repos) => setConnectedRepos(repos || []))
        .catch(() => setConnectedRepos([]));
    }, [user, githubConnected]);

    useEffect(() => () => stopPolling(), [stopPolling]);

    const pollAuditProgress = useCallback(
      (auditId: string) => {
        stopPolling();
        const tick = async () => {
          try {
            const [stRes, logRes] = await Promise.all([
              auditApi.getAuditStatus(auditId),
              auditApi.getAuditLogs(auditId, 0),
            ]);
            setLogs(logRes.logs || []);
            const job = stRes.job;
            const terminal = ["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"].includes(job.status);
            if (terminal) {
              stopPolling();
              const fullRes = await auditApi.getAuditReport(auditId);
              setActiveJob(fullRes.job);
              const listRes = await auditApi.listAudits(undefined, 12);
              setRecentAudits(listRes.items || []);
            } else {
              setActiveJob(job);
            }
          } catch (err) {
            stopPolling();
            setPageError(err instanceof Error ? err.message : "Lost connection polling audit status.");
          }
        };
        void tick();
        pollTimerRef.current = window.setInterval(() => void tick(), 1200);
      },
      [stopPolling]
    );

    const handleTriggerAudit = async (e: React.FormEvent) => {
      e.preventDefault();
      if (!user) {
        onOpenAuth();
        return;
      }
      setPageError(null);
      const parsed = parseRepoInputSlug(repoInput);
      if (!parsed) {
        setPageError("Enter a valid repository (`owner/repo` or GitHub URL) or choose one from your connected list.");
        return;
      }

      setIsStarting(true);
      try {
        const res = await auditApi.triggerAudit(parsed.owner, parsed.repo, {
          branch: branchInput.trim() || "main",
          target_url: targetUrlInput.trim() || null,
          run_build: runBuild,
          run_lighthouse: runLighthouse,
          check_online_osv: checkOnlineOsv,
          form_factor: formFactor,
          use_archive_snapshot: true,
        });
        setActiveJob(res.job);
        setLogs([]);
        pollAuditProgress(res.audit_id);
      } catch (err) {
        setPageError(err instanceof Error ? err.message : "Failed starting repository audit.");
      } finally {
        setIsStarting(false);
      }
    };

    const handleSelectAudit = async (jobId: string) => {
      setPageError(null);
      stopPolling();
      try {
        const [repRes, logRes] = await Promise.all([
          auditApi.getAuditReport(jobId),
          auditApi.getAuditLogs(jobId, 0),
        ]);
        setActiveJob(repRes.job);
        setLogs(logRes.logs || []);
        if (repRes.job.status === "PENDING" || repRes.job.status === "RUNNING") {
          pollAuditProgress(jobId);
        }
      } catch (err) {
        setPageError(err instanceof Error ? err.message : "Could not load selected audit.");
      }
    };

    const handleCancelActive = async () => {
      if (!activeJob) return;
      try {
        const res = await auditApi.cancelAudit(activeJob.id);
        setActiveJob(res.job);
      } catch (err) {
        setPageError(err instanceof Error ? err.message : "Failed requesting audit cancellation.");
      }
    };

    const handleExportJson = () => {
      if (!activeJob?.report) return;
      const blob = new Blob([JSON.stringify(activeJob.report, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `nexarion-audit-${activeJob.owner}-${activeJob.repo}.json`;
      a.click();
      URL.revokeObjectURL(url);
    };

    const handleExportMarkdown = async () => {
      if (!activeJob) return;
      try {
        const md = await auditApi.getAuditMarkdownReport(activeJob.id);
        const blob = new Blob([md], { type: "text/markdown; charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `nexarion-audit-${activeJob.owner}-${activeJob.repo}.md`;
        a.click();
        URL.revokeObjectURL(url);
      } catch (err) {
        setPageError(err instanceof Error ? err.message : "Failed exporting Markdown report.");
      }
    };

    const report = activeJob?.report || null;
    const allFindings = useMemo(() => report?.unified_findings || [], [report]);
    const findingSummary = useMemo(() => summarizeFindingCounts(allFindings), [allFindings]);
    const filteredFindings = useMemo(
      () =>
        filterAuditFindings(allFindings, {
          domain: domainFilter,
          severity: severityFilter,
          query: searchQuery,
        }),
      [allFindings, domainFilter, severityFilter, searchQuery]
    );

    const isJobActive = activeJob?.status === "PENDING" || activeJob?.status === "RUNNING";

    return (
      <div className="max-w-6xl mx-auto w-full px-4 sm:px-6 py-6 sm:py-8 space-y-6 relative z-10 text-left">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-5 border-b border-white/10">
          <div>
            <div className="flex items-center gap-2.5">
              <GaugeIcon className="w-6 h-6 text-white" />
              <h1 className="text-2xl sm:text-3xl font-semibold text-white tracking-tight">
                Repository Audit Intelligence
              </h1>
            </div>
            <p className="text-xs sm:text-sm text-neutral-400 mt-1">
              Autonomous isolated builds, Lighthouse Web Vitals, JS bundle analysis, redacted secret &amp; OSV CVE scans, and AST architecture review
            </p>
          </div>
          {!githubConnected && (
            <button
              type="button"
              onClick={onConnectGitHub}
              className="btn-silver self-start sm:self-auto"
            >
              <GithubIcon className="w-4 h-4" />
              <span>Connect GitHub</span>
            </button>
          )}
        </div>

        {!user && (
          <div className="glass-panel p-6 rounded-2xl border border-white/15 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            <div>
              <div className="text-sm font-semibold text-white">Sign in required for Repository Audits</div>
              <p className="text-xs text-neutral-400 mt-1">
                Authenticate with your Nexarion account to launch background multi-agent repository audits and persist reports.
              </p>
            </div>
            <button type="button" onClick={onOpenAuth} className="btn-silver">
              Sign In / Register
            </button>
          </div>
        )}

        {/* Trigger Form */}
        <form onSubmit={handleTriggerAudit} className="glass-panel p-5 rounded-2xl border border-white/10 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="md:col-span-2 space-y-1.5">
              <label className="text-xs font-mono text-neutral-300 block">
                Repository (`owner/repo` or GitHub URL)
              </label>
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  type="text"
                  value={repoInput}
                  onChange={(e) => setRepoInput(e.target.value)}
                  placeholder="e.g. kaushalkr585-cmd/Ragvion or https://github.com/owner/repo"
                  className="flex-1 px-3 py-2 rounded-xl bg-black/60 border border-white/15 text-sm text-white placeholder-neutral-500 focus:outline-none focus:border-white/40"
                />
                {connectedRepos.length > 0 && (
                  <select
                    aria-label="Choose connected repository"
                    value=""
                    onChange={(e) => {
                      const chosen = connectedRepos.find((r) => r.full_name === e.target.value);
                      if (chosen) {
                        setRepoInput(chosen.full_name);
                        setBranchInput(chosen.default_branch || "main");
                      }
                    }}
                    className="px-3 py-2 rounded-xl bg-black/60 border border-white/15 text-xs text-neutral-200 focus:outline-none focus:border-white/40"
                  >
                    <option value="">Pick connected repo...</option>
                    {connectedRepos.map((r) => (
                      <option key={r.id} value={r.full_name}>
                        {r.full_name} ({r.default_branch})
                      </option>
                    ))}
                  </select>
                )}
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-mono text-neutral-300 block">Branch / Ref</label>
              <input
                type="text"
                value={branchInput}
                onChange={(e) => setBranchInput(e.target.value)}
                placeholder="main"
                className="w-full px-3 py-2 rounded-xl bg-black/60 border border-white/15 text-sm text-white placeholder-neutral-500 focus:outline-none focus:border-white/40"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 items-end">
            <div className="md:col-span-2 space-y-1.5">
              <label className="text-xs font-mono text-neutral-300 block">
                Optional Live Target URL (for deployed Lighthouse audit)
              </label>
              <input
                type="url"
                value={targetUrlInput}
                onChange={(e) => setTargetUrlInput(e.target.value)}
                placeholder="https://example.com (leave blank to serve isolated dist build if available)"
                className="w-full px-3 py-2 rounded-xl bg-black/60 border border-white/15 text-sm text-white placeholder-neutral-500 focus:outline-none focus:border-white/40"
              />
            </div>
            <div className="flex items-center gap-2 justify-end">
              <select
                aria-label="Lighthouse Form Factor"
                value={formFactor}
                onChange={(e) => setFormFactor(e.target.value as "desktop" | "mobile")}
                className="px-3 py-2 rounded-xl bg-black/60 border border-white/15 text-xs text-neutral-200 focus:outline-none"
              >
                <option value="desktop">Desktop Preset</option>
                <option value="mobile">Mobile Preset</option>
              </select>
              <button
                type="submit"
                disabled={isStarting}
                className="btn-silver disabled:opacity-50"
              >
                {isStarting ? "Starting..." : "Run Audit"}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-5 pt-1 text-xs text-neutral-300">
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={runBuild}
                onChange={(e) => setRunBuild(e.target.checked)}
                className="rounded border-white/25 bg-black/60"
              />
              <span>Run Isolated Production Build</span>
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={runLighthouse}
                onChange={(e) => setRunLighthouse(e.target.checked)}
                className="rounded border-white/25 bg-black/60"
              />
              <span>Run Lighthouse Performance</span>
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={checkOnlineOsv}
                onChange={(e) => setCheckOnlineOsv(e.target.checked)}
                className="rounded border-white/25 bg-black/60"
              />
              <span>Query OSV Dependency Advisories</span>
            </label>
          </div>
        </form>

        {pageError && (
          <div className="glass-panel p-4 rounded-xl border border-red-500/40 bg-red-950/20 text-xs text-red-200">
            {pageError}
          </div>
        )}

        {/* Recent Audits Strip */}
        {recentAudits.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-mono text-neutral-400 mr-1">Recent Audits:</span>
            {recentAudits.slice(0, 6).map((job) => (
              <button
                key={job.id}
                type="button"
                onClick={() => void handleSelectAudit(job.id)}
                className={`px-3 py-1.5 rounded-lg border font-mono transition-colors cursor-pointer ${
                  activeJob?.id === job.id
                    ? "bg-white/15 border-white/30 text-white"
                    : "bg-black/40 border-white/10 text-neutral-400 hover:text-white hover:border-white/25"
                }`}
              >
                {job.repository} · {job.status}
              </button>
            ))}
          </div>
        )}

        {/* Active Job Progress & Errors */}
        {activeJob && (
          <div className="glass-panel p-5 rounded-2xl border border-white/10 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2.5 flex-wrap">
                  <span className="text-base font-semibold text-white">{activeJob.repository}</span>
                  <span className="px-2 py-0.5 rounded-md border border-white/20 bg-white/10 text-[11px] font-mono text-neutral-100">
                    {activeJob.status}
                  </span>
                  <span className="text-xs font-mono text-neutral-400">
                    branch `{activeJob.branch}` · {activeJob.progress_percent}%
                  </span>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {isJobActive && (
                  <button
                    type="button"
                    onClick={() => void handleCancelActive()}
                    className="px-3 py-1.5 rounded-xl bg-red-500/20 hover:bg-red-500/30 border border-red-400/40 text-xs text-red-100 cursor-pointer"
                  >
                    Cancel Audit
                  </button>
                )}
                {report && (
                  <>
                    <button
                      type="button"
                      onClick={handleExportJson}
                      className="px-3 py-1.5 rounded-xl bg-white/10 hover:bg-white/20 border border-white/15 text-xs font-mono text-white cursor-pointer"
                    >
                      Export JSON
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExportMarkdown()}
                      className="px-3 py-1.5 rounded-xl bg-white/10 hover:bg-white/20 border border-white/15 text-xs font-mono text-white cursor-pointer"
                    >
                      Export Markdown
                    </button>
                  </>
                )}
              </div>
            </div>

            {/* Stage Chips */}
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2">
              {Object.entries(STAGE_LABELS).map(([stageKey, label]) => {
                const stState = activeJob.stage_states?.[stageKey]?.status || "PENDING";
                const chipClass =
                  stState === "COMPLETED"
                    ? "border-emerald-500/40 bg-emerald-950/30 text-emerald-200"
                    : stState === "RUNNING"
                    ? "border-sky-500/50 bg-sky-950/40 text-sky-100 animate-pulse"
                    : stState === "FAILED"
                    ? "border-red-500/50 bg-red-950/40 text-red-200"
                    : "border-white/10 bg-black/40 text-neutral-400";
                return (
                  <div key={stageKey} className={`px-2.5 py-2 rounded-xl border text-[11px] font-mono ${chipClass}`}>
                    <div className="truncate font-semibold">{label}</div>
                    <div className="text-[10px] opacity-80 mt-0.5">{stState}</div>
                  </div>
                );
              })}
            </div>

            {activeJob.error_category && (
              <div className="p-3 rounded-xl border border-amber-500/40 bg-amber-950/20 text-xs text-amber-100">
                <span className="font-mono font-semibold">[{activeJob.error_category}]</span>{" "}
                {activeJob.error_message}
              </div>
            )}

            {logs.length > 0 && (
              <details className="rounded-xl bg-black/50 border border-white/10 p-3 text-xs">
                <summary className="cursor-pointer font-mono text-neutral-300 select-none">
                  Execution Logs ({logs.length} events)
                </summary>
                <div className="mt-2 max-h-40 overflow-y-auto space-y-1 font-mono text-[11px] text-neutral-400 chat-scroll-container">
                  {logs.map((entry) => (
                    <div key={entry.seq}>
                      <span className="text-neutral-500">#{entry.seq}</span>{" "}
                      <span className="text-neutral-300">[{entry.level}]</span> {entry.message}
                    </div>
                  ))}
                </div>
              </details>
            )}
          </div>
        )}

        {/* Verified Report Dashboard */}
        {report && (
          <div className="space-y-6">
            {/* Summary Banner */}
            <div className="glass-card p-5 rounded-2xl border border-white/10 space-y-2">
              <div className="text-xs font-mono uppercase tracking-wider text-neutral-400">
                Executive Assessment
              </div>
              <p className="text-sm text-neutral-200 leading-relaxed">{report.executive_summary}</p>
              <div className="flex flex-wrap gap-2 pt-2">
                {report.intelligence.tech_stack.map((tech) => (
                  <span
                    key={tech}
                    className="px-2.5 py-1 rounded-lg bg-white/8 border border-white/12 text-xs font-mono text-neutral-200"
                  >
                    {tech}
                  </span>
                ))}
              </div>
            </div>

            {/* 4 Key Telemetry Cards */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {/* Card 1: Lighthouse / Performance */}
              <div className="glass-card p-4 rounded-2xl border border-white/10 space-y-2">
                <div className="flex items-center justify-between text-xs text-neutral-400 font-mono">
                  <span>Lighthouse Scores</span>
                  <span>{report.lighthouse?.status || "SKIPPED"}</span>
                </div>
                {report.lighthouse?.status === "COMPLETED" ? (
                  <div className="grid grid-cols-2 gap-2 pt-1 text-xs">
                    <div>
                      <div className="text-neutral-400">Perf</div>
                      <div className="text-lg font-semibold text-white">{report.lighthouse.scores.performance ?? "—"}</div>
                    </div>
                    <div>
                      <div className="text-neutral-400">A11y</div>
                      <div className="text-lg font-semibold text-white">{report.lighthouse.scores.accessibility ?? "—"}</div>
                    </div>
                    <div>
                      <div className="text-neutral-400">LCP</div>
                      <div className="font-mono text-neutral-200">
                        {report.lighthouse.metrics.largest_contentful_paint_ms != null
                          ? `${Math.round(report.lighthouse.metrics.largest_contentful_paint_ms)} ms`
                          : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-neutral-400">CLS</div>
                      <div className="font-mono text-neutral-200">
                        {report.lighthouse.metrics.cumulative_layout_shift ?? "—"}
                      </div>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-amber-200/90 pt-1">
                    {report.lighthouse?.reason || "Lighthouse metrics unavailable for this run."}
                  </p>
                )}
              </div>

              {/* Card 2: Bundle Size & Build */}
              <div className="glass-card p-4 rounded-2xl border border-white/10 space-y-2">
                <div className="flex items-center justify-between text-xs text-neutral-400 font-mono">
                  <span>Bundle &amp; Build</span>
                  <span>{report.build?.overall_status || "SKIPPED"}</span>
                </div>
                <div className="text-xl font-semibold text-white">
                  {report.bundle ? formatBytes(report.bundle.total_js_bytes) : "N/A"}
                </div>
                <div className="text-xs text-neutral-400 font-mono">
                  {report.bundle
                    ? `Gzip: ${formatBytes(report.bundle.total_js_gzip_bytes)} · Mode: ${report.bundle.measurement_mode}`
                    : "No JS bundle target"}
                </div>
              </div>

              {/* Card 3: Security & Secrets */}
              <div className="glass-card p-4 rounded-2xl border border-white/10 space-y-2">
                <div className="flex items-center justify-between text-xs text-neutral-400 font-mono">
                  <span className="inline-flex items-center gap-1">
                    <SecurityIcon className="w-3.5 h-3.5" /> Security Audit
                  </span>
                  <span>{report.security?.files_scanned ?? 0} files</span>
                </div>
                <div className="text-xl font-semibold text-white">
                  {(report.security?.critical_count ?? 0) + (report.security?.high_count ?? 0)} Critical/High
                </div>
                <div className="text-xs text-neutral-400 font-mono">
                  Deps checked: {report.security?.dependencies_checked ?? 0} ({report.security?.dependency_audit_source || "none"})
                </div>
              </div>

              {/* Card 4: AST Architecture & Commits */}
              <div className="glass-card p-4 rounded-2xl border border-white/10 space-y-2">
                <div className="flex items-center justify-between text-xs text-neutral-400 font-mono">
                  <span>Architecture &amp; Git</span>
                  <span>{report.commits.total_returned} commits</span>
                </div>
                <div className="text-xl font-semibold text-white">
                  {report.architecture?.circular_dependencies_count ?? 0} Cycles
                </div>
                <div className="text-xs text-neutral-400 font-mono">
                  {report.architecture?.files_analyzed ?? 0} src files · Avg complexity{" "}
                  {report.architecture?.average_complexity ?? "—"}
                </div>
              </div>
            </div>

            {/* Prioritized Findings Filter & List */}
            <div className="glass-panel p-5 rounded-2xl border border-white/10 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h2 className="text-base font-semibold text-white">
                    Verified Findings ({filteredFindings.length} / {findingSummary.total})
                  </h2>
                  <p className="text-xs text-neutral-400">
                    Critical {findingSummary.critical} · High {findingSummary.high} · Medium {findingSummary.medium} · Low {findingSummary.low}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Filter findings..."
                    className="px-3 py-1.5 rounded-xl bg-black/60 border border-white/15 text-xs text-white placeholder-neutral-500 focus:outline-none"
                  />
                  <select
                    aria-label="Filter by domain"
                    value={domainFilter}
                    onChange={(e) => setDomainFilter(e.target.value)}
                    className="px-2.5 py-1.5 rounded-xl bg-black/60 border border-white/15 text-xs text-neutral-200 focus:outline-none"
                  >
                    <option value="all">All Domains</option>
                    <option value="security">Security</option>
                    <option value="performance">Performance</option>
                    <option value="bundle">Bundle</option>
                    <option value="architecture">Architecture</option>
                  </select>
                  <select
                    aria-label="Filter by severity"
                    value={severityFilter}
                    onChange={(e) => setSeverityFilter(e.target.value)}
                    className="px-2.5 py-1.5 rounded-xl bg-black/60 border border-white/15 text-xs text-neutral-200 focus:outline-none"
                  >
                    <option value="all">All Severities</option>
                    <option value="critical">Critical</option>
                    <option value="high">High</option>
                    <option value="medium">Medium</option>
                    <option value="low">Low</option>
                  </select>
                </div>
              </div>

              {filteredFindings.length === 0 ? (
                <div className="p-6 text-center text-xs text-neutral-400 border border-dashed border-white/10 rounded-xl">
                  No findings match the current filter criteria.
                </div>
              ) : (
                <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1 chat-scroll-container">
                  {filteredFindings.map((f) => (
                    <div
                      key={f.id}
                      className="p-3.5 rounded-xl bg-black/45 border border-white/10 space-y-1.5"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`px-2 py-0.5 rounded-md border text-[10px] font-mono uppercase font-semibold ${
                            SEVERITY_BADGE[f.severity] || SEVERITY_BADGE.low
                          }`}
                        >
                          {f.severity}
                        </span>
                        <span
                          className={`px-2 py-0.5 rounded-md border text-[10px] font-mono ${
                            DOMAIN_BADGE[f.domain] || ""
                          }`}
                        >
                          {f.domain}
                        </span>
                        <span className="text-[11px] font-mono text-neutral-400">{f.rule_id}</span>
                        {f.file_path && (
                          <span className="text-[11px] font-mono text-neutral-300 truncate max-w-md">
                            {f.file_path}
                            {f.line ? `:${f.line}` : ""}
                          </span>
                        )}
                      </div>
                      <div className="text-sm font-medium text-white">{f.title}</div>
                      <p className="text-xs text-neutral-300">{f.detail}</p>
                      <p className="text-xs text-emerald-300/90">
                        <span className="font-mono text-emerald-400">Fix:</span> {f.recommendation}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Recent Commits & Recommendations */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="glass-panel p-5 rounded-2xl border border-white/10 space-y-3">
                <h2 className="text-base font-semibold text-white">Actionable Recommendations</h2>
                {report.recommendations.length === 0 ? (
                  <p className="text-xs text-neutral-400">No urgent recommendations raised.</p>
                ) : (
                  <ol className="list-decimal list-inside space-y-2 text-xs text-neutral-300">
                    {report.recommendations.map((rec, i) => (
                      <li key={i} className="leading-relaxed">
                        {rec}
                      </li>
                    ))}
                  </ol>
                )}
              </div>

              <div className="glass-panel p-5 rounded-2xl border border-white/10 space-y-3">
                <h2 className="text-base font-semibold text-white">
                  Recent Commit Activity ({report.commits.total_returned})
                </h2>
                {report.commits.recent_commits.length === 0 ? (
                  <p className="text-xs text-neutral-400">No recent commits retrieved.</p>
                ) : (
                  <div className="space-y-2 max-h-64 overflow-y-auto pr-1 chat-scroll-container text-xs">
                    {report.commits.recent_commits.map((c) => (
                      <div key={c.sha} className="flex items-start gap-2 border-b border-white/5 pb-2 last:border-b-0">
                        <span className="font-mono text-neutral-400 flex-shrink-0">{c.short_sha}</span>
                        <div className="min-w-0">
                          <div className="text-neutral-200 truncate">{c.message.split("\n")[0]}</div>
                          <div className="text-[11px] text-neutral-500">{c.author}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    );
  }
);
