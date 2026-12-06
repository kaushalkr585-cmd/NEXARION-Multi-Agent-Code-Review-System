import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const CSS_PATH = path.resolve(import.meta.dirname, "../../index.css");
const WORKSPACE_PATH = path.resolve(import.meta.dirname, "AIConversationWorkspace.tsx");
const SIDEBAR_PATH = path.resolve(import.meta.dirname, "../layout/Sidebar.tsx");

test("ChatGPT-style visible scrollbar tokens and selectors apply to chat and sidebar containers", () => {
  const css = fs.readFileSync(CSS_PATH, "utf-8");

  assert.ok(css.includes("--scrollbar-width: 8px;"), "Expected 8px scrollbar width token");
  assert.ok(css.includes("--scrollbar-thumb: #555555;"), "Expected #555555 thumb color token");
  assert.ok(css.includes("--scrollbar-thumb-hover: #777777;"), "Expected #777777 hover thumb color token");
  assert.ok(css.includes("--scrollbar-radius: 10px;"), "Expected 10px rounded corner radius token");

  // Chromium & Firefox rules scoped specifically to chat and sidebar scroll containers
  assert.ok(
    css.includes(".nx-chat-scroll-container,") && css.includes(".sidebar-scroll-area"),
    "Scrollbar styling must target both .nx-chat-scroll-container and .sidebar-scroll-area"
  );
  assert.ok(
    css.includes(".nx-chat-scroll-container::-webkit-scrollbar,") &&
      css.includes(".sidebar-scroll-area::-webkit-scrollbar"),
    "WebKit scrollbar width rules must target chat and sidebar scroll containers"
  );
  assert.ok(
    css.includes("scrollbar-width: auto;"),
    "Firefox scrollbar-width must be visible (auto), never hidden (none)"
  );
  assert.ok(
    css.includes("scrollbar-color: var(--scrollbar-thumb) var(--scrollbar-track);"),
    "Firefox scrollbar-color must use #555555 thumb over transparent track"
  );
  assert.ok(
    !css.includes(".nx-chat-scroll-container {\n  scrollbar-width: none") &&
      !css.includes(".sidebar-scroll-area {\n  scrollbar-width: none"),
    "Must never hide chat or sidebar scrollbars with scrollbar-width: none"
  );
});

test("Main chat and sidebar containers maintain overflow-y-auto and overflow-x-hidden without nesting issues", () => {
  const ws = fs.readFileSync(WORKSPACE_PATH, "utf-8");
  const sb = fs.readFileSync(SIDEBAR_PATH, "utf-8");

  assert.ok(
    ws.includes("nx-chat-scroll-container flex-1 min-h-0 min-w-0 overflow-y-auto overflow-x-hidden"),
    "AIConversationWorkspace message list must use nx-chat-scroll-container with overflow-y-auto and overflow-x-hidden"
  );
  assert.ok(
    sb.includes('data-testid="sidebar-history-scroll"') &&
      sb.includes("sidebar-scroll-area flex-1 min-h-0 overflow-y-auto overscroll-y-contain overflow-x-hidden"),
    "Sidebar history container must use sidebar-scroll-area with independent overflow-y-auto and overflow-x-hidden"
  );
});
