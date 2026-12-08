import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

import {
  filterAuditFindings,
  formatBytes,
  parseRepoInputSlug,
  summarizeFindingCounts,
} from "../utils/auditUtils.ts";
import { getPathFromView, getViewFromPath } from "../utils/router.ts";
import { computeDocumentTitle } from "../hooks/useDocumentTitle.ts";

test("router maps /audit and /audits cleanly", () => {
  assert.deepEqual(getViewFromPath("/audit"), { view: "audit" });
  assert.deepEqual(getViewFromPath("/audits"), { view: "audit" });
  assert.equal(getPathFromView("audit"), "/audit");
  assert.equal(
    computeDocumentTitle({
      currentView: "audit",
      activeConversation: null,
      conversations: [],
    }),
    "Repository Audit — Nexarion"
  );
});

test("parseRepoInputSlug supports owner/repo and full GitHub URLs", () => {
  assert.deepEqual(parseRepoInputSlug("kaushalkr585-cmd/Ragvion"), {
    owner: "kaushalkr585-cmd",
    repo: "Ragvion",
  });
  assert.deepEqual(parseRepoInputSlug("https://github.com/octo/demo.git"), {
    owner: "octo",
    repo: "demo",
  });
  assert.equal(parseRepoInputSlug("invalid-slug"), null);
});

test("filterAuditFindings and summarizeFindingCounts filter accurately", () => {
  const sample = [
    {
      id: "1",
      domain: "security",
      severity: "critical",
      rule_id: "SEC-KEY002",
      title: "Exposed token",
      detail: "Masked credential",
      file_path: "backend/app.py",
      line: 12,
      recommendation: "Rotate token",
    },
    {
      id: "2",
      domain: "bundle",
      severity: "high",
      rule_id: "BND-SIZE001",
      title: "Oversized JS chunk",
      detail: "Vendor exceeds budget",
      file_path: "dist/assets/index.js",
      recommendation: "Split bundle",
    },
    {
      id: "3",
      domain: "architecture",
      severity: "medium",
      rule_id: "ARCH-DUP001",
      title: "Duplicate logic",
      detail: "Shared helper copy",
      file_path: "src/a.ts",
      recommendation: "Extract utility",
    },
  ];

  assert.deepEqual(summarizeFindingCounts(sample), {
    total: 3,
    critical: 1,
    high: 1,
    medium: 1,
    low: 0,
  });

  assert.equal(filterAuditFindings(sample, { domain: "security" }).length, 1);
  assert.equal(filterAuditFindings(sample, { severity: "high" }).length, 1);
  assert.equal(filterAuditFindings(sample, { query: "vendor" }).length, 1);
  assert.equal(formatBytes(2048), "2.0 KB");
});

test("AuditDashboardPage and Sidebar are wired properly in source", () => {
  const sidebarSrc = fs.readFileSync(
    new URL("../components/layout/Sidebar.tsx", import.meta.url),
    "utf8"
  );
  const appSrc = fs.readFileSync(new URL("../App.tsx", import.meta.url), "utf8");
  const pageSrc = fs.readFileSync(
    new URL("./AuditDashboardPage.tsx", import.meta.url),
    "utf8"
  );

  assert.match(sidebarSrc, /id:\s*"audit"/);
  assert.match(appSrc, /AuditDashboardPage/);
  assert.match(pageSrc, /Export JSON/);
  assert.match(pageSrc, /Export Markdown/);
  assert.match(pageSrc, /chat-scroll-container/);
});

test("global CSS insets select dropdown arrow cleanly from right border", () => {
  const cssSrc = fs.readFileSync(new URL("../index.css", import.meta.url), "utf8");
  assert.match(cssSrc, /select:not\(\[multiple\]\):not\(\[size\]\)/);
  assert.match(cssSrc, /background-position:\s*right\s+0\.85rem\s+center/);
  assert.match(cssSrc, /padding-right:\s*2\.5rem/);
});
