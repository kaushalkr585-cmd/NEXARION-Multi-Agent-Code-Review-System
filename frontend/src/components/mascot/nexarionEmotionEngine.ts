import type { GenerationState, GenerationType, Message } from "../../types";

export type MascotEmotion =
  | "neutral"
  | "happy"
  | "excited"
  | "curious"
  | "attentive"
  | "thinking"
  | "focused"
  | "investigating"
  | "relieved"
  | "dubious"
  | "surprised"
  | "sleepy"
  | "sleeping"
  | "unsatisfied"
  | "disappointed"
  | "concerned"
  | "playful"
  | "proud"
  | "welcoming"
  | "exploring"
  | "determined"
  | "inspired"
  | "grateful"
  | "bashful"
  | "amused"
  | "winking"
  | "sad";

export const ALL_MASCOT_EMOTIONS: readonly MascotEmotion[] = [
  "neutral",
  "welcoming",
  "curious",
  "attentive",
  "thinking",
  "focused",
  "investigating",
  "happy",
  "excited",
  "proud",
  "relieved",
  "playful",
  "surprised",
  "dubious",
  "concerned",
  "unsatisfied",
  "disappointed",
  "sad",
  "sleepy",
  "sleeping",
  "exploring",
  "determined",
  "inspired",
  "grateful",
  "bashful",
  "amused",
  "winking",
] as const;

export const MASCOT_EMOTION_LABELS: Record<MascotEmotion, string> = {
  neutral: "Neutral",
  welcoming: "Welcoming",
  curious: "Curious",
  attentive: "Attentive",
  thinking: "Thinking",
  focused: "Focused",
  investigating: "Investigating",
  happy: "Happy",
  excited: "Excited",
  proud: "Proud",
  relieved: "Relieved",
  playful: "Playful",
  surprised: "Surprised",
  dubious: "Dubious",
  concerned: "Concerned",
  unsatisfied: "Unsatisfied",
  disappointed: "Disappointed",
  sad: "Sad",
  sleepy: "Sleepy",
  sleeping: "Sleeping",
  exploring: "Exploring",
  determined: "Determined",
  inspired: "Inspired",
  grateful: "Grateful",
  bashful: "Bashful",
  amused: "Amused",
  winking: "Winking",
};

export type MascotEvent =
  | { type: "USER_INTERACTION" }
  | { type: "USER_RETURNED" }
  | { type: "USER_LOGGED_IN"; userName?: string }
  | { type: "NEW_CONVERSATION_OPENED" }
  | { type: "USER_TYPING"; text: string }
  | { type: "USER_STOPPED_TYPING" }
  | { type: "USER_SENT"; text: string }
  | { type: "GENERATION_START"; generationType?: GenerationType }
  | { type: "GENERATION_PROGRESS"; state: GenerationState; activity?: "exploring" | "determined" | "investigating" }
  | { type: "GENERATION_COMPLETED"; message?: Message | null; generationType?: GenerationType; prompt?: string }
  | { type: "GENERATION_ERROR"; errorMessage?: string }
  | { type: "GENERATION_CANCELLED" }
  | { type: "LONG_RUNNING_TASK" }
  | { type: "FEEDBACK_GIVEN"; feedback: "helpful" | "unhelpful" | null }
  | { type: "RESPONSE_COPIED" }
  | { type: "CODE_COPIED" }
  | { type: "RESPONSE_REGENERATED" }
  | { type: "TOOL_EXECUTION_START"; toolName?: string }
  | { type: "CRITICAL_FINDINGS_DETECTED"; count?: number }
  | { type: "AUDIT_PASSED_CLEAN" }
  | { type: "RETRY_SUCCEEDED" }
  | { type: "AMBIGUOUS_INPUT" }
  | { type: "TEXT_SELECTED" }
  | { type: "REPO_CONNECTED"; repoName?: string }
  | { type: "DOCUMENT_UPLOADED"; filename?: string }
  | { type: "DOCUMENT_INGESTION_START"; filename?: string }
  | { type: "DOCUMENT_INGESTION_PROGRESS"; filename?: string }
  | { type: "DOCUMENT_INGESTION_SUCCEEDED"; filename?: string }
  | { type: "DOCUMENT_INGESTION_FAILED"; errorMessage?: string }
  | { type: "EVALUATION_STARTED" }
  | { type: "EVALUATION_SUCCEEDED" }
  | { type: "EVALUATION_FAILED" }
  | { type: "CODE_REVIEW_COMPLETED" }
  | { type: "HOVER_ENTER" }
  | { type: "HOVER_FAST_MOVE" }
  | { type: "HOVER_REPEATED" }
  | { type: "HOVER_LEAVE" }
  | { type: "MASCOT_TAP" }
  | { type: "MASCOT_CLICK" }
  | { type: "CONVERSATION_CHANGED"; hasActiveConversation: boolean; latestMessage?: Message | null }
  | { type: "PRE_SLEEP_DROWSY" }
  | { type: "INACTIVITY_TIMEOUT" };

export type PriorityTier =
  | "critical_error"
  | "active_processing"
  | "task_completion"
  | "user_feedback"
  | "hover_reaction"
  | "idle";

