import type { MascotEmotion } from "./nexarionEmotionEngine";

export interface BlinkProfile {
  enabled: boolean;
  minIntervalMs: number;
  maxIntervalMs: number;
  blinkHoldMs: number;
  doubleBlinkChance: number;
  doubleBlinkGapMs: number;
}

export interface EyeOffset {
  x: number;
  y: number;
}

export interface MascotAnimationSnapshot {
  isBlinking: boolean;
  eyeOffset: EyeOffset;
}

export const FAST_CURSOR_SPEED_THRESHOLD = 1.15; // px/ms
export const FAST_CURSOR_COOLDOWN_MS = 1400;
export const REPEATED_HOVER_WINDOW_MS = 6000;
export const REPEATED_HOVER_THRESHOLD = 3;

export function clamp(val: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, val));
}

/**
 * Converts normalized pointer coordinates in [-1, 1] around the mascot center
 * into natural bounded eye offsets inside the SVG viewBox.
 */
export function computeCursorGazeOffset(normX: number, normY: number): EyeOffset {
  const cx = clamp(normX, -1, 1);
  const cy = clamp(normY, -1, 1);
  return {
    x: Number((cx * 4.2).toFixed(2)),
    y: Number((cy * 2.8).toFixed(2)),
  };
}

/**
 * Maps pixel displacement (dx, dy) from mascot center to smooth normalized [-1, 1]
 * tracking factors so cursor following works smoothly across the entire chat viewport.
 */
export function computeViewportFollowVector(
  dxPx: number,
  dyPx: number,
  radiusPx: number = 220,
): { normX: number; normY: number } {
  const safeRadius = Math.max(40, radiusPx);
  return {
    normX: Number(Math.tanh(dxPx / safeRadius).toFixed(3)),
    normY: Number(Math.tanh(dyPx / safeRadius).toFixed(3)),
  };
}

export interface UpwardLookAdjustment {
  intensity: number;
  isLookingUp: boolean;
  eyeOffsetY: number;
  eyeScaleXBoost: number;
  eyeScaleYBoost: number;
  eyeTiltDeg: number;
  headLiftY: number;
  headScaleBoost: number;
  earsLiftY: number;
  earsScaleYBoost: number;
  vibrissaLiftDeg: number;
}

/**
 * Computes subtle upward-looking geometry adjustments when tracking an upward cursor target.
 */
export function computeUpwardLookAdjustment(normY: number): UpwardLookAdjustment {
  const intensity = clamp((-normY - 0.12) / 0.72, 0, 1);
  if (intensity <= 0) {
    return {
      intensity: 0,
      isLookingUp: false,
      eyeOffsetY: 0,
      eyeScaleXBoost: 0,
      eyeScaleYBoost: 0,
      eyeTiltDeg: 0,
      headLiftY: 0,
      headScaleBoost: 0,
      earsLiftY: 0,
      earsScaleYBoost: 0,
      vibrissaLiftDeg: 0,
    };
  }
  return {
    intensity: Number(intensity.toFixed(3)),
    isLookingUp: intensity >= 0.18,
    eyeOffsetY: Number((-2.2 * intensity).toFixed(2)),
    eyeScaleXBoost: Number((0.03 * intensity).toFixed(3)),
    eyeScaleYBoost: Number((0.1 * intensity).toFixed(3)),
    eyeTiltDeg: Number((3.0 * intensity).toFixed(2)),
    headLiftY: Number((-1.0 * intensity).toFixed(2)),
    headScaleBoost: 0,
    earsLiftY: Number((-0.8 * intensity).toFixed(2)),
    earsScaleYBoost: Number((0.03 * intensity).toFixed(3)),
    vibrissaLiftDeg: Number((2.5 * intensity).toFixed(2)),
  };
}

export interface TrackingTargetNorm {
  normX: number;
  normY: number;
}

export interface SpringAxisState {
  pos: number;
  vel: number;
}

export interface EyeHeadTrackingSpringState {
  wasActive: boolean;
  headLagRemainingSec: number;
  headHoldX: number;
  headHoldY: number;
  eyeX: SpringAxisState;
  eyeY: SpringAxisState;
  headX: SpringAxisState;
  headY: SpringAxisState;
}

