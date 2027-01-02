import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import {
  ALL_MASCOT_EMOTIONS,
  classifyConversationalEmotion,
  createEmotionStore,
  createInitialEmotionState,
  DEFAULT_EMOTION_CONFIG,
  expireTransientEmotion,
  isComplexTaskCompletion,
  MASCOT_EMOTION_LABELS,
  reduceEmotionState,
} from "./nexarionEmotionEngine.ts";
import {
  computeCursorGazeOffset,
  computeCursorTargetWithDeadzone,
  computeGazeGeometryFromSpring,
  computePointerSpeedPxPerMs,
  computeUpwardLookAdjustment,
  computeViewportFollowVector,
  createInitialTrackingSpringState,
  createMascotAnimationController,
  FAST_CURSOR_SPEED_THRESHOLD,
  getBlinkProfileForEmotion,
  getEyeSaccadeCandidates,
  stepEyeHeadTrackingSpring,
} from "./nexarionAnimationController.ts";
import {
  getEmotionGeometrySpec,
  NEXARION_CHEEKS_PATH,
  NEXARION_EARS_PATH,
  NEXARION_LEFT_EYE_PATH,
  NEXARION_RIGHT_EYE_PATH,
  NexarionMascot,
} from "./NexarionMascot.tsx";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ALL_EMOTIONS = [...ALL_MASCOT_EMOTIONS];

test("NexarionMascot renders all 27 emotions with exact fox SVG geometry and strictly transparent background", () => {
  assert.equal(ALL_EMOTIONS.length, 27, "Includes core, conversational and repository reactions");
  const renderedTransforms = new Set();

  for (const emotion of ALL_EMOTIONS) {
    assert.ok(MASCOT_EMOTION_LABELS[emotion], `Provides human-visible label for ${emotion}`);
    const html = renderToStaticMarkup(
      React.createElement(NexarionMascot, {
        emotion,
        size: 48,
        interactive: false,
      }),
    );

    assert.ok(html.includes(`data-emotion="${emotion}"`), `Renders emotion=${emotion}`);
    assert.ok(html.includes('data-mascot-eye="left"'), "Includes independent left eye group");
    assert.ok(html.includes('data-mascot-eye="right"'), "Includes independent right eye group");
    assert.ok(html.includes(NEXARION_EARS_PATH), "Preserves original ears & brow geometry");
    assert.ok(html.includes(NEXARION_CHEEKS_PATH), "Preserves original cheeks & whiskers geometry");
    assert.ok(html.includes(NEXARION_LEFT_EYE_PATH), "Preserves exact left eye path");
    assert.ok(html.includes(NEXARION_RIGHT_EYE_PATH), "Preserves exact right eye path");
    assert.ok(html.includes('fill="none"'), "SVG wrapper preserves transparent fill=none");
    assert.ok(html.includes("background:transparent"), "Explicit transparent background style");
    assert.ok(!/<rect[^>]*fill=/i.test(html), "Must not introduce opaque background <rect>");
    assert.ok(
      !html.includes("#000000") && !html.includes("#ffffff"),
      "Uses adaptive currentColor without hardcoded opaque fills",
    );
    assert.ok(html.includes('data-mascot-ears="true"'), "Includes independent ears layer");
    assert.ok(html.includes('data-mascot-ear="left"'), "Includes independent clipped left ear");
    assert.ok(html.includes('data-mascot-ear="right"'), "Includes independent clipped right ear");
    assert.ok(html.includes('data-mascot-muzzle="true"'), "Includes muzzle sniff/breath layer");
    assert.ok(html.includes('data-mascot-vibrissa="left"'), "Includes independent left vibrissae layer");
    assert.ok(html.includes('data-mascot-vibrissa="right"'), "Includes independent right vibrissae layer");
    assert.ok(html.includes('class="nx-mascot-eye-anim"'), "Includes animated eye scan sublayer");
    if (emotion === "sleeping") {
      assert.ok(html.includes('data-mascot-zzz="true"'), "Sleeping state renders floating zzzz animation");
      assert.ok(html.includes("nx-mascot-z--4"), "Sleeping state includes 4 staggered z glyphs");
    } else {
      assert.ok(!html.includes('data-mascot-zzz="true"'), "Non-sleeping states hide floating zzzz glyphs");
    }
    if (
      emotion === "thinking" ||
      emotion === "focused" ||
      emotion === "attentive" ||
      emotion === "investigating"
    ) {
      assert.ok(html.includes('data-mascot-thinking="true"'), `Generating state ${emotion} renders thinking trail`);
      assert.ok(html.includes("nx-mascot-thought-dot--3"), "Includes 3 animated thought dots");
    } else {
      assert.ok(!html.includes('data-mascot-thinking="true"'), `Non-generating state ${emotion} hides thinking trail`);
    }
    if (emotion === "concerned") {
      assert.ok(html.includes('data-mascot-cue="alert"'), "Concerned state shows ! alert cue");
    } else if (emotion === "dubious") {
      assert.ok(html.includes('data-mascot-cue="question"'), "Dubious state shows ? cue");
    } else if (emotion === "relieved" || emotion === "proud") {
      assert.ok(html.includes('data-mascot-cue="check"'), `${emotion} state shows check cue`);
    }
    assert.ok(html.includes("<clipPath"), "Slices cheeks & vibrissae cleanly via SVG clipPath");
    assert.ok(
      html.includes('<g transform="translate(50 50)"><g data-mascot-head="true"'),
      "Must isolate SVG translate(50 50) from CSS head transform to avoid coordinate shift",
    );

    const spec = getEmotionGeometrySpec(emotion);
    renderedTransforms.add(
      `${spec.leftEyeScaleX}:${spec.leftEyeScaleY}:${spec.leftEyeRotateDeg}:${spec.rightEyeScaleY}:${spec.headTransform}`,
    );
  }

  assert.equal(
    renderedTransforms.size,
    ALL_EMOTIONS.length,
    "Each expression must produce distinct facial/eye geometry",
  );
});

