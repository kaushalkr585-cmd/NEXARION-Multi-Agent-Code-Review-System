import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Sidebar } from "../layout/Sidebar.tsx";

const SIDEBAR_PATH = path.resolve(import.meta.dirname, "../layout/Sidebar.tsx");
const APP_PATH = path.resolve(import.meta.dirname, "../../App.tsx");

function makeConversations(count) {
  return Array.from({ length: count }, (_, idx) => ({
    id: `conv-${idx + 1}`,
    title: `Conversation Thread #${idx + 1} with long title for overflow testing`,
    mode: "normal",
    is_pinned: false,
    is_archived: false,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  }));
}

function makeReviews(count) {
  return Array.from({ length: count }, (_, idx) => ({
    id: `rev-${idx + 1}`,
    repository_name: `nexarion/repo-${(idx % 5) + 1}`,
    pr_identifier: `#${100 + idx}`,
    title: `GitHub PR #${100 + idx}: Automated audit check ${idx + 1}`,
    provider: "llm",
    model_name: "nemotron",
    agents_used: ["security", "quality"],
    finding_count: idx % 7,
    has_critical: idx % 4 === 0,
    duration_seconds: 1.5,
    created_at: new Date().toISOString(),
  }));
}

test("Sidebar renders fixed header/nav, stationary fixed GitHub PR section, single shared history scroll container, and fixed bottom controls", () => {
  const html = renderToStaticMarkup(
    React.createElement(Sidebar, {
      currentView: "chat",
      onSelectView: () => {},
      conversations: [
        {
          id: "pin-1",
          title: "Pinned Alpha",
          mode: "normal",
          is_pinned: true,
          is_archived: false,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
        ...makeConversations(120),
      ],
      activeConversationId: "conv-3",
      onSelectConversation: () => {},
      onNewChat: () => {},
      onNewReview: () => {},
      onOpenSearch: () => {},
      onOpenGitHub: () => {},
      reviews: makeReviews(120),
      user: {
        id: "user-1",
        name: "Kushal",
        email: "kushal@nexarion.dev",
        role: "user",
        github_connected: true,
      },
      onOpenSettings: () => {},
      onLogout: () => {},
      onOpenAuth: () => {},
      isMobileOpen: true,
      onCloseMobile: () => {},
      sidebarWidth: 280,
      onResizeWidth: () => {},
    })
  );

  assert.ok(html.includes('data-testid="sidebar-github-pr-section"'));
  assert.ok(html.includes('data-testid="sidebar-history-scroll"'));
  assert.ok(html.includes('data-testid="sidebar-pinned-section"'));
  assert.ok(html.includes('data-testid="sidebar-reviews-section"'));
  assert.ok(html.includes('data-testid="sidebar-bottom-section"'));
  assert.ok(html.includes('data-testid="sidebar-account-trigger"'));

  // All 120 conversations, pinned items, and all 120 reviews must be rendered inside the shared history scroll area
  assert.ok(html.includes("Pinned Alpha"));
  assert.ok(html.includes("Conversation Thread #1 "));
  assert.ok(html.includes("Conversation Thread #120 "));
  assert.ok(html.includes("GitHub PR #100:"));
  assert.ok(html.includes("GitHub PR #219:"));

  // Minimal account row: shows display name without leaking email or subscription plan labels
  assert.ok(html.includes("Kushal"));
  assert.ok(!html.includes("kushal@nexarion.dev"), "Email must only appear inside dropdown menu, not in fixed sidebar row");
  assert.ok(!html.includes("Upgrade plan"));
  assert.ok(!html.includes("Upgrade Plan"));

  // Verify two-section structural ordering:
  // 1. Single Scrollable Main Navigation (New Chat, Search, Nav, GitHub PRs, Pinned, Conversations, Reviews)
  // 2. Fixed Bottom Section (minimal User Account trigger only when authenticated; Settings lives inside AccountDropdown)
  const historyScrollIdx = html.indexOf('data-testid="sidebar-history-scroll"');
  const navIdx = html.indexOf('aria-label="Main navigation"');
  const prSectionIdx = html.indexOf('data-testid="sidebar-github-pr-section"');
  const pinnedIdx = html.indexOf('data-testid="sidebar-pinned-section"');
  const reviewsIdx = html.indexOf('data-testid="sidebar-reviews-section"');
  const bottomIdx = html.indexOf('data-testid="sidebar-bottom-section"');
  const accountIdx = html.indexOf('data-testid="sidebar-account-trigger"');

  assert.ok(historyScrollIdx > -1, "Scrollable main navigation container must exist");
  assert.ok(navIdx > historyScrollIdx, "Main navigation must scroll inside the scrollable main container");
  assert.ok(prSectionIdx > navIdx, "GitHub PR section must follow main navigation inside scrollable main");
  assert.ok(pinnedIdx > prSectionIdx, "Pinned section must be inside the same scrollable container");
  assert.ok(reviewsIdx > pinnedIdx, "Reviews section must follow conversations inside the scrollable container");
  assert.ok(bottomIdx > reviewsIdx, "Fixed bottom section must sit cleanly after the scrollable main section");
  assert.ok(accountIdx > bottomIdx, "Account row must live inside fixed bottom section");
  assert.ok(!html.includes("Settings</span>"), "Duplicate standalone Settings button must not appear in sidebar when signed in");
});

test("AccountDropdown defines required menu actions and omits Personalization, Help, and subscription entries", () => {
  const dropdownPath = path.resolve(import.meta.dirname, "../layout/AccountDropdown.tsx");
  assert.ok(fs.existsSync(dropdownPath), "AccountDropdown.tsx must exist");
  const src = fs.readFileSync(dropdownPath, "utf8");

  for (const label of ["Profile", "Settings", "Log out"]) {
    assert.ok(src.includes(label), `AccountDropdown must include menu item: ${label}`);
  }
  for (const forbidden of ["Personalization", "Help", "Upgrade", "Billing", "Pricing", "Plus", "Pro", "Go"]) {
    assert.ok(
      !new RegExp(`\\b${forbidden}\\b`).test(src),
      `AccountDropdown must NOT include removed/subscription term: ${forbidden}`
    );
  }
  assert.ok(src.includes("Escape"), "AccountDropdown must close on Escape");
  assert.ok(src.includes("mousedown"), "AccountDropdown must close on outside click");
  assert.ok(src.includes("createPortal"), "AccountDropdown must portal to avoid sidebar overflow clipping");
});

test("Sidebar.tsx layout enforces a single shared history scroll container without nested overflow-y-auto elements", () => {
  const src = fs.readFileSync(SIDEBAR_PATH, "utf8");

  // Single dedicated history wrapper with flex-1 min-h-0 overflow-y-auto overscroll-y-contain
  const scrollMatches = src.match(/flex-1 min-h-0 overflow-y-auto overscroll-y-contain/g) || [];
  assert.equal(
    scrollMatches.length,
    1,
    "Sidebar must have exactly 1 shared scroll container for history (pinned + recent + reviews) without nested overflow-y-auto"
  );

  // Fixed header, main nav, GitHub PR section, and bottom controls must use flex-shrink-0
  const shrinkMatches = src.match(/flex-shrink-0/g) || [];
  assert.ok(shrinkMatches.length >= 4, "Header, nav, GitHub PR, and bottom controls must be flex-shrink-0");
  assert.ok(!src.includes("reviews.slice(0, 5)"), "Recent Reviews must not truncate reviews at 5 items");
});

test("App.tsx does not eagerly crawl GitHub pull requests on startup/normal chat load", () => {
  const appSrc = fs.readFileSync(APP_PATH, "utf8");
  const loadStart = appSrc.indexOf("const loadUserData = async");
  assert.ok(loadStart !== -1);
  const checkAuthIdx = appSrc.indexOf("const checkAuthAndInitialize", loadStart);
  assert.ok(checkAuthIdx !== -1);
  const lazyEffectIdx = appSrc.indexOf("useEffect(() => {", loadStart);
  const loadEnd = lazyEffectIdx !== -1 && lazyEffectIdx < checkAuthIdx ? lazyEffectIdx : checkAuthIdx;
  const loadBlock = appSrc.slice(loadStart, loadEnd);
  assert.ok(
    !loadBlock.includes("fetchPullRequests()"),
    "loadUserData must not automatically call fetchPullRequests() in background during normal chat load"
  );
  assert.match(
    appSrc,
    /currentView === "prs" && user\?\.github_connected/
  );
});

test("CSS and App layout integrate centralized --sidebar-width, dynamic resizing, and responsive drawer architecture", () => {
  const cssPath = path.resolve(import.meta.dirname, "../../index.css");
  const css = fs.readFileSync(cssPath, "utf8");
  const appSrc = fs.readFileSync(APP_PATH, "utf8");

  // :root defines --sidebar-width and --sidebar-collapsed-width
  assert.match(css, /--sidebar-width:\s*260px;/);
  assert.match(css, /--sidebar-collapsed-width:\s*0px;/);

  // Resize handle styles
  assert.match(css, /\.sidebar-resize-handle/);
  assert.match(css, /cursor:\s*col-resize;/);

  // App.tsx manages sidebar width state and passes to Sidebar
  assert.match(appSrc, /const\s*\[sidebarWidth,\s*setSidebarWidth\]\s*=\s*useState/);
  assert.match(appSrc, /nexarion_sidebar_width/);
  assert.match(appSrc, /--sidebar-width/);
  assert.match(appSrc, /main-layout-content/);
});

test("Sidebar desktop resize handle renders and controls dynamic width", () => {
  const html = renderToStaticMarkup(
    React.createElement(Sidebar, {
      currentView: "chat",
      onSelectView: () => {},
      conversations: makeConversations(5),
      activeConversationId: "conv-1",
      onSelectConversation: () => {},
      onNewChat: () => {},
      onNewReview: () => {},
      reviews: makeReviews(2),
      user: null,
      onOpenSettings: () => {},
      onLogout: () => {},
      onOpenAuth: () => {},
      sidebarWidth: 320,
      onResizeWidth: () => {},
    })
  );

  // Resize handle must be present on desktop
  assert.ok(html.includes('class="sidebar-resize-handle hidden md:block"'));
  assert.ok(html.includes('role="separator"'));
  assert.ok(html.includes('aria-label="Resize sidebar"'));

  // Dedicated width data attribute and dynamic style applied
  assert.ok(html.includes('data-sidebar-width="320"'));
  assert.ok(html.includes('style="width:var(--sidebar-width)"'));
});