export interface GazeGeometryOffsets {
  eyeOffsetX: number;
  eyeOffsetY: number;
  eyeScaleXBoost: number;
  eyeScaleYBoost: number;
  eyeTiltDeg: number;
  headRotateDeg: number;
  headTranslateX: number;
  headTranslateY: number;
  earsTranslateX: number;
  earsTranslateY: number;
  earsScaleYBoost: number;
  leftEarTiltDeg: number;
  rightEarTiltDeg: number;
  leftVibrissaShiftDeg: number;
  rightVibrissaShiftDeg: number;
  gazeVertical: "up" | "down" | "center";
}

export const EYE_TRACK_SPRING_STIFFNESS = 260;
export const EYE_TRACK_SPRING_DAMPING = 32;
export const HEAD_TRACK_SPRING_STIFFNESS = 95;
export const HEAD_TRACK_SPRING_DAMPING = 20;
export const HEAD_FOLLOW_LAG_SEC = 0.075;
export const TRACKING_SETTLE_EPSILON = 0.0025;

/**
 * Computes normalized [-1, 1] cursor direction relative to mascot center with a smooth
 * radial deadzone so small cursor jitter near the center does not cause trembling.
 */
export function computeCursorTargetWithDeadzone(
  dxPx: number,
  dyPx: number,
  radiusPx: number = 240,
  deadzonePx: number = 12,
): TrackingTargetNorm {
  const dist = Math.hypot(dxPx, dyPx);
  if (dist <= deadzonePx || dist === 0) {
    return { normX: 0, normY: 0 };
  }
  const effectiveRatio = (dist - deadzonePx) / dist;
  const safeRadius = Math.max(40, radiusPx);
  return {
    normX: Number(Math.tanh((dxPx * effectiveRatio) / safeRadius).toFixed(4)),
    normY: Number(Math.tanh((dyPx * effectiveRatio) / safeRadius).toFixed(4)),
  };
}

export function createInitialTrackingSpringState(): EyeHeadTrackingSpringState {
  return {
    wasActive: false,
    headLagRemainingSec: 0,
    headHoldX: 0,
    headHoldY: 0,
    eyeX: { pos: 0, vel: 0 },
    eyeY: { pos: 0, vel: 0 },
    headX: { pos: 0, vel: 0 },
    headY: { pos: 0, vel: 0 },
  };
}

export function stepSpringAxis(
  axis: SpringAxisState,
  target: number,
  stiffness: number,
  damping: number,
  dtSec: number,
): SpringAxisState {
  const safeDt = clamp(dtSec, 0.001, 0.05);
  const substeps = 2;
  const h = safeDt / substeps;
  let pos = axis.pos;
  let vel = axis.vel;
  for (let i = 0; i < substeps; i++) {
    const force = stiffness * (target - pos) - damping * vel;
    vel += force * h;
    pos += vel * h;
  }
  return { pos, vel };
}

/**
 * Advances the eye-first, head-following damped spring system:
 * 1. Eyes immediately track cursor direction.
 * 2. Head waits a brief natural lag (~75ms) on engagement and turns smoothly behind the eyes.
 * 3. When returning to neutral (isActive=false), eyes return first while head follows behind.
 */