test("NexarionMascot CSS enforces transparent backgrounds, tracking rules, click ack, and prefers-reduced-motion", () => {
  const css = fs.readFileSync(path.join(__dirname, "NexarionMascot.css"), "utf-8");
  assert.ok(css.includes("background: transparent;"));
  assert.ok(css.includes(".nx-mascot-head--tracking"));
  assert.ok(css.includes(".nx-mascot-ears--tracking"));
  assert.ok(css.includes(".nx-mascot-vibrissa--tracking"));
  assert.ok(css.includes(".nx-mascot-eye--tracking"));
  assert.ok(css.includes(".nx-mascot-motion-shell--clicked"));
  assert.ok(css.includes("nxMascotWhiskerIdleL"));
  assert.ok(css.includes("nxMascotWhiskerPerkR"));
  assert.ok(css.includes("nxMascotEarIdleL"));
  assert.ok(css.includes("nxMascotEarIdleR"));
  assert.ok(css.includes("nxMascotEarFlickL"));
  assert.ok(css.includes("nxMascotEarWiggleR"));
  assert.ok(css.includes("nxMascotMuzzleSniff"));
  assert.ok(css.includes("nxMascotEyeThinkingScan"));
  assert.ok(css.includes("nxMascotEyeStreamRead"));
  assert.ok(css.includes("nxMascotGeneratingBreath"));
  assert.ok(css.includes("nxMascotThoughtWave"));
  assert.ok(css.includes(".nx-mascot-thought-dot--3"));
  assert.ok(css.includes("nxMascotCuePop"));
  assert.ok(css.includes("nxMascotWakeShake"));
  assert.ok(css.includes("nxMascotRelievedSigh"));
  assert.ok(css.includes("nxMascotDrowsyNod"));
  assert.ok(css.includes("nxMascotZzzFloat"));
  assert.ok(css.includes(".nx-mascot-z--4"));
  assert.ok(css.includes("prefers-reduced-motion: reduce"));
  assert.ok(!/@keyframes\s+bounce/i.test(css), "No cartoon bounce animation");
});