export interface EmotionEngineState {
  emotion: MascotEmotion;
  baseEmotion: MascotEmotion;
  transientEmotion: MascotEmotion | null;
  transientTier: PriorityTier | null;
  transientExpiresAt: number | null;
  hoverEmotion: MascotEmotion | null;
  hoverExpiresAt: number | null;
  isHovered: boolean;
  isGenerating: boolean;
  isIngesting: boolean;
  isEvaluating: boolean;
  isTyping: boolean;
  isLongWaiting: boolean;
  isDrowsy: boolean;
  isSleeping: boolean;
  activeProcessingEmotion: MascotEmotion;
  clickCycleCount: number;
  generationStartedAt: number | null;
  lastInteractionAt: number;
}

export interface EmotionPriorityConfig {
  happyDurationMs: number;
  excitedDurationMs: number;
  proudDurationMs: number;
  disappointedDurationMs: number;
  concernedDurationMs: number;
  unsatisfiedDurationMs: number;
  sadDurationMs: number;
  curiousDurationMs: number;
  playfulDurationMs: number;
  surprisedDurationMs: number;
  welcomingDurationMs: number;
  attentiveBriefMs: number;
  longRunningTaskMs: number;
  drowsyDurationMs: number;
  inactivitySleepMs: number;
}

export const DEFAULT_EMOTION_CONFIG: EmotionPriorityConfig = {
  happyDurationMs: 2800,
  excitedDurationMs: 3200,
  proudDurationMs: 3400,
  disappointedDurationMs: 3200,
  concernedDurationMs: 3400,
  unsatisfiedDurationMs: 3000,
  sadDurationMs: 3600,
  curiousDurationMs: 2200,
  playfulDurationMs: 1800,
  surprisedDurationMs: 950,
  welcomingDurationMs: 2000,
  attentiveBriefMs: 700,
  longRunningTaskMs: 18_000,
  drowsyDurationMs: 3500,
  inactivitySleepMs: 20_000,
};

// Priority tiers per Section 4:
// 1. Critical errors -> 2. Active processing -> 3. Task completion/failure -> 4. User feedback -> 5. Hover -> 6. Idle
const TIER_RANK: Record<PriorityTier, number> = {
  critical_error: 600,
  active_processing: 500,
  task_completion: 400,
  user_feedback: 300,
  hover_reaction: 200,
  idle: 100,
};

const EMOTION_TIER_DEFAULT: Record<MascotEmotion, PriorityTier> = {
  exploring: "active_processing",
  determined: "active_processing",
  inspired: "task_completion",
  grateful: "task_completion",
  bashful: "user_feedback",
  amused: "user_feedback",
  winking: "user_feedback",
  concerned: "critical_error",
  disappointed: "critical_error",
  thinking: "active_processing",
  focused: "active_processing",
  attentive: "active_processing",
  investigating: "active_processing",
  sleepy: "active_processing",
  proud: "task_completion",
  relieved: "task_completion",
  excited: "task_completion",
  happy: "task_completion",
  unsatisfied: "user_feedback",
  playful: "user_feedback",
  dubious: "user_feedback",
  welcoming: "hover_reaction",
  surprised: "hover_reaction",
  curious: "idle",
  sad: "idle",
  sleeping: "idle",
  neutral: "idle",
};

// Technical/debugging phrases that look negative in isolation but represent coding tasks, not sadness
const TECHNICAL_DEBUG_CONTEXT_RE =
  /\b(bug|error|exception|traceback|stack\s*trace|status\s*500|http\s*5\d\d|test\s*fail|build\s*fail|lint|syntax|refactor|docker|api|endpoint|pull\s*request|diff|repository|repo|commit|sql|query|typescript|python|react|fastapi|function|class)\b/i;

const GENUINE_SADNESS_RE =
  /\b(?:i(?:'m| am)\s+(?:(?:feeling\s+)?(?:so|really|very|pretty|quite)\s+)?(?:sad|upset|heartbroken|depressed|miserable|exhausted|overwhelmed|stressed|discouraged|down)|feeling\s+(?:(?:so|really|very|pretty|quite)\s+)?(?:down|hopeless|discouraged|sad|overwhelmed|exhausted)|nothing\s+works\s+and\s+i(?:'m| am)\s+tired|so\s+disappointed\s+in\s+myself|rough\s+day|bad\s+day)\b/i;

const EXCITEMENT_RE =
  /\b(awesome|amazing|brilliant|incredible|woohoo|yay|finally\s+worked|deployed|shipped|nailed\s+it|love\s+this|10\/10|!{2,})\b/i;

const POSITIVE_TONE_RE =
  /\b(thanks|thank\s+you|great\s+job|nice\s+work|helpful|perfect|looks\s+good|appreciate|cheers|cool|awesome)\b/i;