export function stepEyeHeadTrackingSpring(
  prev: EyeHeadTrackingSpringState,
  target: TrackingTargetNorm,
  isActive: boolean,
  dtSec: number,
): { state: EyeHeadTrackingSpringState; isSettled: boolean } {
  const safeDt = clamp(dtSec, 0.001, 0.05);
  let headLagRemainingSec = prev.headLagRemainingSec;
  let headHoldX = prev.headHoldX;
  let headHoldY = prev.headHoldY;

  if (isActive !== prev.wasActive) {
    headLagRemainingSec = HEAD_FOLLOW_LAG_SEC;
    headHoldX = isActive ? 0 : prev.headX.pos;
    headHoldY = isActive ? 0 : prev.headY.pos;
  }

  const eyeTargetX = isActive ? clamp(target.normX, -1, 1) : 0;
  const eyeTargetY = isActive ? clamp(target.normY, -1, 1) : 0;

  const nextEyeX = stepSpringAxis(
    prev.eyeX,
    eyeTargetX,
    EYE_TRACK_SPRING_STIFFNESS,
    EYE_TRACK_SPRING_DAMPING,
    safeDt,
  );
  const nextEyeY = stepSpringAxis(
    prev.eyeY,
    eyeTargetY,
    EYE_TRACK_SPRING_STIFFNESS,
    EYE_TRACK_SPRING_DAMPING,
    safeDt,
  );

  let headTargetX = eyeTargetX;
  let headTargetY = eyeTargetY;
  if (headLagRemainingSec > 0) {
    headTargetX = headHoldX;
    headTargetY = headHoldY;
    headLagRemainingSec = Math.max(0, headLagRemainingSec - safeDt);
  }

  const nextHeadX = stepSpringAxis(
    prev.headX,
    headTargetX,
    HEAD_TRACK_SPRING_STIFFNESS,
    HEAD_TRACK_SPRING_DAMPING,
    safeDt,
  );
  const nextHeadY = stepSpringAxis(
    prev.headY,
    headTargetY,
    HEAD_TRACK_SPRING_STIFFNESS,
    HEAD_TRACK_SPRING_DAMPING,
    safeDt,
  );

  const eyeSettled =
    Math.abs(nextEyeX.pos - eyeTargetX) < TRACKING_SETTLE_EPSILON &&
    Math.abs(nextEyeY.pos - eyeTargetY) < TRACKING_SETTLE_EPSILON &&
    Math.abs(nextEyeX.vel) < TRACKING_SETTLE_EPSILON &&
    Math.abs(nextEyeY.vel) < TRACKING_SETTLE_EPSILON;

  const headSettled =
    headLagRemainingSec === 0 &&
    Math.abs(nextHeadX.pos - eyeTargetX) < TRACKING_SETTLE_EPSILON &&
    Math.abs(nextHeadY.pos - eyeTargetY) < TRACKING_SETTLE_EPSILON &&
    Math.abs(nextHeadX.vel) < TRACKING_SETTLE_EPSILON &&
    Math.abs(nextHeadY.vel) < TRACKING_SETTLE_EPSILON;

  return {
    state: {
      wasActive: isActive,
      headLagRemainingSec,
      headHoldX,
      headHoldY,
      eyeX: nextEyeX,
      eyeY: nextEyeY,
      headX: nextHeadX,
      headY: nextHeadY,
    },
    isSettled: eyeSettled && headSettled,
  };
}

/**
 * Projects spring positions into subtle, anatomically consistent SVG transform offsets
 * for eyes (primary), head (secondary), ears, and vibrissae without distorting geometry.
 */
export function computeGazeGeometryFromSpring(
  spring: EyeHeadTrackingSpringState,
): GazeGeometryOffsets {
  const ex = clamp(spring.eyeX.pos, -1, 1);
  const ey = clamp(spring.eyeY.pos, -1, 1);
  const hx = clamp(spring.headX.pos, -1, 1);
  const hy = clamp(spring.headY.pos, -1, 1);

  const upEyeFactor = ey < -0.1 ? clamp((-ey - 0.1) / 0.9, 0, 1) : 0;
  const upwardShiftY = ey < 0 ? ey * 5.8 : ey * 3.2;
  const headY = hy < 0 ? hy * 6.4 : hy * 4.4;
  const earsY = hy < 0 ? hy * 2.0 : hy * 1.0;
  const vibrissaPitch = -hy * (hy < 0 ? 4.5 : 2.0);

  return {
    eyeOffsetX: Number((ex * 4.5).toFixed(2)),
    eyeOffsetY: Number(upwardShiftY.toFixed(2)),
    eyeScaleXBoost: Number((upEyeFactor * 0.04).toFixed(3)),
    eyeScaleYBoost: Number((upEyeFactor * 0.12).toFixed(3)),
    eyeTiltDeg: Number((upEyeFactor * 3.5).toFixed(2)),
    headRotateDeg: Number((hx * 11.5).toFixed(2)),
    headTranslateX: Number((hx * 5.8).toFixed(2)),
    headTranslateY: Number(headY.toFixed(2)),
    earsTranslateX: Number((-hx * 1.4).toFixed(2)),
    earsTranslateY: Number(earsY.toFixed(2)),
    earsScaleYBoost: Number((upEyeFactor * 0.04).toFixed(3)),
    leftEarTiltDeg: Number((hx * 4.5 - upEyeFactor * 2.5).toFixed(2)),
    rightEarTiltDeg: Number((hx * 4.5 + upEyeFactor * 2.5).toFixed(2)),
    leftVibrissaShiftDeg: Number((hx * 2.0 + vibrissaPitch).toFixed(2)),
    rightVibrissaShiftDeg: Number((hx * 2.0 - vibrissaPitch).toFixed(2)),
    gazeVertical: ey <= -0.18 ? "up" : ey >= 0.2 ? "down" : "center",
  };
}