test("Cursor awareness computes deadzone, eye-first head-following spring sequence, and neutral return", () => {
  const left = computeCursorGazeOffset(-1, 0);
  const right = computeCursorGazeOffset(1, 0);
  const up = computeCursorGazeOffset(0, -1);
  const down = computeCursorGazeOffset(0, 1);
  const over = computeCursorGazeOffset(5, -4);

  assert.ok(left.x < 0 && right.x > 0 && left.x === -right.x, "Horizontal tracking is symmetric");
  assert.ok(up.y < 0 && down.y > 0 && up.y === -down.y, "Vertical tracking is symmetric");
  assert.deepEqual(over, { x: 4.2, y: -2.8 }, "Clamps out-of-range offsets safely");

  // Center deadzone avoids trembling when cursor is close to mascot center
  assert.deepEqual(computeCursorTargetWithDeadzone(4, -5, 240, 12), { normX: 0, normY: 0 });
  const targetUpRight = computeCursorTargetWithDeadzone(180, -240, 240, 12);
  assert.ok(targetUpRight.normX > 0.5 && targetUpRight.normY < -0.6);

  // Eye-first, head-following spring: on initial engagement eyes react first while head lags behind
  let spring = createInitialTrackingSpringState();
  let step = stepEyeHeadTrackingSpring(spring, targetUpRight, true, 0.016);
  spring = step.state;
  assert.ok(Math.abs(spring.eyeY.pos) > 0.01, "Eyes respond immediately on first frame");
  assert.equal(spring.headY.pos, 0, "Head pauses for natural attention delay before following");

  // Over ~120ms, head begins turning smoothly after eyes
  for (let i = 0; i < 8; i++) {
    step = stepEyeHeadTrackingSpring(spring, targetUpRight, true, 0.016);
    spring = step.state;
  }
  assert.ok(
    Math.abs(spring.eyeY.pos) > Math.abs(spring.headY.pos),
    "Eyes continue leading ahead of head during follow",
  );
  assert.ok(spring.headY.pos < -0.05 && spring.headX.pos > 0.05, "Head turns smoothly toward cursor");

  // Attention settles calmly when cursor remains stationary
  for (let i = 0; i < 160; i++) {
    step = stepEyeHeadTrackingSpring(spring, targetUpRight, true, 0.016);
    spring = step.state;
  }
  assert.equal(step.isSettled, true, "Spring settles cleanly at cursor position");
  const settledGeom = computeGazeGeometryFromSpring(spring);
  assert.equal(settledGeom.gazeVertical, "up");
  assert.ok(settledGeom.eyeOffsetY < -3.5 && settledGeom.eyeOffsetY >= -5.8);
  assert.ok(settledGeom.headTranslateY < -3.0 && settledGeom.headRotateDeg > 5.0);
  assert.ok(settledGeom.earsTranslateX < 0, "Ears apply subtle 3D counter-parallax during head turn");

  // Return to neutral: eyes return first, followed by head
  const retreatStep = stepEyeHeadTrackingSpring(spring, { normX: 0, normY: 0 }, false, 0.032);
  assert.ok(
    Math.abs(retreatStep.state.eyeY.pos) < Math.abs(retreatStep.state.headY.pos),
    "On leave, eyes spring toward neutral before head follows",
  );

  // Complete return settles cleanly back at 0
  let back = retreatStep.state;
  let settled = false;
  for (let i = 0; i < 180; i++) {
    const res = stepEyeHeadTrackingSpring(back, { normX: 0, normY: 0 }, false, 0.016);
    back = res.state;
    settled = res.isSettled;
  }
  assert.equal(settled, true);
  assert.ok(Math.abs(back.headY.pos) < 0.01 && Math.abs(back.eyeY.pos) < 0.01);

  const lookUpStrong = computeUpwardLookAdjustment(-0.85);
  assert.equal(lookUpStrong.isLookingUp, true);
  assert.ok(lookUpStrong.eyeOffsetY < -1.5);
  assert.ok(lookUpStrong.headLiftY < 0);
  assert.ok(lookUpStrong.earsLiftY < 0 && lookUpStrong.earsScaleYBoost > 0);
  assert.ok(lookUpStrong.vibrissaLiftDeg > 1);

  const lookCenter = computeUpwardLookAdjustment(0);
  const lookDown = computeUpwardLookAdjustment(0.8);
  assert.equal(lookCenter.isLookingUp, false);
  assert.equal(lookCenter.eyeOffsetY, 0);
  assert.equal(lookDown.isLookingUp, false);
  assert.equal(lookDown.eyeOffsetY, 0);

  const slowSpeed = computePointerSpeedPxPerMs({ x: 10, y: 10, t: 100 }, { x: 18, y: 12, t: 140 });
  const fastSpeed = computePointerSpeedPxPerMs({ x: 10, y: 10, t: 100 }, { x: 65, y: 20, t: 115 });
  assert.ok(slowSpeed < FAST_CURSOR_SPEED_THRESHOLD);
  assert.ok(fastSpeed >= FAST_CURSOR_SPEED_THRESHOLD);

  // Viewport-wide follow vector saturates smoothly between [-1, 1]
  const vLeft = computeViewportFollowVector(-400, 0, 220);
  const vRight = computeViewportFollowVector(400, 120, 220);
  assert.ok(vLeft.normX < -0.9 && vLeft.normX >= -1);
  assert.ok(vRight.normX > 0.9 && vRight.normY > 0.45 && vRight.normY <= 1);
});

