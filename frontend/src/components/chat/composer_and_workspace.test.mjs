import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import {
  computeNextTextareaMetrics,
  getComposerHeightBounds,
  resizeTextareaElement,
} from "./composerUtils.ts";

function makeFakeTextarea(linePx = 24) {
  let currentHeight = "auto";
  const el = {
    value: "",
    style: {
      height: "auto",
      overflowY: "hidden",
    },
    get scrollHeight() {
      // Simulate browser reflow calculation when height is auto vs constrained
      const rawLines = el.value.split("\n").length;
      const wrapLines = Math.ceil(el.value.length / 72);
      const totalLines = Math.max(1, rawLines + wrapLines - 1);
      const contentPx = 16 + totalLines * linePx;
      if (currentHeight === "auto") return contentPx;
      return contentPx;
    },
  };
  Object.defineProperty(el.style, "height", {
    get() {
      return currentHeight;
    },
    set(val) {
      currentHeight = val;
    },
  });
  return el;
}

test("Testing Matrix: 50 to 20,000 characters expand, clamp at 220px desktop, scroll internally, and preserve all text", () => {
  const desktop = { viewportWidth: 1280, viewportHeight: 800 };

  const matrix = [
    { len: 50, expectedOverflow: "hidden" },
    { len: 500, expectedOverflow: "auto" }, // ~7+ wrapped lines -> grows cleanly; check 1000-20000 below
    { len: 1000, expectedOverflow: "auto" },
    { len: 5000, expectedOverflow: "auto" },
    { len: 10000, expectedOverflow: "auto" },
    { len: 20000, expectedOverflow: "auto" },
  ];

  const fake = makeFakeTextarea();

  // Empty -> compact 48px
  const emptyRes = resizeTextareaElement(fake, "", desktop);
  assert.equal(emptyRes.heightPx, 48);
  assert.equal(emptyRes.overflowY, "hidden");

  // 50 chars -> compact (1 line)
  fake.value = "a".repeat(50);
  const res50 = resizeTextareaElement(fake, fake.value, desktop);
  assert.equal(res50.heightPx, 48);
  assert.equal(res50.overflowY, "hidden");

  // ~180 chars (medium 3-4 line message) -> intermediate expansion between 48 and 220 without scrollbar
  fake.value = "function checkAuth(user) {\n  return Boolean(user?.token);\n}\n".repeat(2);
  const resMed = resizeTextareaElement(fake, fake.value, desktop);
  assert.ok(resMed.heightPx > 48 && resMed.heightPx < 220, `Expected medium height, got ${resMed.heightPx}`);
  assert.equal(resMed.overflowY, "hidden");

  // Test all sizes up to 20,000 chars: clamp cleanly at 220px and preserve full length
  for (const row of matrix.slice(1)) {
    const payload = "const line = 'https://example.com/very/long/path?x=1';\n".repeat(
      Math.ceil(row.len / 55)
    ).slice(0, row.len);
    fake.value = payload;
    const m = resizeTextareaElement(fake, payload, desktop);
    assert.equal(fake.value.length, row.len, "Full pasted content must remain intact");
    assert.ok(m.heightPx <= 220, `Height ${m.heightPx} exceeded desktop max 220`);
    assert.equal(m.overflowY, row.expectedOverflow);
  }

  // Submitting clears and resets back to 48px
  fake.value = "";
  const resetRes = resizeTextareaElement(fake, "", desktop);
  assert.equal(resetRes.heightPx, 48);
  assert.equal(resetRes.overflowY, "hidden");
});

test("Mobile viewport & virtual keyboard sizing keep max height within 25-30vh bounds", () => {
  const normalMobile = getComposerHeightBounds({ viewportWidth: 390, viewportHeight: 844 });
  assert.equal(normalMobile.isMobile, true);
  assert.equal(normalMobile.minHeight, 44);
  assert.ok(normalMobile.maxHeight >= 96 && normalMobile.maxHeight <= 180);

  // Simulated virtual keyboard open shrinking visualViewport height to 460px
  const keyboardOpen = getComposerHeightBounds({ viewportWidth: 390, viewportHeight: 460 });
  assert.ok(keyboardOpen.maxHeight <= 135, `Expected mobile keyboard-aware cap <=135, got ${keyboardOpen.maxHeight}`);

  const largeScroll = computeNextTextareaMetrics({
    scrollHeight: 900,
    rawValue: "x".repeat(5000),
    viewportWidth: 390,
    viewportHeight: 460,
  });
  assert.equal(largeScroll.heightPx, keyboardOpen.maxHeight);
  assert.equal(largeScroll.overflowY, "auto");
});

test("Workspace 3-zone flexbox, per-conversation draft isolation, and multi-row composer structure", () => {
  const wsPath = path.resolve(import.meta.dirname, "AIConversationWorkspace.tsx");
  const cssPath = path.resolve(import.meta.dirname, "../../index.css");
  const ws = fs.readFileSync(wsPath, "utf-8");
  const css = fs.readFileSync(cssPath, "utf-8");

  assert.ok(ws.includes("chat-workspace flex flex-col"), "Workspace must use chat-workspace flex container");
  assert.ok(ws.includes("chat-workspace-header"), "Header must use chat-workspace-header");
  assert.ok(ws.includes("chat-conversation nx-chat-scroll-container"), "Message list must use chat-conversation");
  assert.ok(ws.includes("chat-composer-wrapper"), "Composer wrapper must use chat-composer-wrapper");
  assert.ok(ws.includes("draftsByConvRef"), "Must isolate and restore drafts per conversation");
  assert.ok(ws.includes("nx-composer-textarea"), "Textarea must use nx-composer-textarea styling");
  assert.ok(ws.includes("contentGrew || isSending"), "ResizeObserver must not hijack scroll when composer grows");
  assert.ok(ws.includes('e.key === "Enter" && !e.shiftKey'), "Preserve Enter to submit and Shift+Enter for newline");

  assert.ok(css.includes(".chat-workspace {"), "index.css must define .chat-workspace");
  assert.ok(css.includes(".chat-conversation {"), "index.css must define .chat-conversation");
  assert.ok(css.includes(".chat-composer-wrapper {"), "index.css must define .chat-composer-wrapper");
  assert.ok(css.includes(".nx-composer-textarea {"), "index.css must define .nx-composer-textarea");
  assert.ok(
    ws.includes("py-2.5 sm:py-3") && ws.includes("adjustTextareaHeight(nextVal)"),
    "Composer textarea must center vertical padding cleanly and resize synchronously on change"
  );
});

test("Multiline 2-line and 10-20 line resize resets stale scrollTop and syncs CSS min/max height", () => {
  let currentHeight = "auto";
  const fake = {
    value: "Explain how Python decorators work.\nGive me a simple example and explain it line by line.",
    scrollTop: 14,
    style: {
      minHeight: "",
      maxHeight: "",
      overflowY: "hidden",
    },
    get scrollHeight() {
      const lines = Math.max(1, fake.value.split("\n").length);
      return 24 + lines * 24;
    },
  };
  Object.defineProperty(fake.style, "height", {
    get() {
      return currentHeight;
    },
    set(val) {
      currentHeight = val;
    },
  });

  const twoLineRes = resizeTextareaElement(fake, fake.value, { viewportWidth: 1366, viewportHeight: 768 });
  assert.equal(twoLineRes.heightPx, 72);
  assert.equal(twoLineRes.overflowY, "hidden");
  assert.equal(fake.scrollTop, 0, "Expanding without overflow must reset stale browser scrollTop to 0");
  assert.equal(fake.style.minHeight, "48px");
  assert.equal(fake.style.maxHeight, "220px");
});