export function computePointerSpeedPxPerMs(
  prev: { x: number; y: number; t: number },
  next: { x: number; y: number; t: number },
): number {
  const dt = Math.max(1, next.t - prev.t);
  const dx = next.x - prev.x;
  const dy = next.y - prev.y;
  return Math.hypot(dx, dy) / dt;
}

export function getBlinkProfileForEmotion(emotion: MascotEmotion): BlinkProfile {
  switch (emotion) {
    case "amused":
    case "winking":
    case "sleeping":
      return {
        enabled: false,
        minIntervalMs: 0,
        maxIntervalMs: 0,
        blinkHoldMs: 0,
        doubleBlinkChance: 0,
        doubleBlinkGapMs: 0,
      };
    case "sleepy":
      return {
        enabled: true,
        minIntervalMs: 3600,
        maxIntervalMs: 6200,
        blinkHoldMs: 240,
        doubleBlinkChance: 0.05,
        doubleBlinkGapMs: 240,
      };
    case "determined":
    case "thinking":
    case "focused":
    case "investigating":
      return {
        enabled: true,
        minIntervalMs: 4000,
        maxIntervalMs: 7200,
        blinkHoldMs: 145,
        doubleBlinkChance: 0.1,
        doubleBlinkGapMs: 185,
      };
    case "inspired":
    case "excited":
    case "proud":
    case "playful":
      return {
        enabled: true,
        minIntervalMs: 3400,
        maxIntervalMs: 6200,
        blinkHoldMs: 115,
        doubleBlinkChance: 0.16,
        doubleBlinkGapMs: 155,
      };
    case "surprised":
      return {
        enabled: true,
        minIntervalMs: 4200,
        maxIntervalMs: 7200,
        blinkHoldMs: 100,
        doubleBlinkChance: 0.08,
        doubleBlinkGapMs: 150,
      };
    case "exploring":
    case "curious":
    case "attentive":
    case "welcoming":
      return {
        enabled: true,
        minIntervalMs: 3800,
        maxIntervalMs: 7000,
        blinkHoldMs: 120,
        doubleBlinkChance: 0.14,
        doubleBlinkGapMs: 165,
      };
    case "sad":
    case "disappointed":
    case "concerned":
    case "unsatisfied":
      return {
        enabled: true,
        minIntervalMs: 4500,
        maxIntervalMs: 8000,
        blinkHoldMs: 185,
        doubleBlinkChance: 0.08,
        doubleBlinkGapMs: 210,
      };
    case "dubious":
      return {
        enabled: true,
        minIntervalMs: 3600,
        maxIntervalMs: 6500,
        blinkHoldMs: 165,
        doubleBlinkChance: 0.12,
        doubleBlinkGapMs: 190,
      };
    case "relieved":
      return {
        enabled: true,
        minIntervalMs: 4400,
        maxIntervalMs: 7800,
        blinkHoldMs: 170,
        doubleBlinkChance: 0.08,
        doubleBlinkGapMs: 190,
      };
    case "grateful":
    case "bashful":
    case "happy":
      return {
        enabled: true,
        minIntervalMs: 3600,
        maxIntervalMs: 6800,
        blinkHoldMs: 125,
        doubleBlinkChance: 0.15,
        doubleBlinkGapMs: 165,
      };
    case "neutral":
    default:
      return {
        enabled: true,
        minIntervalMs: 4200,
        maxIntervalMs: 7800,
        blinkHoldMs: 135,
        doubleBlinkChance: 0.12,
        doubleBlinkGapMs: 175,
      };
  }
}