// Only match direct reactions, so code, quoted feedback and long prompts don't set the tone.
const THANKS_RE = /^(?:(?:oh|ok|okay|wow|great|nice)[,!\s]+)?(?:thanks(?:\s+a\s+lot)?|thank\s+(?:you|u)|thx|tysm|dhanyavaad|shukriya)\b/i;
const PRAISE_RE = /^(?:nexarion[,!\s]+)?(?:you(?:'re|’re|\s+are)\s+(?:the\s+best|amazing|awesome|brilliant)|great\s+job|well\s+done|i\s+love\s+you|you\s+rock)\b/i;
const LAUGH_RE = /^(?:ha(?:ha)+|lol|lmao|that['’]s hilarious|that was funny)\b|^(?:😂|🤣)/i;
const CREATE_RE = /\b(?:brainstorm|ideas?\s+for|suggest\s+(?:some\s+)?ideas|design\s+(?:a|an|my)|get\s+creative|inspire\s+me)\b/i;
const EXPLORE_RE = /\b(?:explore|browse|overview|tour|walk me through)\b/i;
const REPAIR_RE = /^(?:please\s+)?(?:fix|debug|troubleshoot|retry|try again|help me fix)\b/i;

const CURIOUS_TONE_RE =
  /(?:\?$|^(?:how|why|what|when|where|which|who|could|would|can|should|explain|tell\s+me|what\s+if|curious)\b)/i;

const INVESTIGATION_TONE_RE =
  /\b(vulnerabilit(?:y|ies)|security\s*(?:audit|flaw|scan|check|bug)|inspect\s+(?:my\s+)?(?:repo|repository|code|diff|pr)|audit\s+(?:my\s+)?(?:repo|repository|code)|find\s+bugs|debug\s+this|trace\s+the\s+bug)\b/i;

const CLEAN_PASS_RE =
  /\b(no\s+(?:critical|security)?\s*issues?\s+found|0\s+findings|all\s+checks?\s+pass(?:ed)?|looks\s+clean|no\s+vulnerabilities\s+detected)\b/i;

/**
 * Lightweight context-aware conversational classifier for emotional tone.
 * Keeps technical debugging queries ("500 error", "bug") out of Sad.
 */
export function classifyConversationalEmotion(
  text: string,
  role: "user" | "assistant" = "user",
): MascotEmotion | null {
  const trimmed = (text || "").trim();
  if (!trimmed) return null;

  const hasTechnicalContext = TECHNICAL_DEBUG_CONTEXT_RE.test(trimmed);

  if (role === "user") {
    if (GENUINE_SADNESS_RE.test(trimmed)) return "sad";
    if (INVESTIGATION_TONE_RE.test(trimmed)) return "investigating";
    if (REPAIR_RE.test(trimmed)) return "determined";
    if (EXPLORE_RE.test(trimmed) && /\b(?:repo|repository|project|codebase|github)\b/i.test(trimmed)) return "exploring";
    if (CREATE_RE.test(trimmed)) return "inspired";
    if (trimmed.length <= 100 && !trimmed.includes("\n") && !hasTechnicalContext) {
      if (THANKS_RE.test(trimmed)) return "grateful";
      if (PRAISE_RE.test(trimmed)) return "bashful";
      if (LAUGH_RE.test(trimmed)) return "amused";
    }
    if (EXCITEMENT_RE.test(trimmed)) return "excited";
    if (POSITIVE_TONE_RE.test(trimmed)) return "happy";
    if (CURIOUS_TONE_RE.test(trimmed) || (hasTechnicalContext && trimmed.includes("?"))) {
      return "curious";
    }
    return null;
  }

  if (CLEAN_PASS_RE.test(trimmed)) {
    return "relieved";
  }
  if (EXCITEMENT_RE.test(trimmed) && !hasTechnicalContext) {
    return "happy";
  }
  return null;
}

export function isComplexTaskCompletion(
  message?: Message | null,
  generationType?: GenerationType,
): boolean {
  if (generationType === "review" || generationType === "diff") return true;
  if (!message) return false;
  if (message.inspectionJob && message.inspectionJob.status === "COMPLETED") return true;
  const content = message.content || "";
  const codeBlockCount = (content.match(/```/g) || []).length / 2;
  const headingCount = (content.match(/^#{1,3}\s+/gm) || []).length;
  return content.length >= 1400 || codeBlockCount >= 2 || headingCount >= 3;
}

export function createInitialEmotionState(now: number = Date.now()): EmotionEngineState {
  return {
    emotion: "neutral",
    baseEmotion: "neutral",
    transientEmotion: null,
    transientTier: null,
    transientExpiresAt: null,
    hoverEmotion: null,
    hoverExpiresAt: null,
    isHovered: false,
    isGenerating: false,
    isIngesting: false,
    isEvaluating: false,
    isTyping: false,
    isLongWaiting: false,
    isDrowsy: false,
    isSleeping: false,
    activeProcessingEmotion: "thinking",
    clickCycleCount: 0,
    generationStartedAt: null,
    lastInteractionAt: now,
  };
}

function isActiveProcessing(state: EmotionEngineState): boolean {
  return state.isGenerating || state.isIngesting || state.isEvaluating;
}

function resolveDisplayedEmotion(state: EmotionEngineState, now: number): MascotEmotion {
  const activeTransient =
    state.transientEmotion &&
    (state.transientExpiresAt === null || state.transientExpiresAt > now)
      ? state.transientEmotion
      : null;
  const transientTier = activeTransient
    ? state.transientTier ?? EMOTION_TIER_DEFAULT[activeTransient]
    : null;

  const activeHover =
    state.hoverEmotion &&
    (state.hoverExpiresAt === null || state.hoverExpiresAt > now)
      ? state.hoverEmotion
      : null;

  // 1. Critical errors outrank active processing and everything else
  if (activeTransient && transientTier === "critical_error") {
    return activeTransient;
  }

  // 2. Active processing / thinking / focused / attentive / long-task sleepy
  if (isActiveProcessing(state)) {
    if (state.isLongWaiting && !["investigating", "exploring", "determined"].includes(state.activeProcessingEmotion)) return "sleepy";
    return state.activeProcessingEmotion || "thinking";
  }

  // 3. Task completion & 4. User feedback
  if (
    activeTransient &&
    transientTier &&
    TIER_RANK[transientTier] >= TIER_RANK.user_feedback
  ) {
    return activeTransient;
  }

  // 5. Hover reactions (never override errors, active processing, completion, or feedback)
  if (activeHover) {
    return activeHover;
  }
  if (state.isHovered && !state.isTyping && state.baseEmotion === "neutral") {
    return "welcoming";
  }

  // 6. Idle / Typing / Conversational mood / Sleeping (still honor any active transient reaction)
  if (state.isTyping) return state.baseEmotion;

  if (activeTransient) {
    return activeTransient;
  }

  if (state.isSleeping) {
    return "sleeping";
  }

  if (state.isDrowsy) {
    return "sleepy";
  }

  return state.baseEmotion;
}

export function expireTransientEmotion(
  state: EmotionEngineState,
  now: number = Date.now(),
): EmotionEngineState {
  const transientExpired =
    Boolean(state.transientEmotion) &&
    state.transientExpiresAt !== null &&
    state.transientExpiresAt <= now;
  const hoverExpired =
    Boolean(state.hoverEmotion) &&
    state.hoverExpiresAt !== null &&
    state.hoverExpiresAt <= now;

  if (!transientExpired && !hoverExpired) {
    return state;
  }

  const next: EmotionEngineState = {
    ...state,
    transientEmotion: transientExpired ? null : state.transientEmotion,
    transientTier: transientExpired ? null : state.transientTier,
    transientExpiresAt: transientExpired ? null : state.transientExpiresAt,
    hoverEmotion: hoverExpired ? null : state.hoverEmotion,
    hoverExpiresAt: hoverExpired ? null : state.hoverExpiresAt,
  };
  return {
    ...next,
    emotion: resolveDisplayedEmotion(next, now),
  };
}

function setTransient(
  state: EmotionEngineState,
  emotion: MascotEmotion,
  tier: PriorityTier,
  durationMs: number,
  now: number,
): EmotionEngineState {
  const currentActive =
    state.transientEmotion &&
    (state.transientExpiresAt === null || state.transientExpiresAt > now)
      ? state.transientEmotion
      : null;
  const currentTier = currentActive
    ? state.transientTier ?? EMOTION_TIER_DEFAULT[currentActive]
    : null;

  if (currentTier && TIER_RANK[currentTier] > TIER_RANK[tier]) {
    return state;
  }

  const next: EmotionEngineState = {
    ...state,
    isDrowsy: false,
    isSleeping: false,
    transientEmotion: emotion,
    transientTier: tier,
    transientExpiresAt: now + durationMs,
  };
  return { ...next, emotion: resolveDisplayedEmotion(next, now) };
}

export function reduceEmotionState(
  prev: EmotionEngineState,
  event: MascotEvent,
  now: number = Date.now(),
  config: EmotionPriorityConfig = DEFAULT_EMOTION_CONFIG,
): EmotionEngineState {
  const state = expireTransientEmotion(prev, now);

  switch (event.type) {
    case "USER_INTERACTION": {
      const wasSleeping = state.isSleeping;
      const wasDrowsy = state.isDrowsy;
      if (!wasSleeping && !wasDrowsy && !state.isLongWaiting) {
        return { ...state, lastInteractionAt: now };
      }
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: false,
        lastInteractionAt: now,
        ...(wasSleeping
          ? {
              transientEmotion: "welcoming" as MascotEmotion,
              transientTier: "hover_reaction" as PriorityTier,
              transientExpiresAt: now + config.welcomingDurationMs,
            }
          : {}),
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "USER_RETURNED": {
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: false,
        lastInteractionAt: now,
        transientEmotion: isActiveProcessing(state) ? state.transientEmotion : "welcoming",
        transientTier: isActiveProcessing(state) ? state.transientTier : "user_feedback",
        transientExpiresAt: isActiveProcessing(state)
          ? state.transientExpiresAt
          : now + config.welcomingDurationMs,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "USER_LOGGED_IN": {
      const baseNext: EmotionEngineState = {
        ...createInitialEmotionState(now),
        isHovered: state.isHovered,
      };
      return setTransient(
        baseNext,
        "excited",
        "task_completion",
        Math.max(config.excitedDurationMs, 4200),
        now,
      );
    }

    case "NEW_CONVERSATION_OPENED": {
      const next: EmotionEngineState = {
        ...createInitialEmotionState(now),
        isHovered: state.isHovered,
        transientEmotion: "welcoming",
        transientTier: "task_completion",
        transientExpiresAt: now + config.welcomingDurationMs,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "USER_TYPING": {
      const hasText = event.text.trim().length > 0;
      const conversationalMood = hasText
        ? classifyConversationalEmotion(event.text, "user")
        : null;
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: false,
        isTyping: hasText,
        lastInteractionAt: now,
        baseEmotion: isActiveProcessing(state)
          ? state.baseEmotion
          : hasText
          ? conversationalMood ?? "curious"
          : "neutral",
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "USER_STOPPED_TYPING": {
      const next: EmotionEngineState = {
        ...state,
        isTyping: false,
        baseEmotion: "neutral",
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "USER_SENT": {
      const conversationalMood = classifyConversationalEmotion(event.text, "user");
      const nextProc = conversationalMood === "investigating" || conversationalMood === "exploring" ||
        conversationalMood === "determined" ? conversationalMood : "attentive";
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: false,
        isTyping: false,
        isGenerating: true,
        isLongWaiting: false,
        generationStartedAt: now,
        lastInteractionAt: now,
        activeProcessingEmotion: nextProc,
        baseEmotion: "neutral",
        transientEmotion: conversationalMood === "sad" ? "sad" : null,
        transientTier: conversationalMood === "sad" ? "idle" : null,
        transientExpiresAt:
          conversationalMood === "sad" ? now + config.sadDurationMs : null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "GENERATION_START":
    case "RESPONSE_REGENERATED": {
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: false,
        isTyping: false,
        isGenerating: true,
        isLongWaiting: false,
        generationStartedAt: state.generationStartedAt ?? now,
        lastInteractionAt: now,
        activeProcessingEmotion:
          event.type === "RESPONSE_REGENERATED" ? "attentive" : "thinking",
        baseEmotion: "neutral",
        transientEmotion: null,
        transientTier: null,
        transientExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "TOOL_EXECUTION_START": {
      const isSecurityOrAudit =
        typeof event.toolName === "string" &&
        /\b(security|diff|audit|inspect|scan)\b/i.test(event.toolName);
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: false,
        isGenerating: true,
        generationStartedAt: state.generationStartedAt ?? now,
        lastInteractionAt: now,
        activeProcessingEmotion: isSecurityOrAudit ? "investigating" : "curious",
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "TEXT_SELECTED": {
      if (isActiveProcessing(state) || state.isSleeping) {
        return { ...state, lastInteractionAt: now };
      }
      return setTransient(
        { ...state, lastInteractionAt: now },
        "attentive",
        "hover_reaction",
        config.attentiveBriefMs,
        now,
      );
    }

    case "REPO_CONNECTED": {
      if (isActiveProcessing(state)) return { ...state, lastInteractionAt: now };
      return setTransient(
        { ...state, lastInteractionAt: now },
        "relieved",
        "task_completion",
        config.happyDurationMs,
        now,
      );
    }

    case "AUDIT_PASSED_CLEAN":
    case "RETRY_SUCCEEDED": {
      const nextBase: EmotionEngineState = {
        ...state,
        isGenerating: false,
        isIngesting: false,
        isEvaluating: false,
        isLongWaiting: false,
        generationStartedAt: null,
        lastInteractionAt: now,
      };
      return setTransient(nextBase, "relieved", "task_completion", config.proudDurationMs, now);
    }

    case "AMBIGUOUS_INPUT": {
      if (isActiveProcessing(state)) return { ...state, lastInteractionAt: now };
      return setTransient(
        { ...state, lastInteractionAt: now },
        "dubious",
        "user_feedback",
        config.curiousDurationMs,
        now,
      );
    }

    case "GENERATION_PROGRESS": {
      if (event.state === "error") {
        const next: EmotionEngineState = {
          ...state,
          isGenerating: false,
          isLongWaiting: false,
          generationStartedAt: null,
          baseEmotion: "neutral",
          transientEmotion: "concerned",
          transientTier: "critical_error",
          transientExpiresAt: now + config.concernedDurationMs,
        };
        return { ...next, emotion: resolveDisplayedEmotion(next, now) };
      }
      if (event.state === "cancelled") {
        const next: EmotionEngineState = {
          ...state,
          isGenerating: false,
          isLongWaiting: false,
          generationStartedAt: null,
          baseEmotion: "neutral",
        };
        return { ...next, emotion: resolveDisplayedEmotion(next, now) };
      }
      const nextProcEmotion: MascotEmotion =
        event.activity ?? (event.state === "streaming" || event.state === "finalizing"
          ? "focused"
          : state.isGenerating && ["investigating", "exploring", "determined"].includes(state.activeProcessingEmotion)
          ? state.activeProcessingEmotion
          : "thinking");
      const activeProgress =
        event.state === "submitting" ||
        event.state === "connecting" ||
        event.state === "thinking" ||
        event.state === "reviewing" ||
        event.state === "streaming" ||
        event.state === "finalizing";
      if (!activeProgress) return state;

      // Avoid churn if already in same processing emotion
      if (
        state.isGenerating &&
        !state.isSleeping &&
        state.activeProcessingEmotion === nextProcEmotion
      ) {
        return state;
      }

      const next: EmotionEngineState = {
        ...state,
        isSleeping: false,
        isGenerating: true,
        generationStartedAt: state.generationStartedAt ?? now,
        activeProcessingEmotion: nextProcEmotion,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "LONG_RUNNING_TASK": {
      if (!isActiveProcessing(state)) return state;
      const next: EmotionEngineState = {
        ...state,
        isLongWaiting: true,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "GENERATION_COMPLETED": {
      const baseReset: EmotionEngineState = {
        ...state,
        isGenerating: false,
        isLongWaiting: false,
        generationStartedAt: null,
        isSleeping: false,
        lastInteractionAt: now,
        baseEmotion: "neutral",
      };
      const isReviewOrInspection =
        event.generationType === "review" ||
        event.generationType === "diff" ||
        Boolean(event.message?.inspectionJob?.status === "COMPLETED");
      const complex = isComplexTaskCompletion(event.message, event.generationType);
      const assistantMood = event.message?.content
        ? classifyConversationalEmotion(event.message.content, "assistant")
        : null;
      const userMood = classifyConversationalEmotion(event.prompt ?? "");
      const reaction: MascotEmotion = event.message?.repoCandidates?.length
        ? "curious"
        : isReviewOrInspection
        ? assistantMood === "relieved"
          ? "relieved"
          : "proud"
        : userMood === "grateful" || userMood === "amused" || userMood === "bashful" || userMood === "inspired"
        ? userMood
        : userMood === "exploring" && event.message?.repoMeta
        ? "inspired"
        : complex
        ? "excited"
        : assistantMood === "relieved"
        ? "relieved"
        : "happy";
      const duration =
        reaction === "proud"
          ? config.proudDurationMs
          : reaction === "excited"
          ? config.excitedDurationMs
          : config.happyDurationMs;
      return setTransient(baseReset, reaction, "task_completion", duration, now);
    }

    case "GENERATION_ERROR": {
      const baseReset: EmotionEngineState = {
        ...state,
        isGenerating: false,
        isEvaluating: false,
        isLongWaiting: false,
        generationStartedAt: null,
        isTyping: false,
        isSleeping: false,
        lastInteractionAt: now,
        baseEmotion: "neutral",
      };
      return setTransient(
        baseReset,
        "concerned",
        "critical_error",
        config.concernedDurationMs,
        now,
      );
    }

    case "GENERATION_CANCELLED": {
      const next: EmotionEngineState = {
        ...state,
        isGenerating: false,
        isLongWaiting: false,
        generationStartedAt: null,
        baseEmotion: "neutral",
        transientEmotion: null,
        transientTier: null,
        transientExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "FEEDBACK_GIVEN": {
      // User feedback must never override critical errors or disrupt active generation
      if (isActiveProcessing(state)) {
        return { ...state, lastInteractionAt: now };
      }
      if (event.feedback === "helpful") {
        return setTransient(
          { ...state, lastInteractionAt: now },
          "excited",
          "user_feedback",
          config.excitedDurationMs,
          now,
        );
      }
      if (event.feedback === "unhelpful") {
        return setTransient(
          { ...state, lastInteractionAt: now },
          "disappointed",
          "user_feedback",
          config.disappointedDurationMs,
          now,
        );
      }
      const next: EmotionEngineState = {
        ...state,
        lastInteractionAt: now,
        transientEmotion: null,
        transientTier: null,
        transientExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "RESPONSE_COPIED":
    case "CODE_COPIED": {
      if (isActiveProcessing(state)) return { ...state, lastInteractionAt: now };
      return setTransient(
        { ...state, lastInteractionAt: now },
        "playful",
        "user_feedback",
        config.playfulDurationMs,
        now,
      );
    }

    case "CRITICAL_FINDINGS_DETECTED": {
      const nextBase: EmotionEngineState = {
        ...state,
        isGenerating: false,
        isIngesting: false,
        isEvaluating: false,
        isLongWaiting: false,
        generationStartedAt: null,
        lastInteractionAt: now,
      };
      return setTransient(nextBase, "concerned", "critical_error", config.concernedDurationMs, now);
    }

    case "DOCUMENT_UPLOADED": {
      return setTransient(
        { ...state, lastInteractionAt: now },
        "curious",
        "user_feedback",
        config.curiousDurationMs,
        now,
      );
    }

    case "DOCUMENT_INGESTION_START": {
      const next: EmotionEngineState = {
        ...state,
        isSleeping: false,
        isIngesting: true,
        isLongWaiting: false,
        generationStartedAt: state.generationStartedAt ?? now,
        lastInteractionAt: now,
        activeProcessingEmotion: "focused",
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "DOCUMENT_INGESTION_PROGRESS": {
      const next: EmotionEngineState = {
        ...state,
        isSleeping: false,
        isIngesting: true,
        lastInteractionAt: now,
        activeProcessingEmotion: "attentive",
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "DOCUMENT_INGESTION_SUCCEEDED": {
      const nextBase: EmotionEngineState = {
        ...state,
        isIngesting: false,
        isLongWaiting: false,
        generationStartedAt: state.isGenerating || state.isEvaluating ? state.generationStartedAt : null,
        lastInteractionAt: now,
      };
      return setTransient(nextBase, "excited", "task_completion", config.excitedDurationMs, now);
    }

    case "DOCUMENT_INGESTION_FAILED": {
      const nextBase: EmotionEngineState = {
        ...state,
        isIngesting: false,
        isLongWaiting: false,
        generationStartedAt: state.isGenerating || state.isEvaluating ? state.generationStartedAt : null,
        lastInteractionAt: now,
      };
      return setTransient(nextBase, "concerned", "critical_error", config.concernedDurationMs, now);
    }

    case "EVALUATION_STARTED": {
      const next: EmotionEngineState = {
        ...state,
        isSleeping: false,
        isEvaluating: true,
        isLongWaiting: false,
        generationStartedAt: state.generationStartedAt ?? now,
        lastInteractionAt: now,
        activeProcessingEmotion: "thinking",
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "EVALUATION_SUCCEEDED":
    case "CODE_REVIEW_COMPLETED": {
      const nextBase: EmotionEngineState = {
        ...state,
        isEvaluating: false,
        isLongWaiting: false,
        generationStartedAt: state.isGenerating || state.isIngesting ? state.generationStartedAt : null,
        lastInteractionAt: now,
      };
      return setTransient(nextBase, "proud", "task_completion", config.proudDurationMs, now);
    }

    case "EVALUATION_FAILED": {
      const nextBase: EmotionEngineState = {
        ...state,
        isEvaluating: false,
        isLongWaiting: false,
        generationStartedAt: state.isGenerating || state.isIngesting ? state.generationStartedAt : null,
        lastInteractionAt: now,
      };
      return setTransient(nextBase, "concerned", "critical_error", config.concernedDurationMs, now);
    }

    case "HOVER_ENTER": {
      const next: EmotionEngineState = {
        ...state,
        isHovered: true,
        isDrowsy: false,
        isSleeping: false,
        lastInteractionAt: now,
        hoverEmotion: "welcoming",
        hoverExpiresAt: now + config.welcomingDurationMs,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "HOVER_FAST_MOVE": {
      const next: EmotionEngineState = {
        ...state,
        isHovered: true,
        lastInteractionAt: now,
        hoverEmotion: "surprised",
        hoverExpiresAt: now + config.surprisedDurationMs,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "HOVER_REPEATED": {
      const next: EmotionEngineState = {
        ...state,
        isSleeping: false,
        lastInteractionAt: now,
        hoverEmotion: "playful",
        hoverExpiresAt: now + config.playfulDurationMs,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "MASCOT_CLICK":
    case "MASCOT_TAP": {
      const wasSleeping = state.isSleeping;
      if (isActiveProcessing(state) || state.transientTier === "critical_error") {
        return { ...state, lastInteractionAt: now };
      }
      const nextCount = wasSleeping ? state.clickCycleCount : state.clickCycleCount + 1;
      const cycleReactions: MascotEmotion[] = [
        "playful", "excited", "proud", "surprised", "winking", "bashful", "amused", "inspired", "grateful",
      ];
      const reaction: MascotEmotion = wasSleeping
        ? "welcoming"
        : cycleReactions[(nextCount - 1) % cycleReactions.length];
      const duration =
        reaction === "surprised"
          ? config.surprisedDurationMs
          : reaction === "excited"
          ? config.excitedDurationMs
          : reaction === "proud"
          ? config.proudDurationMs
          : reaction === "welcoming"
          ? config.welcomingDurationMs
          : config.playfulDurationMs;

      return setTransient(
        {
          ...state,
          isSleeping: false,
          transientEmotion: null,
          transientTier: null,
          clickCycleCount: nextCount,
          lastInteractionAt: now,
        },
        reaction,
        "user_feedback",
        duration,
        now,
      );
    }

    case "HOVER_LEAVE": {
      const next: EmotionEngineState = {
        ...state,
        isHovered: false,
        hoverEmotion: null,
        hoverExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "CONVERSATION_CHANGED": {
      if (!event.hasActiveConversation) {
        return {
          ...createInitialEmotionState(now),
          isHovered: state.isHovered,
          transientEmotion: "welcoming",
          transientTier: "task_completion",
          transientExpiresAt: now + config.welcomingDurationMs,
          emotion: "welcoming",
        };
      }
      if (event.latestMessage?.status === "error") {
        return setTransient(
          {
            ...state,
            isSleeping: false,
            isGenerating: false,
            isTyping: false,
            isLongWaiting: false,
            generationStartedAt: null,
            lastInteractionAt: now,
            baseEmotion: "neutral",
          },
          "concerned",
          "critical_error",
          config.concernedDurationMs,
          now,
        );
      }
      const next: EmotionEngineState = {
        ...state,
        isSleeping: false,
        isTyping: false,
        isLongWaiting: false,
        lastInteractionAt: now,
        baseEmotion: "neutral",
        transientEmotion: null,
        transientTier: null,
        transientExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "PRE_SLEEP_DROWSY": {
      if (isActiveProcessing(state) || state.isTyping || state.isHovered || state.isSleeping) {
        return state;
      }
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: true,
        transientEmotion: null,
        transientTier: null,
        transientExpiresAt: null,
        hoverEmotion: null,
        hoverExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    case "INACTIVITY_TIMEOUT": {
      if (isActiveProcessing(state) || state.isTyping || state.isHovered) {
        return state;
      }
      const next: EmotionEngineState = {
        ...state,
        isDrowsy: false,
        isSleeping: true,
        transientEmotion: null,
        transientTier: null,
        transientExpiresAt: null,
        hoverEmotion: null,
        hoverExpiresAt: null,
      };
      return { ...next, emotion: resolveDisplayedEmotion(next, now) };
    }

    default:
      return state;
  }
}

export interface EmotionStore {
  getState: () => EmotionEngineState;
  dispatch: (event: MascotEvent) => void;
  subscribe: (listener: () => void) => () => void;
  destroy: () => void;
}

export function createEmotionStore(
  partialConfig: Partial<EmotionPriorityConfig> = {},
): EmotionStore {
  const config: EmotionPriorityConfig = {
    ...DEFAULT_EMOTION_CONFIG,
    ...partialConfig,
  };

  let state = createInitialEmotionState(Date.now());
  const listeners = new Set<() => void>();
  let expiryTimer: ReturnType<typeof setTimeout> | null = null;
  let sleepTimer: ReturnType<typeof setTimeout> | null = null;
  let longTaskTimer: ReturnType<typeof setTimeout> | null = null;

  const clearTimers = () => {
    if (expiryTimer !== null) {
      clearTimeout(expiryTimer);
      expiryTimer = null;
    }
    if (sleepTimer !== null) {
      clearTimeout(sleepTimer);
      sleepTimer = null;
    }
    if (longTaskTimer !== null) {
      clearTimeout(longTaskTimer);
      longTaskTimer = null;
    }
  };

  const notify = () => {
    for (const listener of listeners) {
      listener();
    }
  };

  const scheduleTimers = () => {
    clearTimers();
    const now = Date.now();

    const soonestExpiry = [state.transientExpiresAt, state.hoverExpiresAt]
      .filter((t): t is number => t !== null && t > now)
      .sort((a, b) => a - b)[0];

    if (soonestExpiry !== undefined) {
      const waitMs = Math.max(20, soonestExpiry - now);
      expiryTimer = setTimeout(() => {
        expiryTimer = null;
        const expired = expireTransientEmotion(state, Date.now());
        if (
          expired.emotion !== state.emotion ||
          expired.transientEmotion !== state.transientEmotion ||
          expired.hoverEmotion !== state.hoverEmotion
        ) {
          state = expired;
          scheduleTimers();
          notify();
        }
      }, waitMs);
    }

    if (
      isActiveProcessing(state) &&
      !state.isLongWaiting &&
      state.generationStartedAt !== null &&
      config.longRunningTaskMs > 0
    ) {
      const elapsedTaskMs = Math.max(0, now - state.generationStartedAt);
      const remainingLongMs = Math.max(20, config.longRunningTaskMs - elapsedTaskMs);
      longTaskTimer = setTimeout(() => {
        longTaskTimer = null;
        const next = reduceEmotionState(state, { type: "LONG_RUNNING_TASK" }, Date.now(), config);
        if (next !== state) {
          state = next;
          scheduleTimers();
          notify();
        }
      }, remainingLongMs);
    }

    if (
      !isActiveProcessing(state) &&
      !state.isTyping &&
      !state.isSleeping &&
      !state.isHovered &&
      config.inactivitySleepMs > 0
    ) {
      const elapsedSinceInteraction = Math.max(0, now - state.lastInteractionAt);
      const drowsyWindowMs = Math.min(
        Math.max(0, config.drowsyDurationMs ?? 3500),
        Math.floor(config.inactivitySleepMs * 0.45),
      );
      if (!state.isDrowsy && drowsyWindowMs >= 40) {
        const drowsyAtMs = config.inactivitySleepMs - drowsyWindowMs;
        const remainingDrowsyMs = Math.max(20, drowsyAtMs - elapsedSinceInteraction);
        sleepTimer = setTimeout(() => {
          sleepTimer = null;
          const next = reduceEmotionState(state, { type: "PRE_SLEEP_DROWSY" }, Date.now(), config);
          if (next !== state) {
            state = next;
            scheduleTimers();
            notify();
          }
        }, remainingDrowsyMs);
      } else {
        const remainingSleepMs = Math.max(20, config.inactivitySleepMs - elapsedSinceInteraction);
        sleepTimer = setTimeout(() => {
          sleepTimer = null;
          const next = reduceEmotionState(state, { type: "INACTIVITY_TIMEOUT" }, Date.now(), config);
          if (next !== state) {
            state = next;
            notify();
          }
        }, remainingSleepMs);
      }
    }
  };

  const dispatch = (event: MascotEvent) => {
    const prevEmotion = state.emotion;
    const prevSleeping = state.isSleeping;
    const prevDrowsy = state.isDrowsy;
    const prevGenerating = state.isGenerating;
    const prevHovered = state.isHovered;
    const prevTyping = state.isTyping;
    const next = reduceEmotionState(state, event, Date.now(), config);
    state = next;
    scheduleTimers();
    if (
      next.emotion !== prevEmotion ||
      next.isSleeping !== prevSleeping ||
      next.isDrowsy !== prevDrowsy ||
      next.isGenerating !== prevGenerating ||
      next.isHovered !== prevHovered ||
      next.isTyping !== prevTyping
    ) {
      notify();
    }
  };

  return {
    getState: () => state,
    dispatch,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    destroy: () => {
      clearTimers();
      listeners.clear();
    },
  };
}

export const sharedNexarionEmotionStore = createEmotionStore();