test("Emotion priority enforces errors > active processing > completion > feedback > hover > idle", () => {
  const t0 = 1_000_000;
  let state = createInitialEmotionState(t0);
  assert.equal(state.emotion, "neutral");

  // Hover on idle -> welcoming; fast move -> surprised; repeated -> playful; leave -> neutral
  state = reduceEmotionState(state, { type: "HOVER_ENTER" }, t0 + 50);
  assert.equal(state.emotion, "welcoming");
  state = reduceEmotionState(state, { type: "HOVER_FAST_MOVE" }, t0 + 100);
  assert.equal(state.emotion, "surprised");
  state = reduceEmotionState(state, { type: "HOVER_REPEATED" }, t0 + 150);
  assert.equal(state.emotion, "playful");
  state = reduceEmotionState(state, { type: "HOVER_LEAVE" }, t0 + 200);
  assert.equal(state.emotion, "neutral");

  // Typing -> curious -> sent -> attentive -> thinking -> focused
  state = reduceEmotionState(state, { type: "USER_TYPING", text: "Explain middleware" }, t0 + 300);
  assert.equal(state.emotion, "curious");
  state = reduceEmotionState(state, { type: "USER_SENT", text: "Explain middleware" }, t0 + 400);
  assert.equal(state.emotion, "attentive");
  state = reduceEmotionState(state, { type: "GENERATION_PROGRESS", state: "thinking" }, t0 + 500);
  assert.equal(state.emotion, "thinking");
  state = reduceEmotionState(state, { type: "GENERATION_PROGRESS", state: "streaming" }, t0 + 600);
  assert.equal(state.emotion, "focused");

  // Hover & fast move during active processing MUST NOT override focused/thinking
  state = reduceEmotionState(state, { type: "HOVER_ENTER" }, t0 + 650);
  assert.equal(state.emotion, "focused");
  state = reduceEmotionState(state, { type: "HOVER_FAST_MOVE" }, t0 + 700);
  assert.equal(state.emotion, "focused");

  // Long task waiting -> sleepy, then error overrides -> concerned
  state = reduceEmotionState(state, { type: "LONG_RUNNING_TASK" }, t0 + 20_000);
  assert.equal(state.emotion, "sleepy");
  state = reduceEmotionState(state, { type: "GENERATION_ERROR", errorMessage: "Timeout" }, t0 + 20_500);
  assert.equal(state.emotion, "concerned");

  // Hover cannot override critical error either
  state = reduceEmotionState(state, { type: "HOVER_ENTER" }, t0 + 20_600);
  assert.equal(state.emotion, "concerned");

  // Leave hover + wait expiry -> returns cleanly to neutral
  state = reduceEmotionState(state, { type: "HOVER_LEAVE" }, t0 + 20_700);
  state = expireTransientEmotion(state, t0 + 20_700 + DEFAULT_EMOTION_CONFIG.concernedDurationMs);
  assert.equal(state.emotion, "neutral");

  // Sleeping -> USER_RETURNED -> welcoming; USER_LOGGED_IN -> excited (4.2s welcome)
  state = reduceEmotionState(state, { type: "INACTIVITY_TIMEOUT" }, t0 + 100_000);
  assert.equal(state.emotion, "sleeping");
  state = reduceEmotionState(state, { type: "USER_RETURNED" }, t0 + 101_000);
  assert.equal(state.emotion, "welcoming");
  state = reduceEmotionState(state, { type: "USER_LOGGED_IN", userName: "Kushal" }, t0 + 102_000);
  assert.equal(state.emotion, "excited");

  // Consecutive on-click interactions after first-login excited welcome settles cycle playful -> excited -> proud -> surprised
  state = reduceEmotionState(state, { type: "MASCOT_CLICK" }, t0 + 107_000);
  assert.equal(state.emotion, "playful");
  state = reduceEmotionState(state, { type: "MASCOT_CLICK" }, t0 + 107_200);
  assert.equal(state.emotion, "excited");
  state = reduceEmotionState(state, { type: "MASCOT_CLICK" }, t0 + 107_400);
  assert.equal(state.emotion, "proud");
  state = reduceEmotionState(state, { type: "MASCOT_CLICK" }, t0 + 107_600);
  assert.equal(state.emotion, "surprised");
});