export function getEyeSaccadeCandidates(emotion: MascotEmotion): EyeOffset[] {
  switch (emotion) {
    case "exploring":
      return [{ x: 0, y: -0.4 }, { x: -2.5, y: 0.8 }, { x: 2.5, y: -1.2 }];
    case "bashful":
      return [{ x: 2.2, y: 1.6 }, { x: -1.5, y: 1.2 }];
    case "inspired":
      return [{ x: 1.6, y: -2 }, { x: 0, y: -0.8 }];
    case "determined":
      return [{ x: 0, y: 0.3 }, { x: -1, y: 0.8 }, { x: 1, y: 0.8 }];
    case "thinking":
      return [
        { x: -2.6, y: -0.9 },
        { x: 2.6, y: -0.9 },
        { x: 0, y: -0.6 },
      ];
    case "focused":
    case "attentive":
    case "investigating":
      return [
        { x: 0, y: -0.3 },
        { x: 0.7, y: -0.3 },
        { x: -0.7, y: -0.3 },
      ];
    case "dubious":
      return [
        { x: 0.9, y: -0.4 },
        { x: 1.4, y: -0.6 },
        { x: 0, y: 0 },
      ];
    case "relieved":
      return [{ x: 0, y: -0.4 }];
    case "curious":
    case "welcoming":
      return [
        { x: 0, y: -1.1 },
        { x: 1.2, y: -1.2 },
        { x: -1.1, y: -1.0 },
      ];
    case "excited":
    case "proud":
    case "playful":
      return [
        { x: 0, y: -1.0 },
        { x: 1.2, y: -1.2 },
        { x: -1.2, y: -1.2 },
      ];
    case "surprised":
      return [{ x: 0, y: -1.4 }];
    case "sad":
    case "concerned":
      return [
        { x: 0, y: 1.4 },
        { x: -0.8, y: 1.6 },
        { x: 0.8, y: 1.5 },
      ];
    case "disappointed":
    case "unsatisfied":
      return [
        { x: 0, y: 0.7 },
        { x: -0.9, y: 0.8 },
        { x: 0.7, y: 0.6 },
      ];
    case "happy":
      return [
        { x: 0, y: -1.0 },
        { x: 0.8, y: -1.1 },
        { x: -0.8, y: -1.1 },
      ];
    case "sleepy":
      return [{ x: 0, y: 1.6 }];
    case "sleeping":
      return [{ x: 0, y: 2.0 }];
    case "neutral":
    default:
      return [
        { x: 0, y: 0 },
        { x: 0, y: 0 },
        { x: 0.9, y: -0.2 },
        { x: 0, y: 0 },
        { x: -0.9, y: -0.2 },
      ];
  }
}

export function getSaccadeIntervalMs(emotion: MascotEmotion): number {
  switch (emotion) {
    case "exploring":
      return 850;
    case "bashful":
    case "inspired":
      return 1300;
    case "determined":
      return 1750;
    case "thinking":
      return 2600;
    case "excited":
    case "playful":
      return 2800;
    case "curious":
    case "welcoming":
      return 3800;
    case "focused":
    case "attentive":
    case "investigating":
      return 4500;
    case "happy":
    case "proud":
    case "relieved":
    case "dubious":
    case "sad":
    case "concerned":
      return 4800;
    case "neutral":
      return 5500;
    default:
      return 0;
  }
}

export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export interface AnimationControllerHandle {
  setEmotion: (emotion: MascotEmotion) => void;
  setPaused: (paused: boolean) => void;
  triggerBlinkNow: () => void;
  getSnapshot: () => MascotAnimationSnapshot;
  destroy: () => void;
}

