import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

test("Issue: New logo assets exist and are linked in index.html", () => {
  const publicDir = path.resolve(__dirname, "../../../public");
  assert.ok(fs.existsSync(path.join(publicDir, "logo.png")), "logo.png must exist in public/");
  assert.ok(fs.existsSync(path.join(publicDir, "favicon.svg")), "favicon.svg must exist in public/");
  assert.ok(fs.existsSync(path.join(publicDir, "favicon.ico")), "favicon.ico must exist in public/");
  assert.ok(fs.existsSync(path.join(publicDir, "favicon.png")), "favicon.png must exist in public/");

  const indexHtml = fs.readFileSync(path.resolve(__dirname, "../../../index.html"), "utf-8");
  assert.ok(indexHtml.includes('/favicon.svg'), "index.html must reference /favicon.svg");
  assert.ok(indexHtml.includes('/favicon.png'), "index.html must reference /favicon.png");
  assert.ok(indexHtml.includes('/favicon.ico'), "index.html must reference /favicon.ico");
});

test("Issue: LogoIcon in Icons.tsx references new logo asset", () => {
  const iconsPath = path.resolve(__dirname, "../icons/Icons.tsx");
  const iconsContent = fs.readFileSync(iconsPath, "utf-8");

  assert.ok(iconsContent.includes('/logo.png'), "LogoIcon must reference /logo.png");
  assert.ok(iconsContent.includes('alt="Nexarion"'), "LogoIcon must maintain accessible alt text");
});

test("Issue: Assistant avatars and generating response state display Nexarion branding and live mascot", () => {
  const workspacePath = path.resolve(__dirname, "AIConversationWorkspace.tsx");
  const workspaceContent = fs.readFileSync(workspacePath, "utf-8");

  assert.ok(workspaceContent.includes("<LogoIcon"), "AIConversationWorkspace must render LogoIcon on historical assistant messages");
  assert.ok(workspaceContent.includes("<NexarionMascot"), "AIConversationWorkspace must render NexarionMascot for latest assistant avatar");
  assert.ok(
    workspaceContent.includes('className="flex md:hidden items-center gap-2 px-0.5 min-h-[24px] select-none"') &&
      workspaceContent.includes('<LogoIcon className="w-5 h-5 sm:w-[22px] sm:h-[22px]" />') &&
      workspaceContent.includes('<NexarionMascot useLiveStore={true} className="w-5 h-5 sm:w-[22px] sm:h-[22px] text-white" />'),
    "AIConversationWorkspace mobile response header must render clean logo/mascot without a square container box"
  );
  assert.ok(
    !workspaceContent.includes("flex w-7 h-7 sm:w-8 sm:h-8 rounded-lg sm:rounded-xl bg-white/[0.08] border"),
    "AIConversationWorkspace must not wrap the mobile response logo inside a square box container"
  );
  assert.ok(!workspaceContent.includes('>NX<'), "AIConversationWorkspace must replace text 'NX' with LogoIcon");

  const indicatorPath = path.resolve(__dirname, "AdaptiveStatusIndicator.tsx");
  const indicatorContent = fs.readFileSync(indicatorPath, "utf-8");

  assert.ok(indicatorContent.includes("<NexarionMascot"), "AdaptiveStatusIndicator must render dynamic NexarionMascot in status avatar");
  assert.ok(
    indicatorContent.includes('className="w-5 h-5 md:hidden flex-shrink-0 text-white"'),
    "AdaptiveStatusIndicator must render transparent mascot directly on mobile without a square box"
  );
  assert.ok(!indicatorContent.includes('>NX<'), "AdaptiveStatusIndicator must replace text 'NX' with NexarionMascot");
});

test("Welcome screen renders dynamic NexarionMascot instead of generic ChatIcon without decorative box", () => {
  const workspacePath = path.resolve(__dirname, "AIConversationWorkspace.tsx");
  const workspaceContent = fs.readFileSync(workspacePath, "utf-8");

  assert.ok(
    !workspaceContent.includes("<ChatIcon"),
    "AIConversationWorkspace must not render generic ChatIcon on the welcome screen"
  );
  assert.ok(
    workspaceContent.includes('data-testid="welcome-brand-logo"') &&
      workspaceContent.includes("<NexarionMascot") &&
      workspaceContent.includes('className="w-11 h-11 sm:w-14 sm:h-14 text-white"'),
    "Welcome screen must render centered responsive NexarionMascot without decorative box"
  );
});