test("Document upload, ingestion, copy, feedback, RAG/evaluation, and code review reactions map accurately", () => {
  const t0 = 500_000;
  let state = createInitialEmotionState(t0);

  // Document upload -> curious -> ingestion start -> focused -> progress -> attentive -> succeeded -> excited
  state = reduceEmotionState(state, { type: "DOCUMENT_UPLOADED", filename: "auth.py" }, t0 + 10);
  assert.equal(state.emotion, "curious");
  state = reduceEmotionState(state, { type: "DOCUMENT_INGESTION_START", filename: "auth.py" }, t0 + 20);
  assert.equal(state.emotion, "focused");
  state = reduceEmotionState(state, { type: "DOCUMENT_INGESTION_PROGRESS", filename: "auth.py" }, t0 + 30);
  assert.equal(state.emotion, "attentive");
  state = reduceEmotionState(state, { type: "DOCUMENT_INGESTION_SUCCEEDED", filename: "auth.py" }, t0 + 40);
  assert.equal(state.emotion, "excited");

  // Ingestion failure -> concerned
  state = reduceEmotionState(state, { type: "DOCUMENT_INGESTION_START", filename: "bad.pdf" }, t0 + 5000);
  state = reduceEmotionState(state, { type: "DOCUMENT_INGESTION_FAILED", errorMessage: "Scanned PDF" }, t0 + 5050);
  assert.equal(state.emotion, "concerned");
  state = expireTransientEmotion(state, t0 + 5050 + DEFAULT_EMOTION_CONFIG.concernedDurationMs);

  // Evaluation / RAG / Review lifecycle -> thinking -> proud
  state = reduceEmotionState(state, { type: "EVALUATION_STARTED" }, t0 + 10_000);
  assert.equal(state.emotion, "thinking");
  state = reduceEmotionState(state, { type: "EVALUATION_SUCCEEDED" }, t0 + 10_500);
  assert.equal(state.emotion, "proud");

  // Code review completed -> proud
  state = expireTransientEmotion(state, t0 + 10_500 + DEFAULT_EMOTION_CONFIG.proudDurationMs);
  state = reduceEmotionState(state, { type: "CODE_REVIEW_COMPLETED" }, t0 + 15_000);
  assert.equal(state.emotion, "proud");

  // Copy response & code block -> playful; Like -> excited; Dislike -> disappointed
  state = expireTransientEmotion(state, t0 + 15_000 + DEFAULT_EMOTION_CONFIG.proudDurationMs);
  state = reduceEmotionState(state, { type: "RESPONSE_COPIED" }, t0 + 20_000);
  assert.equal(state.emotion, "playful");
  state = reduceEmotionState(state, { type: "CODE_COPIED" }, t0 + 22_000);
  assert.equal(state.emotion, "playful");
  state = reduceEmotionState(state, { type: "RESPONSE_REGENERATED" }, t0 + 22_500);
  assert.equal(state.emotion, "attentive");
  state = reduceEmotionState(state, { type: "TOOL_EXECUTION_START" }, t0 + 22_700);
  assert.equal(state.emotion, "curious");
  state = reduceEmotionState(state, { type: "TOOL_EXECUTION_START", toolName: "security-audit" }, t0 + 22_800);
  assert.equal(state.emotion, "investigating");
  state = reduceEmotionState(state, { type: "AUDIT_PASSED_CLEAN" }, t0 + 22_850);
  assert.equal(state.emotion, "relieved");
  state = expireTransientEmotion(state, t0 + 22_850 + DEFAULT_EMOTION_CONFIG.proudDurationMs);
  state = reduceEmotionState(state, { type: "TEXT_SELECTED" }, t0 + 26_300);
  assert.equal(state.emotion, "attentive");
  state = expireTransientEmotion(state, t0 + 26_300 + DEFAULT_EMOTION_CONFIG.attentiveBriefMs);
  state = reduceEmotionState(state, { type: "AMBIGUOUS_INPUT" }, t0 + 27_100);
  assert.equal(state.emotion, "dubious");
  state = reduceEmotionState(state, { type: "REPO_CONNECTED", repoName: "owner/repo" }, t0 + 27_200);
  assert.equal(state.emotion, "relieved");
  state = reduceEmotionState(state, { type: "CRITICAL_FINDINGS_DETECTED", count: 2 }, t0 + 27_300);
  assert.equal(state.emotion, "concerned");
  state = expireTransientEmotion(state, t0 + 27_300 + DEFAULT_EMOTION_CONFIG.concernedDurationMs);
  state = reduceEmotionState(state, { type: "FEEDBACK_GIVEN", feedback: "helpful" }, t0 + 31_000);
  assert.equal(state.emotion, "excited");
  state = reduceEmotionState(state, { type: "FEEDBACK_GIVEN", feedback: "unhelpful" }, t0 + 34_500);
  assert.equal(state.emotion, "disappointed");

  // Pre-sleep drowsy -> sleeping transition
  state = expireTransientEmotion(state, t0 + 38_000);
  state = reduceEmotionState(state, { type: "PRE_SLEEP_DROWSY" }, t0 + 39_000);
  assert.equal(state.emotion, "sleepy");
  state = reduceEmotionState(state, { type: "INACTIVITY_TIMEOUT" }, t0 + 43_000);
  assert.equal(state.emotion, "sleeping");

  // New conversation opened -> welcoming
  state = reduceEmotionState(state, { type: "NEW_CONVERSATION_OPENED" }, t0 + 32_000);
  assert.equal(state.emotion, "welcoming");
});