export function createMascotAnimationController(
  onUpdate: (snapshot: MascotAnimationSnapshot) => void,
  options: {
    initialEmotion?: MascotEmotion;
    random?: () => number;
    reducedMotion?: boolean;
  } = {},
): AnimationControllerHandle {
  const rand = options.random ?? Math.random;
  const isReducedMotion = options.reducedMotion ?? prefersReducedMotion();

  let currentEmotion: MascotEmotion = options.initialEmotion ?? "neutral";
  let paused = false;
  let destroyed = false;

  let snapshot: MascotAnimationSnapshot = {
    isBlinking: false,
    eyeOffset: getEyeSaccadeCandidates(currentEmotion)[0] ?? { x: 0, y: 0 },
  };

  let blinkWaitTimer: ReturnType<typeof setTimeout> | null = null;
  let blinkHoldTimer: ReturnType<typeof setTimeout> | null = null;
  let doubleBlinkTimer: ReturnType<typeof setTimeout> | null = null;
  let saccadeTimer: ReturnType<typeof setTimeout> | null = null;

  const clearBlinkTimers = () => {
    if (blinkWaitTimer !== null) {
      clearTimeout(blinkWaitTimer);
      blinkWaitTimer = null;
    }
    if (blinkHoldTimer !== null) {
      clearTimeout(blinkHoldTimer);
      blinkHoldTimer = null;
    }
    if (doubleBlinkTimer !== null) {
      clearTimeout(doubleBlinkTimer);
      doubleBlinkTimer = null;
    }
  };

  const clearSaccadeTimer = () => {
    if (saccadeTimer !== null) {
      clearTimeout(saccadeTimer);
      saccadeTimer = null;
    }
  };

  const emit = (next: MascotAnimationSnapshot) => {
    if (destroyed) return;
    snapshot = next;
    onUpdate(snapshot);
  };

  const runBlinkPulse = (profile: BlinkProfile, allowDouble: boolean) => {
    if (destroyed || paused || isReducedMotion || !profile.enabled) return;

    emit({ ...snapshot, isBlinking: true });
    blinkHoldTimer = setTimeout(() => {
      blinkHoldTimer = null;
      emit({ ...snapshot, isBlinking: false });

      if (allowDouble && rand() < profile.doubleBlinkChance) {
        doubleBlinkTimer = setTimeout(() => {
          doubleBlinkTimer = null;
          runBlinkPulse(profile, false);
        }, profile.doubleBlinkGapMs);
      } else {
        scheduleNextBlink();
      }
    }, profile.blinkHoldMs);
  };

  const scheduleNextBlink = () => {
    clearBlinkTimers();
    if (destroyed || paused || isReducedMotion) return;

    const profile = getBlinkProfileForEmotion(currentEmotion);
    if (!profile.enabled) {
      if (snapshot.isBlinking) {
        emit({ ...snapshot, isBlinking: false });
      }
      return;
    }

    const span = Math.max(200, profile.maxIntervalMs - profile.minIntervalMs);
    const waitMs = Math.round(profile.minIntervalMs + rand() * span);
    blinkWaitTimer = setTimeout(() => {
      blinkWaitTimer = null;
      runBlinkPulse(profile, true);
    }, waitMs);
  };

  const scheduleNextSaccade = () => {
    clearSaccadeTimer();
    const baseCandidates = getEyeSaccadeCandidates(currentEmotion);
    if (destroyed || paused || isReducedMotion) {
      const rest = baseCandidates[0] ?? { x: 0, y: 0 };
      if (snapshot.eyeOffset.x !== rest.x || snapshot.eyeOffset.y !== rest.y) {
        emit({ ...snapshot, eyeOffset: rest });
      }
      return;
    }

    const intervalMs = getSaccadeIntervalMs(currentEmotion);
    if (intervalMs <= 0 || baseCandidates.length <= 1) {
      return;
    }

    const jitterMs = Math.round(intervalMs * (0.75 + rand() * 0.5));
    saccadeTimer = setTimeout(() => {
      saccadeTimer = null;
      const idx = Math.floor(rand() * baseCandidates.length);
      const nextOffset = baseCandidates[idx] ?? { x: 0, y: 0 };
      emit({ ...snapshot, eyeOffset: nextOffset });
      scheduleNextSaccade();
    }, jitterMs);
  };

  const handleVisibilityChange = () => {
    if (typeof document === "undefined") return;
    setPaused(document.hidden);
  };

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", handleVisibilityChange);
    paused = Boolean(document.hidden);
  }

  const setEmotion = (nextEmotion: MascotEmotion) => {
    if (destroyed) return;
    const emotionChanged = nextEmotion !== currentEmotion;
    currentEmotion = nextEmotion;

    const restOffset = getEyeSaccadeCandidates(nextEmotion)[0] ?? { x: 0, y: 0 };
    if (emotionChanged) {
      emit({
        isBlinking: false,
        eyeOffset: restOffset,
      });
      scheduleNextBlink();
      scheduleNextSaccade();
    }
  };

  const setPaused = (nextPaused: boolean) => {
    if (destroyed || nextPaused === paused) return;
    paused = nextPaused;
    if (paused) {
      clearBlinkTimers();
      clearSaccadeTimer();
      if (snapshot.isBlinking) {
        emit({ ...snapshot, isBlinking: false });
      }
    } else {
      scheduleNextBlink();
      scheduleNextSaccade();
    }
  };

  const triggerBlinkNow = () => {
    if (destroyed || paused || isReducedMotion) return;
    const profile = getBlinkProfileForEmotion(currentEmotion);
    if (!profile.enabled) return;
    clearBlinkTimers();
    runBlinkPulse(profile, false);
  };

  scheduleNextBlink();
  scheduleNextSaccade();

  return {
    setEmotion,
    setPaused,
    triggerBlinkNow,
    getSnapshot: () => snapshot,
    destroy: () => {
      destroyed = true;
      clearBlinkTimers();
      clearSaccadeTimer();
      if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
        document.removeEventListener("visibilitychange", handleVisibilityChange);
      }
    },
  };
}
