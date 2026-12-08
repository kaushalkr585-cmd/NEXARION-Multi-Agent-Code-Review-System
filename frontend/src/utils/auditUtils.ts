import type { AuditFindingItem } from "../types";

export function parseRepoInputSlug(raw: string): { owner: string; repo: string } | null {
  const clean = (raw || "").trim();
  if (!clean) return null;

  const urlMatch = clean.match(/github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)/i);
  if (urlMatch) {
    return {
      owner: urlMatch[1],
      repo: urlMatch[2].replace(/\.git$/i, ""),
    };
  }

  const parts = clean.replace(/^\/+|\/+$/g, "").split("/");
  if (parts.length === 2 && parts[0] && parts[1]) {
    return { owner: parts[0], repo: parts[1].replace(/\.git$/i, "") };
  }
  return null;
}

export function formatBytes(bytes: number | null | undefined): string {
  const n = Number(bytes || 0);
  if (n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

export function filterAuditFindings(
  findings: AuditFindingItem[],
  opts: {
    domain?: string;
    severity?: string;
    query?: string;
  }
): AuditFindingItem[] {
  const domainFilter = (opts.domain || "all").toLowerCase();
  const sevFilter = (opts.severity || "all").toLowerCase();
  const q = (opts.query || "").trim().toLowerCase();

  return findings.filter((item) => {
    if (domainFilter !== "all" && item.domain !== domainFilter) return false;
    if (sevFilter !== "all" && item.severity !== sevFilter) return false;
    if (q) {
      const hay = `${item.title} ${item.detail} ${item.rule_id} ${item.file_path || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export function summarizeFindingCounts(findings: AuditFindingItem[]): {
  total: number;
  critical: number;
  high: number;
  medium: number;
  low: number;
} {
  let critical = 0;
  let high = 0;
  let medium = 0;
  let low = 0;
  for (const f of findings) {
    if (f.severity === "critical") critical += 1;
    else if (f.severity === "high") high += 1;
    else if (f.severity === "medium") medium += 1;
    else low += 1;
  }
  return { total: findings.length, critical, high, medium, low };
}