test("Semantic mood classification distinguishes genuine sadness from technical debugging", () => {
  assert.equal(
    classifyConversationalEmotion("Why is my FastAPI endpoint returning a 500 error?", "user"),
    "curious",
  );
  assert.equal(
    classifyConversationalEmotion("Inspect security vulnerabilities in my repository", "user"),
    "investigating",
  );
  assert.equal(
    classifyConversationalEmotion("All checks passed and no vulnerabilities detected.", "assistant"),
    "relieved",
  );
  assert.notEqual(
    classifyConversationalEmotion("I found a bug in auth.py that breaks login.", "user"),
    "sad",
  );
  assert.equal(
    classifyConversationalEmotion("I'm feeling really overwhelmed and exhausted today", "user"),
    "sad",
  );

  const state = reduceEmotionState(
    createInitialEmotionState(1000),
    { type: "USER_TYPING", text: "I'm so sad and discouraged right now" },
    1100,
  );
  assert.equal(state.emotion, "sad");

  assert.equal(
    isComplexTaskCompletion(
      {
        id: "m-job",
        conversation_id: "c1",
        role: "assistant",
        content: "Inspection summary",
        status: "sent",
        created_at: new Date().toISOString(),
        inspectionJob: {
          id: "job-1",
          conversation_id: "c1",
          repository: "owner/repo",
          branch: "main",
          status: "COMPLETED",
          discovered_count: 10,
          selected_count: 5,
          retrieved_count: 5,
          analyzed_count: 5,
          stages: {},
          sections: [],
        },
      },
      "chat",
    ),
    true,
  );
});

test("Store timers handle Like, Dislike, long-task sleepy wait, expiry, and cleanup", async () => {
  const store = createEmotionStore({
    excitedDurationMs: 35,
    disappointedDurationMs: 35,
    longRunningTaskMs: 30,
    inactivitySleepMs: 70,
  });

  const seen = [];
  const unsubscribe = store.subscribe(() => {
    seen.push(store.getState().emotion);
  });

  store.dispatch({ type: "GENERATION_START", generationType: "chat" });
  assert.equal(store.getState().emotion, "thinking");
  await new Promise((r) => setTimeout(r, 45));
  assert.equal(store.getState().emotion, "sleepy");

  store.dispatch({ type: "GENERATION_CANCELLED" });
  store.dispatch({ type: "FEEDBACK_GIVEN", feedback: "helpful" });
  assert.equal(store.getState().emotion, "excited");

  await new Promise((r) => setTimeout(r, 50));
  assert.equal(store.getState().emotion, "neutral");

  store.dispatch({ type: "FEEDBACK_GIVEN", feedback: "unhelpful" });
  assert.equal(store.getState().emotion, "disappointed");

  await new Promise((r) => setTimeout(r, 95));
  assert.equal(store.getState().emotion, "sleeping");

  // Verify drowsy transition fires cleanly prior to sleeping when drowsyDurationMs is configured
  const drowsyStore = createEmotionStore({
    drowsyDurationMs: 120,
    inactivitySleepMs: 280,
  });
  drowsyStore.dispatch({ type: "USER_INTERACTION" });
  await new Promise((r) => setTimeout(r, 210));
  assert.equal(drowsyStore.getState().emotion, "sleepy");
  await new Promise((r) => setTimeout(r, 130));
  assert.equal(drowsyStore.getState().emotion, "sleeping");
  drowsyStore.destroy();

  unsubscribe();
  store.destroy();
  assert.ok(seen.includes("sleepy") && seen.includes("excited") && seen.includes("sleeping"));
});

test("Animation controller runs emotion-specific blinking, double blink, reduced-motion, and clean teardown", async () => {
  assert.equal(getBlinkProfileForEmotion("sleeping").enabled, false);
  assert.equal(getBlinkProfileForEmotion("thinking").enabled, true);
  assert.ok(getEyeSaccadeCandidates("thinking").length > 1);

  const updates = [];
  const controller = createMascotAnimationController((snap) => updates.push(snap), {
    initialEmotion: "neutral",
    reducedMotion: false,
    random: () => 0.05,
  });

  controller.triggerBlinkNow();
  assert.equal(controller.getSnapshot().isBlinking, true);
  await new Promise((r) => setTimeout(r, 150));
  assert.equal(controller.getSnapshot().isBlinking, false);
  controller.destroy();

  const rmController = createMascotAnimationController(() => {}, {
    initialEmotion: "neutral",
    reducedMotion: true,
  });
  rmController.triggerBlinkNow();
  assert.equal(rmController.getSnapshot().isBlinking, false);
  rmController.destroy();
});

test("Chat workspace, toolbar, and App.tsx wire all lifecycle events to sharedNexarionEmotionStore", () => {
  const ws = fs.readFileSync(path.join(__dirname, "../chat/AIConversationWorkspace.tsx"), "utf-8");
  const md = fs.readFileSync(path.join(__dirname, "../chat/MarkdownContent.tsx"), "utf-8");
  const sel = fs.readFileSync(path.join(__dirname, "../chat/AskNexarionSelectionHandler.tsx"), "utf-8");
  const toolbar = fs.readFileSync(path.join(__dirname, "../chat/MessageActionToolbar.tsx"), "utf-8");
  const app = fs.readFileSync(path.join(__dirname, "../../App.tsx"), "utf-8");
  const status = fs.readFileSync(path.join(__dirname, "../chat/AdaptiveStatusIndicator.tsx"), "utf-8");

  assert.ok(ws.includes('type: "USER_TYPING"'));
  assert.ok(ws.includes('type: "USER_SENT"'));
  assert.ok(ws.includes('type: "RESPONSE_REGENERATED"'));
  assert.ok(ws.includes('type: "TOOL_EXECUTION_START"'));
  assert.ok(ws.includes('type: "REPO_CONNECTED"'));
  assert.ok(ws.includes('type: "RETRY_SUCCEEDED"'));
  assert.ok(ws.includes('type: "AMBIGUOUS_INPUT"'));
  assert.ok(ws.includes("nexarion:scroll-glance"));
  assert.ok(!ws.includes('data-testid="mascot-emotion-showcase"'));
  assert.ok(!ws.includes('data-testid="mascot-emotion-pill"'));
  assert.ok(sel.includes('type: "TEXT_SELECTED"'));
  assert.ok(ws.includes('type: "NEW_CONVERSATION_OPENED"'));
  assert.ok(ws.includes('type: "DOCUMENT_UPLOADED"'));
  assert.ok(ws.includes('type: "DOCUMENT_INGESTION_START"'));
  assert.ok(ws.includes('type: "DOCUMENT_INGESTION_SUCCEEDED"'));
  assert.ok(ws.includes('type: "DOCUMENT_INGESTION_FAILED"'));
  assert.ok(ws.includes('type: "RESPONSE_COPIED"'));
  assert.ok(md.includes('type: "CODE_COPIED"'));
  assert.ok(ws.includes('type: "FEEDBACK_GIVEN"'));
  assert.ok(toolbar.includes("onCopy"));
  assert.ok(app.includes('type: "EVALUATION_STARTED"'));
  assert.ok(app.includes('type: "EVALUATION_SUCCEEDED"'));
  assert.ok(app.includes('type: "CODE_REVIEW_COMPLETED"'));
  assert.ok(app.includes('type: "AUDIT_PASSED_CLEAN"'));
  assert.ok(app.includes('type: "CRITICAL_FINDINGS_DETECTED"'));
  assert.ok(app.includes('type: "USER_LOGGED_IN"'));
  assert.ok(ws.includes('data-testid="first-login-welcome-heading"'));
  assert.ok(status.includes("<NexarionMascot"));
});
