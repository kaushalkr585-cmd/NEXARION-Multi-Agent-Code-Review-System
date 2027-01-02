import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;
import {
  MASCOT_EMOTION_LABELS,
  sharedNexarionEmotionStore,
  type EmotionStore,
  type MascotEmotion,
} from "./nexarionEmotionEngine";
import {
  clamp,
  computeCursorTargetWithDeadzone,
  computeGazeGeometryFromSpring,
  computePointerSpeedPxPerMs,
  createInitialTrackingSpringState,
  createMascotAnimationController,
  FAST_CURSOR_COOLDOWN_MS,
  FAST_CURSOR_SPEED_THRESHOLD,
  prefersReducedMotion,
  REPEATED_HOVER_THRESHOLD,
  REPEATED_HOVER_WINDOW_MS,
  stepEyeHeadTrackingSpring,
  type AnimationControllerHandle,
  type EyeHeadTrackingSpringState,
  type EyeOffset,
  type MascotAnimationSnapshot,
  type TrackingTargetNorm,
} from "./nexarionAnimationController";

// Exact geometric paths extracted from frontend/public/logo.svg so identity,
// proportions, and transparent alpha rendering stay 100% faithful.
export const NEXARION_LEFT_EYE_PATH =
  "M 26.59 59.69 L 26.59 60.07 L 28.13 61.61 L 28.90 62.57 L 30.43 64.87 L 30.43 65.06 L 31.20 66.02 L 31.39 66.59 L 32.35 67.75 L 33.12 68.13 L 34.08 68.32 L 34.65 68.71 L 35.80 69.09 L 41.56 70.62 L 42.33 70.62 L 42.13 70.05 L 40.41 67.94 L 37.53 64.87 L 36.00 63.91 L 35.61 63.91 L 33.50 62.76 L 33.12 62.76 L 31.01 61.61 L 30.62 61.61 L 30.24 61.22 L 29.86 61.03 L 29.47 61.03 L 28.71 60.65 L 28.32 60.26 L 27.94 60.26 L 27.36 59.88 L 26.98 59.88 Z";

export const NEXARION_RIGHT_EYE_PATH =
  "M 73.98 59.50 L 73.21 60.07 L 69.76 61.80 L 69.38 61.80 L 66.50 63.33 L 66.12 63.33 L 65.73 63.72 L 65.35 63.72 L 63.81 64.68 L 60.94 67.36 L 58.44 70.24 L 58.44 70.62 L 62.09 69.86 L 67.84 68.13 L 69.18 66.98 L 70.34 65.25 L 70.34 65.06 L 70.91 64.48 L 71.29 63.72 L 72.45 62.37 L 73.21 61.22 L 73.21 61.03 L 73.98 60.26 Z";

export const NEXARION_CHEEKS_PATH =
  "M 11.25 56.43 L 11.25 56.81 L 13.74 59.11 L 15.66 61.61 L 17.77 64.68 L 17.96 65.25 L 18.73 66.21 L 18.92 66.79 L 18.92 67.36 L 18.54 67.36 L 17.96 66.98 L 17.00 66.79 L 16.04 66.21 L 15.08 66.02 L 18.15 67.55 L 18.54 67.94 L 19.69 68.51 L 26.21 74.65 L 23.91 74.84 L 21.22 74.65 L 21.03 74.46 L 15.66 74.27 L 12.97 74.46 L 13.36 74.65 L 14.12 74.65 L 16.62 75.23 L 17.39 75.61 L 18.15 75.61 L 25.25 77.34 L 29.47 78.68 L 30.05 79.06 L 30.43 79.06 L 31.77 79.83 L 33.69 81.37 L 37.53 85.01 L 40.79 87.89 L 41.56 88.47 L 44.44 89.81 L 45.40 90.00 L 48.27 89.81 L 51.15 90.00 L 56.71 89.81 L 57.48 89.42 L 58.06 88.85 L 58.44 88.85 L 58.82 88.47 L 59.40 88.27 L 61.32 86.74 L 64.77 83.48 L 65.73 82.33 L 66.12 81.56 L 67.27 80.41 L 67.84 80.02 L 68.23 80.02 L 68.61 79.64 L 69.57 79.45 L 70.53 78.87 L 71.49 78.68 L 72.06 78.30 L 75.32 77.34 L 75.90 77.34 L 77.24 76.76 L 78.01 76.76 L 78.78 76.38 L 79.54 76.19 L 80.31 76.19 L 81.08 76.00 L 81.85 75.61 L 83.57 75.42 L 85.30 75.04 L 87.03 74.46 L 86.07 74.27 L 78.78 74.65 L 75.32 75.04 L 75.13 75.23 L 74.56 74.84 L 78.78 70.62 L 79.35 69.86 L 79.35 69.66 L 80.70 68.32 L 81.08 68.32 L 82.04 67.75 L 82.42 67.75 L 83.00 67.36 L 83.96 67.17 L 84.53 66.79 L 84.92 66.79 L 85.68 66.40 L 84.92 66.40 L 82.04 67.17 L 81.65 66.59 L 81.85 66.02 L 82.61 65.06 L 83.19 63.91 L 87.41 58.15 L 88.18 56.62 L 87.41 56.62 L 86.83 56.81 L 84.92 57.96 L 82.42 60.46 L 79.93 63.53 L 78.97 64.87 L 78.97 65.06 L 76.67 67.75 L 76.28 68.32 L 76.28 68.90 L 75.71 69.86 L 72.25 73.12 L 69.38 76.19 L 67.46 77.53 L 66.50 77.91 L 65.54 78.68 L 64.96 78.87 L 64.00 79.64 L 59.59 83.67 L 59.02 84.44 L 58.06 85.20 L 56.71 86.74 L 55.56 87.12 L 53.26 87.31 L 52.11 87.70 L 50.77 89.23 L 50.19 89.23 L 48.66 87.70 L 47.12 87.31 L 46.55 87.31 L 45.40 86.93 L 43.86 85.97 L 42.13 84.63 L 40.60 83.09 L 35.23 78.68 L 31.20 76.00 L 27.75 72.35 L 25.25 70.24 L 25.06 70.24 L 23.72 68.90 L 23.91 68.32 L 24.48 68.32 L 23.72 67.17 L 20.65 63.91 L 17.39 59.69 L 15.47 57.77 L 14.12 57.00 L 12.21 56.43 Z";

export const NEXARION_EARS_PATH =
  "M 86.26 10.00 L 85.68 10.00 L 82.81 12.30 L 77.63 15.76 L 73.79 18.63 L 73.21 19.21 L 71.87 20.17 L 71.68 20.17 L 64.20 25.73 L 62.47 27.27 L 60.74 28.42 L 55.56 27.84 L 54.60 27.65 L 54.41 27.46 L 53.07 27.27 L 47.51 27.27 L 44.82 27.65 L 40.79 28.61 L 40.41 28.61 L 40.02 28.42 L 39.45 27.84 L 38.68 27.46 L 32.93 23.05 L 31.01 21.70 L 30.82 21.70 L 29.47 20.55 L 27.36 19.02 L 26.59 18.63 L 25.25 17.48 L 24.48 17.10 L 23.91 16.52 L 19.50 13.26 L 14.89 10.19 L 14.51 10.19 L 14.70 11.92 L 14.51 12.88 L 14.70 16.91 L 14.51 32.45 L 14.70 52.01 L 14.89 52.40 L 15.66 51.82 L 16.04 50.86 L 16.43 50.48 L 16.62 49.90 L 17.39 48.94 L 17.58 48.37 L 18.54 47.22 L 18.73 46.64 L 18.54 41.08 L 19.11 17.67 L 19.88 18.06 L 22.76 20.17 L 24.29 21.51 L 25.06 21.89 L 34.27 28.80 L 38.30 32.25 L 40.22 33.41 L 40.79 33.41 L 41.75 32.45 L 43.67 31.68 L 47.70 30.91 L 49.62 30.72 L 53.45 30.91 L 57.48 31.68 L 58.06 32.06 L 58.63 32.06 L 59.59 32.64 L 59.98 32.64 L 61.13 33.41 L 61.51 33.41 L 64.77 29.95 L 67.84 27.65 L 69.76 26.50 L 76.86 20.94 L 81.46 17.67 L 82.23 17.29 L 82.23 46.26 L 83.38 47.79 L 83.76 48.75 L 84.15 49.14 L 85.68 52.21 L 86.45 52.21 Z";

const LEFT_EYE_CENTER = { x: 34.46, y: 65.15 };
const RIGHT_EYE_CENTER = { x: 66.21, y: 65.06 };
const LEFT_VIBRISSA_PIVOT = { x: 29.5, y: 76.5 };
const RIGHT_VIBRISSA_PIVOT = { x: 70.5, y: 76.5 };
const LEFT_EAR_PIVOT = { x: 40.6, y: 31.0 };
const RIGHT_EAR_PIVOT = { x: 59.4, y: 31.0 };

export interface EmotionGeometrySpec {
  headTransform: string;
  headOpacity: number;
  earsTransform: string;
  leftVibrissaRotateDeg: number;
  rightVibrissaRotateDeg: number;
  leftEyeScaleX: number;
  leftEyeScaleY: number;
  leftEyeRotateDeg: number;
  rightEyeScaleX: number;
  rightEyeScaleY: number;
  rightEyeRotateDeg: number;
  eyeOpacity: number;
}

export function getEmotionGeometrySpec(emotion: MascotEmotion): EmotionGeometrySpec {
  switch (emotion) {
    case "exploring":
      return {
        ...getEmotionGeometrySpec("curious"),
        headTransform: "rotate(3deg) translateY(-1px)",
        earsTransform: "rotate(-3deg) translateY(-1.5px) scaleY(1.06)",
        leftEyeScaleX: 1.19, leftEyeScaleY: 1.36, leftEyeRotateDeg: -10,
        rightEyeScaleX: 1.12, rightEyeScaleY: 1.18, rightEyeRotateDeg: 8,
      };
    case "determined":
      return {
        ...getEmotionGeometrySpec("focused"),
        headTransform: "translateY(1.6px) scale(1.045)",
        earsTransform: "translateY(2px) scaleY(0.91)",
        leftEyeScaleX: 1.23, leftEyeScaleY: 0.74, leftEyeRotateDeg: 11,
        rightEyeScaleX: 1.23, rightEyeScaleY: 0.74, rightEyeRotateDeg: -11,
        leftVibrissaRotateDeg: -6, rightVibrissaRotateDeg: 6,
      };
    case "inspired":
      return {
        ...getEmotionGeometrySpec("excited"),
        headTransform: "rotate(-4deg) translateY(-2px)",
        earsTransform: "translateY(-2px) scaleY(1.08)",
        leftEyeScaleY: 1.55, leftEyeRotateDeg: -14,
        rightEyeScaleY: 1.55, rightEyeRotateDeg: 14,
      };
    case "grateful":
      return {
        ...getEmotionGeometrySpec("happy"),
        headTransform: "translateY(1.6px) rotate(2deg)",
        earsTransform: "translateY(1px) scaleY(0.94)",
        leftEyeScaleY: 0.38, leftEyeRotateDeg: -20,
        rightEyeScaleY: 0.38, rightEyeRotateDeg: 20,
      };
    case "bashful":
      return {
        ...getEmotionGeometrySpec("happy"),
        headTransform: "translateY(2.6px) rotate(-9deg) scale(0.96)",
        earsTransform: "translateY(2.3px) scaleY(0.9)",
        leftEyeScaleY: 0.51, leftEyeRotateDeg: -17,
        rightEyeScaleY: 0.58, rightEyeRotateDeg: 17,
      };
    case "amused":
      return {
        ...getEmotionGeometrySpec("happy"),
        headTransform: "rotate(3deg) translateY(-2px)",
        earsTransform: "scaleY(1.03)",
        leftEyeScaleY: 0.76, leftEyeRotateDeg: -4,
        rightEyeScaleY: 0.76, rightEyeRotateDeg: 4,
        leftVibrissaRotateDeg: 5, rightVibrissaRotateDeg: -5,
      };
    case "winking":
      return {
        ...getEmotionGeometrySpec("playful"),
        headTransform: "rotate(-7deg) translateY(-1px)",
        leftEyeScaleY: 1.3, leftEyeRotateDeg: -6,
        rightEyeScaleY: 0.22, rightEyeRotateDeg: 16,
        leftVibrissaRotateDeg: 3, rightVibrissaRotateDeg: -8,
      };
    case "happy":
      return {
        headTransform: "translateY(-1.8px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.0px) scaleY(1.03)",
        leftVibrissaRotateDeg: 4.5,
        rightVibrissaRotateDeg: -4.5,
        leftEyeScaleX: 1.08,
        leftEyeScaleY: 0.62,
        leftEyeRotateDeg: -8,
        rightEyeScaleX: 1.08,
        rightEyeScaleY: 0.62,
        rightEyeRotateDeg: 8,
        eyeOpacity: 1,
      };
    case "excited":
      return {
        headTransform: "translateY(-2.4px) scale(1.03)",
        headOpacity: 1,
        earsTransform: "translateY(-2.0px) scaleY(1.05)",
        leftVibrissaRotateDeg: 7,
        rightVibrissaRotateDeg: -7,
        leftEyeScaleX: 1.18,
        leftEyeScaleY: 1.32,
        leftEyeRotateDeg: -4,
        rightEyeScaleX: 1.18,
        rightEyeScaleY: 1.32,
        rightEyeRotateDeg: 4,
        eyeOpacity: 1,
      };
    case "curious":
      return {
        headTransform: "rotate(-5.2deg) translateY(-1.2px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.6px) scaleY(1.04)",
        leftVibrissaRotateDeg: 5,
        rightVibrissaRotateDeg: -2.5,
        leftEyeScaleX: 1.08,
        leftEyeScaleY: 1.24,
        leftEyeRotateDeg: -3,
        rightEyeScaleX: 1.14,
        rightEyeScaleY: 1.32,
        rightEyeRotateDeg: 3,
        eyeOpacity: 1,
      };
    case "attentive":
      return {
        headTransform: "translateY(-1.4px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.8px) scaleY(1.05)",
        leftVibrissaRotateDeg: 4,
        rightVibrissaRotateDeg: -4,
        leftEyeScaleX: 1.1,
        leftEyeScaleY: 1.18,
        leftEyeRotateDeg: 0,
        rightEyeScaleX: 1.1,
        rightEyeScaleY: 1.18,
        rightEyeRotateDeg: 0,
        eyeOpacity: 1,
      };
    case "thinking":
      return {
        headTransform: "rotate(6.2deg) translateY(-1.4px)",
        headOpacity: 1,
        earsTransform: "translateY(-0.8px) scaleY(1.03)",
        leftVibrissaRotateDeg: 3.5,
        rightVibrissaRotateDeg: -1.5,
        leftEyeScaleX: 1.02,
        leftEyeScaleY: 0.76,
        leftEyeRotateDeg: 4,
        rightEyeScaleX: 1.05,
        rightEyeScaleY: 1.02,
        rightEyeRotateDeg: 2.5,
        eyeOpacity: 1,
      };
    case "focused":
      return {
        headTransform: "translateY(0.4px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.2px) scaleY(1.03)",
        leftVibrissaRotateDeg: 2,
        rightVibrissaRotateDeg: -2,
        leftEyeScaleX: 1.08,
        leftEyeScaleY: 0.72,
        leftEyeRotateDeg: 4,
        rightEyeScaleX: 1.08,
        rightEyeScaleY: 0.72,
        rightEyeRotateDeg: -4,
        eyeOpacity: 1,
      };
    case "investigating":
      return {
        headTransform: "rotate(-4.5deg) translateY(1.2px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.2px) scaleY(1.04)",
        leftVibrissaRotateDeg: 2.5,
        rightVibrissaRotateDeg: 1.5,
        leftEyeScaleX: 1.04,
        leftEyeScaleY: 0.54,
        leftEyeRotateDeg: 6,
        rightEyeScaleX: 1.12,
        rightEyeScaleY: 1.14,
        rightEyeRotateDeg: -4,
        eyeOpacity: 1,
      };
    case "relieved":
      return {
        headTransform: "translateY(1.0px)",
        headOpacity: 1,
        earsTransform: "translateY(0.6px) scaleY(0.99)",
        leftVibrissaRotateDeg: 3,
        rightVibrissaRotateDeg: -3,
        leftEyeScaleX: 1.1,
        leftEyeScaleY: 0.52,
        leftEyeRotateDeg: -10,
        rightEyeScaleX: 1.1,
        rightEyeScaleY: 0.52,
        rightEyeRotateDeg: 10,
        eyeOpacity: 1,
      };
    case "dubious":
      return {
        headTransform: "rotate(6.8deg) translateY(0.6px)",
        headOpacity: 0.96,
        earsTransform: "translateY(0.4px) scaleY(0.98)",
        leftVibrissaRotateDeg: -3.5,
        rightVibrissaRotateDeg: 4.5,
        leftEyeScaleX: 0.98,
        leftEyeScaleY: 0.46,
        leftEyeRotateDeg: 7,
        rightEyeScaleX: 1.14,
        rightEyeScaleY: 1.22,
        rightEyeRotateDeg: -5,
        eyeOpacity: 0.96,
      };
    case "surprised":
      return {
        headTransform: "translateY(-2.8px) scale(1.04)",
        headOpacity: 1,
        earsTransform: "translateY(-2.4px) scaleY(1.06)",
        leftVibrissaRotateDeg: 8,
        rightVibrissaRotateDeg: -8,
        leftEyeScaleX: 1.24,
        leftEyeScaleY: 1.44,
        leftEyeRotateDeg: -5,
        rightEyeScaleX: 1.24,
        rightEyeScaleY: 1.44,
        rightEyeRotateDeg: 5,
        eyeOpacity: 1,
      };
    case "sleepy":
      return {
        headTransform: "translateY(2.2px) rotate(-2.5deg)",
        headOpacity: 0.86,
        earsTransform: "translateY(1.4px) scaleY(0.96)",
        leftVibrissaRotateDeg: -4.5,
        rightVibrissaRotateDeg: 4.5,
        leftEyeScaleX: 0.98,
        leftEyeScaleY: 0.28,
        leftEyeRotateDeg: -6,
        rightEyeScaleX: 0.98,
        rightEyeScaleY: 0.28,
        rightEyeRotateDeg: 6,
        eyeOpacity: 0.8,
      };
    case "sleeping":
      return {
        headTransform: "translateY(2.8px)",
        headOpacity: 0.8,
        earsTransform: "translateY(1.8px) scaleY(0.94)",
        leftVibrissaRotateDeg: -6,
        rightVibrissaRotateDeg: 6,
        leftEyeScaleX: 0.96,
        leftEyeScaleY: 0.1,
        leftEyeRotateDeg: -4,
        rightEyeScaleX: 0.96,
        rightEyeScaleY: 0.1,
        rightEyeRotateDeg: 4,
        eyeOpacity: 0.7,
      };
    case "unsatisfied":
      return {
        headTransform: "rotate(4deg) translateY(0.8px)",
        headOpacity: 0.92,
        earsTransform: "translateY(0.8px) scaleY(0.98)",
        leftVibrissaRotateDeg: -3,
        rightVibrissaRotateDeg: 1.5,
        leftEyeScaleX: 0.98,
        leftEyeScaleY: 0.52,
        leftEyeRotateDeg: 5,
        rightEyeScaleX: 1.04,
        rightEyeScaleY: 0.74,
        rightEyeRotateDeg: -6,
        eyeOpacity: 0.9,
      };
    case "disappointed":
      return {
        headTransform: "translateY(1.8px)",
        headOpacity: 0.9,
        earsTransform: "translateY(1.5px) scaleY(0.96)",
        leftVibrissaRotateDeg: -5,
        rightVibrissaRotateDeg: 5,
        leftEyeScaleX: 0.98,
        leftEyeScaleY: 0.44,
        leftEyeRotateDeg: 8,
        rightEyeScaleX: 0.98,
        rightEyeScaleY: 0.44,
        rightEyeRotateDeg: -8,
        eyeOpacity: 0.86,
      };
    case "concerned":
      return {
        headTransform: "rotate(-3.2deg) translateY(1.4px)",
        headOpacity: 0.94,
        earsTransform: "translateY(1.2px) scaleY(0.97)",
        leftVibrissaRotateDeg: -4,
        rightVibrissaRotateDeg: 4,
        leftEyeScaleX: 1.02,
        leftEyeScaleY: 0.82,
        leftEyeRotateDeg: -10,
        rightEyeScaleX: 1.02,
        rightEyeScaleY: 0.82,
        rightEyeRotateDeg: 10,
        eyeOpacity: 0.92,
      };
    case "playful":
      return {
        headTransform: "rotate(7deg) translateY(-1.0px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.2px) scaleY(1.03)",
        leftVibrissaRotateDeg: 6.5,
        rightVibrissaRotateDeg: -3,
        leftEyeScaleX: 1.08,
        leftEyeScaleY: 0.14,
        leftEyeRotateDeg: -12,
        rightEyeScaleX: 1.14,
        rightEyeScaleY: 1.18,
        rightEyeRotateDeg: 4,
        eyeOpacity: 1,
      };
    case "proud":
      return {
        headTransform: "translateY(-2.4px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.8px) scaleY(1.04)",
        leftVibrissaRotateDeg: 5.5,
        rightVibrissaRotateDeg: -5.5,
        leftEyeScaleX: 1.1,
        leftEyeScaleY: 0.68,
        leftEyeRotateDeg: -8,
        rightEyeScaleX: 1.1,
        rightEyeScaleY: 0.68,
        rightEyeRotateDeg: 8,
        eyeOpacity: 1,
      };
    case "welcoming":
      return {
        headTransform: "rotate(-3.5deg) translateY(-1.2px)",
        headOpacity: 1,
        earsTransform: "translateY(-1.4px) scaleY(1.04)",
        leftVibrissaRotateDeg: 5,
        rightVibrissaRotateDeg: -5,
        leftEyeScaleX: 1.12,
        leftEyeScaleY: 1.16,
        leftEyeRotateDeg: -4,
        rightEyeScaleX: 1.12,
        rightEyeScaleY: 1.16,
        rightEyeRotateDeg: 4,
        eyeOpacity: 1,
      };
    case "sad":
      return {
        headTransform: "translateY(2.4px)",
        headOpacity: 0.88,
        earsTransform: "translateY(1.8px) scaleY(0.95)",
        leftVibrissaRotateDeg: -6.5,
        rightVibrissaRotateDeg: 6.5,
        leftEyeScaleX: 0.96,
        leftEyeScaleY: 0.78,
        leftEyeRotateDeg: -12,
        rightEyeScaleX: 0.96,
        rightEyeScaleY: 0.78,
        rightEyeRotateDeg: 12,
        eyeOpacity: 0.84,
      };
    case "neutral":
    default:
      return {
        headTransform: "translateY(0px)",
        headOpacity: 1,
        earsTransform: "translateY(0px) scaleY(1)",
        leftVibrissaRotateDeg: 0,
        rightVibrissaRotateDeg: 0,
        leftEyeScaleX: 1,
        leftEyeScaleY: 1,
        leftEyeRotateDeg: 0,
        rightEyeScaleX: 1,
        rightEyeScaleY: 1,
        rightEyeRotateDeg: 0,
        eyeOpacity: 1,
      };
  }
}

export function buildEyeTransform(
  scaleX: number,
  scaleY: number,
  rotateDeg: number,
  offset: EyeOffset,
  isBlinking: boolean,
): string {
  const finalScaleY = isBlinking ? 0.1 : scaleY;
  return `translate(${offset.x.toFixed(2)}px, ${offset.y.toFixed(2)}px) rotate(${rotateDeg}deg) scale(${scaleX}, ${finalScaleY})`;
}

export function useNexarionEmotion(store: EmotionStore = sharedNexarionEmotionStore): MascotEmotion {
  return useSyncExternalStore(
    store.subscribe,
    () => store.getState().emotion,
    () => "neutral" as MascotEmotion,
  );
}

// Keep ambient gestures local to the welcome screen. They must never count as
// user activity, postpone sleep, or affect the next assistant message.
const WELCOME_GESTURES = ["happy", "curious", "winking", "bashful"] as const;
const FIRST_GESTURE_DELAY_MS = 7_000;
const GESTURE_HOLD_MS = 2_400;
const GESTURE_REST_MS = 12_000;

function useWelcomeGesture(enabled: boolean) {
  const [gesture, setGesture] = useState<MascotEmotion | null>(null);
  const nextGesture = useRef(0);
  useEffect(() => {
    if (!enabled) {
      setGesture(null);
      return;
    }
    const motion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    let timer: ReturnType<typeof setTimeout>;
    const play = () => {
      setGesture(WELCOME_GESTURES[nextGesture.current]);
      nextGesture.current = (nextGesture.current + 1) % WELCOME_GESTURES.length;
      timer = setTimeout(() => {
        setGesture(null);
        timer = setTimeout(play, GESTURE_REST_MS);
      }, GESTURE_HOLD_MS);
    };
    const sync = () => {
      clearTimeout(timer);
      setGesture(null);
      if (!document.hidden && !motion?.matches) timer = setTimeout(play, FIRST_GESTURE_DELAY_MS);
    };
    sync();
    document.addEventListener("visibilitychange", sync);
    motion?.addEventListener?.("change", sync);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", sync);
      motion?.removeEventListener?.("change", sync);
    };
  }, [enabled]);
  return enabled ? gesture : null;
}

export interface NexarionMascotProps {
  emotion?: MascotEmotion;
  useLiveStore?: boolean;
  welcomeReactions?: boolean;
  store?: EmotionStore;
  size?: number;
  className?: string;
  interactive?: boolean;
  ariaLabel?: string;
  onClick?: (
    e: React.MouseEvent<HTMLSpanElement> | React.KeyboardEvent<HTMLSpanElement>,
  ) => void;
}

export const NexarionMascot: React.FC<NexarionMascotProps> = React.memo(
  ({
    emotion: controlledEmotion,
    useLiveStore = false,
    welcomeReactions = false,
    store = sharedNexarionEmotionStore,
    size,
    className = "",
    interactive = true,
    ariaLabel = "Nexarion",
    onClick,
  }) => {
    const storeEmotion = useNexarionEmotion(store);
    const gesture = useWelcomeGesture(
      welcomeReactions && interactive && useLiveStore && !controlledEmotion && storeEmotion === "neutral",
    );
    const activeEmotion: MascotEmotion =
      controlledEmotion ?? gesture ?? (useLiveStore ? storeEmotion : "neutral");

    const rawClipId = useId();
    const safeClipId = rawClipId.replace(/[^a-zA-Z0-9_-]/g, "");
    const leftClipId = `nx-vib-l-${safeClipId}`;
    const centerClipId = `nx-vib-c-${safeClipId}`;
    const rightClipId = `nx-vib-r-${safeClipId}`;
    const leftEarClipId = `nx-ear-l-${safeClipId}`;
    const centerEarClipId = `nx-ear-c-${safeClipId}`;
    const rightEarClipId = `nx-ear-r-${safeClipId}`;

    const rootRef = useRef<HTMLSpanElement | null>(null);
    const headGroupRef = useRef<SVGGElement | null>(null);
    const earsGroupRef = useRef<SVGGElement | null>(null);
    const leftEarRef = useRef<SVGGElement | null>(null);
    const rightEarRef = useRef<SVGGElement | null>(null);
    const leftVibrissaRef = useRef<SVGGElement | null>(null);
    const rightVibrissaRef = useRef<SVGGElement | null>(null);
    const leftEyeRef = useRef<SVGGElement | null>(null);
    const rightEyeRef = useRef<SVGGElement | null>(null);

    const [animSnapshot, setAnimSnapshot] = useState<MascotAnimationSnapshot>({
      isBlinking: false,
      eyeOffset: { x: 0, y: 0 },
    });
    const [clickPulseActive, setClickPulseActive] = useState(false);
    const [comboActive, setComboActive] = useState(false);
    const [wakingActive, setWakingActive] = useState(false);

    const controllerRef = useRef<AnimationControllerHandle | null>(null);
    const clickPulseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const comboTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const wakingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const scrollGlanceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const prevEmotionRef = useRef<MascotEmotion>(activeEmotion);
    const rapidClickTimesRef = useRef<number[]>([]);
    const gazeResetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const isHoveredRef = useRef(false);
    const composerGazeActiveRef = useRef(false);
    const springStateRef = useRef<EyeHeadTrackingSpringState>(createInitialTrackingSpringState());
    const targetNormRef = useRef<TrackingTargetNorm>({ normX: 0, normY: 0 });
    const trackingActiveRef = useRef(false);
    const trackingEngagedRef = useRef(false);
    const springRafIdRef = useRef<number | null>(null);
    const lastFrameTsRef = useRef<number | null>(null);
    const lastTouchAtRef = useRef<number>(0);
    const prevPointerRef = useRef<{ x: number; y: number; t: number } | null>(null);
    const lastFastTriggerAtRef = useRef<number>(0);
    const hoverHistoryRef = useRef<number[]>([]);

    const latestEmotionRef = useRef<MascotEmotion>(activeEmotion);
    const latestSnapshotRef = useRef<MascotAnimationSnapshot>(animSnapshot);
    latestEmotionRef.current = activeEmotion;
    latestSnapshotRef.current = animSnapshot;

    const applySpringTransformsToDom = useCallback((engaged: boolean) => {
      const emotion = latestEmotionRef.current;
      const snapshot = latestSnapshotRef.current;
      const spec = getEmotionGeometrySpec(emotion);
      const spring = springStateRef.current;
      const canTrack = engaged && emotion !== "sleeping";
      const gaze = canTrack ? computeGazeGeometryFromSpring(spring) : null;

      const effectiveOffset: EyeOffset = gaze
        ? { x: gaze.eyeOffsetX, y: gaze.eyeOffsetY }
        : snapshot.eyeOffset;

      const headTransform = gaze
        ? `${spec.headTransform} rotate(${gaze.headRotateDeg}deg) translate(${gaze.headTranslateX}px, ${gaze.headTranslateY}px)`
        : spec.headTransform;

      const earsTransform = gaze
        ? `${spec.earsTransform} translate(${gaze.earsTranslateX}px, ${gaze.earsTranslateY}px) scaleY(${(1 + gaze.earsScaleYBoost).toFixed(3)})`
        : spec.earsTransform;

      const leftEarTransform = gaze ? `rotate(${gaze.leftEarTiltDeg}deg)` : "rotate(0deg)";
      const rightEarTransform = gaze ? `rotate(${gaze.rightEarTiltDeg}deg)` : "rotate(0deg)";

      const leftVibrissaDeg = spec.leftVibrissaRotateDeg + (gaze ? gaze.leftVibrissaShiftDeg : 0);
      const rightVibrissaDeg = spec.rightVibrissaRotateDeg + (gaze ? gaze.rightVibrissaShiftDeg : 0);

      const leftEyeTransform = buildEyeTransform(
        Number((spec.leftEyeScaleX + (gaze ? gaze.eyeScaleXBoost : 0)).toFixed(3)),
        Number((spec.leftEyeScaleY + (gaze ? gaze.eyeScaleYBoost : 0)).toFixed(3)),
        Number((spec.leftEyeRotateDeg - (gaze ? gaze.eyeTiltDeg : 0)).toFixed(2)),
        effectiveOffset,
        snapshot.isBlinking,
      );
      const rightEyeTransform = buildEyeTransform(
        Number((spec.rightEyeScaleX + (gaze ? gaze.eyeScaleXBoost : 0)).toFixed(3)),
        Number((spec.rightEyeScaleY + (gaze ? gaze.eyeScaleYBoost : 0)).toFixed(3)),
        Number((spec.rightEyeRotateDeg + (gaze ? gaze.eyeTiltDeg : 0)).toFixed(2)),
        effectiveOffset,
        snapshot.isBlinking,
      );

      if (headGroupRef.current) {
        headGroupRef.current.style.transform = headTransform;
        headGroupRef.current.classList.toggle("nx-mascot-head--tracking", Boolean(canTrack));
      }
      if (earsGroupRef.current) {
        earsGroupRef.current.style.transform = earsTransform;
        earsGroupRef.current.classList.toggle("nx-mascot-ears--tracking", Boolean(canTrack));
      }
      if (leftEarRef.current) {
        leftEarRef.current.style.transform = leftEarTransform;
        leftEarRef.current.classList.toggle("nx-mascot-ear--tracking", Boolean(canTrack));
      }
      if (rightEarRef.current) {
        rightEarRef.current.style.transform = rightEarTransform;
        rightEarRef.current.classList.toggle("nx-mascot-ear--tracking", Boolean(canTrack));
      }
      if (leftVibrissaRef.current) {
        leftVibrissaRef.current.style.transform = `rotate(${leftVibrissaDeg.toFixed(2)}deg)`;
        leftVibrissaRef.current.classList.toggle("nx-mascot-vibrissa--tracking", Boolean(canTrack));
      }
      if (rightVibrissaRef.current) {
        rightVibrissaRef.current.style.transform = `rotate(${rightVibrissaDeg.toFixed(2)}deg)`;
        rightVibrissaRef.current.classList.toggle("nx-mascot-vibrissa--tracking", Boolean(canTrack));
      }
      if (leftEyeRef.current) {
        leftEyeRef.current.style.transform = leftEyeTransform;
        leftEyeRef.current.classList.toggle(
          "nx-mascot-eye--tracking",
          Boolean(canTrack && !snapshot.isBlinking),
        );
      }
      if (rightEyeRef.current) {
        rightEyeRef.current.style.transform = rightEyeTransform;
        rightEyeRef.current.classList.toggle(
          "nx-mascot-eye--tracking",
          Boolean(canTrack && !snapshot.isBlinking),
        );
      }
      if (rootRef.current) {
        rootRef.current.dataset.tracking = canTrack ? "true" : "false";
        rootRef.current.dataset.gazeVertical = gaze ? gaze.gazeVertical : "center";
      }
    }, []);

    const ensureSpringLoop = useCallback(() => {
      if (
        springRafIdRef.current !== null ||
        typeof requestAnimationFrame !== "function"
      ) {
        return;
      }

      lastFrameTsRef.current = null;
      const tick = (nowMs: number) => {
        const prevTs = lastFrameTsRef.current ?? nowMs - 16.67;
        lastFrameTsRef.current = nowMs;
        const dtSec = Math.max(0.004, (nowMs - prevTs) / 1000);

        const active =
          trackingActiveRef.current &&
          latestEmotionRef.current !== "sleeping" &&
          !prefersReducedMotion();

        const { state: nextSpring, isSettled } = stepEyeHeadTrackingSpring(
          springStateRef.current,
          targetNormRef.current,
          active,
          dtSec,
        );
        springStateRef.current = nextSpring;

        const engaged = active || !isSettled;
        trackingEngagedRef.current = engaged;
        applySpringTransformsToDom(engaged);

        if (isSettled) {
          springRafIdRef.current = null;
          lastFrameTsRef.current = null;
          if (!active) {
            trackingEngagedRef.current = false;
            applySpringTransformsToDom(false);
          }
          return;
        }

        springRafIdRef.current = requestAnimationFrame(tick);
      };

      springRafIdRef.current = requestAnimationFrame(tick);
    }, [applySpringTransformsToDom]);

    const beginTrackingRetreat = useCallback(() => {
      trackingActiveRef.current = false;
      targetNormRef.current = { normX: 0, normY: 0 };
      if (gazeResetTimerRef.current !== null) {
        clearTimeout(gazeResetTimerRef.current);
        gazeResetTimerRef.current = null;
      }
      if (prefersReducedMotion()) {
        springStateRef.current = createInitialTrackingSpringState();
        trackingEngagedRef.current = false;
        applySpringTransformsToDom(false);
        return;
      }
      trackingEngagedRef.current = true;
      ensureSpringLoop();
    }, [applySpringTransformsToDom, ensureSpringLoop]);

    useIsomorphicLayoutEffect(() => {
      applySpringTransformsToDom(trackingEngagedRef.current);
    }, [activeEmotion, animSnapshot, applySpringTransformsToDom]);

    useEffect(() => {
      if (!interactive) {
        setAnimSnapshot({ isBlinking: false, eyeOffset: { x: 0, y: 0 } });
        return;
      }

      const controller = createMascotAnimationController(
        (snapshot) => {
          setAnimSnapshot(snapshot);
        },
        { initialEmotion: activeEmotion },
      );
      controllerRef.current = controller;

      const handleDocVisibility = () => {
        if (typeof document !== "undefined") {
          if (document.hidden) {
            beginTrackingRetreat();
          } else if (useLiveStore && store.getState().isSleeping) {
            store.dispatch({ type: "USER_RETURNED" });
          }
        }
      };

      const handleTouchStart = () => {
        lastTouchAtRef.current = Date.now();
        beginTrackingRetreat();
      };

      const updateTargetFromClientCoords = (clientX: number, clientY: number) => {
        const el = rootRef.current;
        if (!el) return;
        const rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;

        const centerX = rect.left + rect.width / 2;
        const centerY = rect.top + rect.height / 2;
        targetNormRef.current = computeCursorTargetWithDeadzone(
          clientX - centerX,
          clientY - centerY,
          isHoveredRef.current ? Math.max(80, rect.width * 1.4) : 240,
          isHoveredRef.current ? 4 : 12,
        );
        trackingActiveRef.current = true;
        trackingEngagedRef.current = true;
        ensureSpringLoop();
      };

      const handleGlobalPointerMove = (e: PointerEvent) => {
        if (!useLiveStore || e.pointerType === "touch" || prefersReducedMotion()) return;
        if (Date.now() - lastTouchAtRef.current < 700) return;
        if (typeof document !== "undefined" && document.hidden) return;

        const st = store.getState();
        if (!st.isSleeping && Date.now() - st.lastInteractionAt >= 3000) {
          store.dispatch({ type: "USER_INTERACTION" });
        }

        composerGazeActiveRef.current = false;
        updateTargetFromClientCoords(e.clientX, e.clientY);

        if (gazeResetTimerRef.current !== null) {
          clearTimeout(gazeResetTimerRef.current);
        }
        gazeResetTimerRef.current = setTimeout(() => {
          gazeResetTimerRef.current = null;
          if (!isHoveredRef.current) {
            beginTrackingRetreat();
          }
        }, welcomeReactions ? 5_000 : 18_000);
      };

      const handleDocMouseLeave = () => {
        if (!isHoveredRef.current) {
          beginTrackingRetreat();
        }
      };

      if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
        document.addEventListener("visibilitychange", handleDocVisibility);
        document.addEventListener("touchstart", handleTouchStart, { passive: true });
        if (useLiveStore) {
          document.addEventListener("mouseleave", handleDocMouseLeave);
        }
      }
      if (useLiveStore && typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("pointermove", handleGlobalPointerMove, { passive: true });
        window.addEventListener("blur", handleDocMouseLeave);
      }

      const handleScrollGlance = (evt: Event) => {
        if (!useLiveStore || prefersReducedMotion() || isHoveredRef.current) return;
        if (latestEmotionRef.current === "sleeping") return;
        const customEvt = evt as CustomEvent<{ normY?: number }>;
        const rawNormY = typeof customEvt.detail?.normY === "number" ? customEvt.detail.normY : 0;
        const nudgedY = clamp(rawNormY, -0.35, 0.35);
        if (Math.abs(nudgedY) < 0.05) return;

        targetNormRef.current = { normX: 0, normY: nudgedY };
        trackingActiveRef.current = true;
        trackingEngagedRef.current = true;
        ensureSpringLoop();

        if (scrollGlanceTimerRef.current !== null) {
          clearTimeout(scrollGlanceTimerRef.current);
        }
        scrollGlanceTimerRef.current = setTimeout(() => {
          scrollGlanceTimerRef.current = null;
          if (!isHoveredRef.current && !composerGazeActiveRef.current) {
            beginTrackingRetreat();
          }
        }, 420);
      };

      if (useLiveStore && typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("nexarion:scroll-glance", handleScrollGlance as EventListener);
      }

      if (useLiveStore && !store.getState().isSleeping) {
        store.dispatch({ type: "USER_INTERACTION" });
      }

      let prevTypingState = useLiveStore ? store.getState().isTyping : false;
      const unsubscribeStore = useLiveStore
        ? store.subscribe(() => {
            if (prefersReducedMotion()) return;
            const nextTyping = store.getState().isTyping;
            if (nextTyping !== prevTypingState) {
              prevTypingState = nextTyping;
              if (nextTyping && !isHoveredRef.current) {
                composerGazeActiveRef.current = true;
                targetNormRef.current = { normX: 0, normY: 0.48 };
                trackingActiveRef.current = true;
                trackingEngagedRef.current = true;
                ensureSpringLoop();
              } else if (!nextTyping && composerGazeActiveRef.current) {
                composerGazeActiveRef.current = false;
                beginTrackingRetreat();
              }
            }
          })
        : null;

      return () => {
        unsubscribeStore?.();
        if (springRafIdRef.current !== null && typeof cancelAnimationFrame === "function") {
          cancelAnimationFrame(springRafIdRef.current);
          springRafIdRef.current = null;
        }
        if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
          document.removeEventListener("visibilitychange", handleDocVisibility);
          document.removeEventListener("touchstart", handleTouchStart);
          document.removeEventListener("mouseleave", handleDocMouseLeave);
        }
        if (typeof window !== "undefined" && typeof window.removeEventListener === "function") {
          window.removeEventListener("pointermove", handleGlobalPointerMove);
          window.removeEventListener("blur", handleDocMouseLeave);
          window.removeEventListener("nexarion:scroll-glance", handleScrollGlance as EventListener);
        }
        if (clickPulseTimerRef.current !== null) {
          clearTimeout(clickPulseTimerRef.current);
          clickPulseTimerRef.current = null;
        }
        if (comboTimerRef.current !== null) {
          clearTimeout(comboTimerRef.current);
          comboTimerRef.current = null;
        }
        if (wakingTimerRef.current !== null) {
          clearTimeout(wakingTimerRef.current);
          wakingTimerRef.current = null;
        }
        if (scrollGlanceTimerRef.current !== null) {
          clearTimeout(scrollGlanceTimerRef.current);
          scrollGlanceTimerRef.current = null;
        }
        if (gazeResetTimerRef.current !== null) {
          clearTimeout(gazeResetTimerRef.current);
          gazeResetTimerRef.current = null;
        }
        controller.destroy();
        controllerRef.current = null;
      };
    }, [applySpringTransformsToDom, beginTrackingRetreat, ensureSpringLoop, interactive, store, useLiveStore, welcomeReactions]);

    useEffect(() => {
      const prevEmotion = prevEmotionRef.current;
      prevEmotionRef.current = activeEmotion;
      controllerRef.current?.setEmotion(activeEmotion);
      if (prevEmotion === "sleeping" && activeEmotion !== "sleeping" && !prefersReducedMotion()) {
        if (wakingTimerRef.current !== null) {
          clearTimeout(wakingTimerRef.current);
        }
        setWakingActive(true);
        wakingTimerRef.current = setTimeout(() => {
          wakingTimerRef.current = null;
          setWakingActive(false);
        }, 480);
      }
      if (
        (activeEmotion === "exploring" ||
          activeEmotion === "determined" ||
          activeEmotion === "thinking" ||
          activeEmotion === "focused" ||
          activeEmotion === "attentive" ||
          activeEmotion === "investigating") &&
        !isHoveredRef.current &&
        trackingActiveRef.current
      ) {
        beginTrackingRetreat();
      }
    }, [activeEmotion, beginTrackingRetreat]);

    const handlePointerEnter = useCallback(
      (e: React.PointerEvent<HTMLSpanElement>) => {
        if (!interactive || e.pointerType === "touch") return;
        if (Date.now() - lastTouchAtRef.current < 700) return;
        isHoveredRef.current = true;
        const now = Date.now();
        hoverHistoryRef.current = [
          ...hoverHistoryRef.current.filter((t) => now - t < REPEATED_HOVER_WINDOW_MS),
          now,
        ];
        prevPointerRef.current = { x: e.clientX, y: e.clientY, t: now };

        if (useLiveStore) {
          if (hoverHistoryRef.current.length >= REPEATED_HOVER_THRESHOLD) {
            hoverHistoryRef.current = [];
            store.dispatch({ type: "HOVER_REPEATED" });
          } else {
            store.dispatch({ type: "HOVER_ENTER" });
          }
        }
      },
      [interactive, store, useLiveStore],
    );

    const handlePointerMove = useCallback(
      (e: React.PointerEvent<HTMLSpanElement>) => {
        if (!interactive || e.pointerType === "touch" || prefersReducedMotion()) return;
        if (Date.now() - lastTouchAtRef.current < 700) return;
        const now = Date.now();
        const curr = { x: e.clientX, y: e.clientY, t: now };
        if (prevPointerRef.current && useLiveStore) {
          const speed = computePointerSpeedPxPerMs(prevPointerRef.current, curr);
          if (
            speed >= FAST_CURSOR_SPEED_THRESHOLD &&
            now - lastFastTriggerAtRef.current >= FAST_CURSOR_COOLDOWN_MS
          ) {
            lastFastTriggerAtRef.current = now;
            store.dispatch({ type: "HOVER_FAST_MOVE" });
          }
        }
        prevPointerRef.current = curr;

        if (!useLiveStore) {
          const el = rootRef.current;
          if (!el) return;
          const rect = el.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) return;
          const centerX = rect.left + rect.width / 2;
          const centerY = rect.top + rect.height / 2;
          targetNormRef.current = computeCursorTargetWithDeadzone(
            e.clientX - centerX,
            e.clientY - centerY,
            Math.max(80, rect.width * 1.4),
            4,
          );
          trackingActiveRef.current = true;
          trackingEngagedRef.current = true;
          ensureSpringLoop();
        }
      },
      [ensureSpringLoop, interactive, store, useLiveStore],
    );

    const handlePointerLeave = useCallback(() => {
      if (!interactive) return;
      isHoveredRef.current = false;
      prevPointerRef.current = null;
      if (!useLiveStore) {
        beginTrackingRetreat();
      } else {
        store.dispatch({ type: "HOVER_LEAVE" });
      }
    }, [beginTrackingRetreat, interactive, store, useLiveStore]);

    const triggerClickAction = useCallback(
      (
        e: React.MouseEvent<HTMLSpanElement> | React.KeyboardEvent<HTMLSpanElement>,
      ) => {
        if (!interactive) return;
        if (clickPulseTimerRef.current !== null) {
          clearTimeout(clickPulseTimerRef.current);
          clickPulseTimerRef.current = null;
        }
        // Reset and replay subtle click acknowledgment motion
        setClickPulseActive(false);
        if (typeof requestAnimationFrame === "function") {
          requestAnimationFrame(() => {
            setClickPulseActive(true);
          });
        } else {
          setClickPulseActive(true);
        }
        clickPulseTimerRef.current = setTimeout(() => {
          clickPulseTimerRef.current = null;
          setClickPulseActive(false);
        }, 440);

        const now = Date.now();
        rapidClickTimesRef.current = [
          ...rapidClickTimesRef.current.filter((t) => now - t <= 2200),
          now,
        ];
        if (rapidClickTimesRef.current.length >= 5) {
          rapidClickTimesRef.current = [];
          if (comboTimerRef.current !== null) {
            clearTimeout(comboTimerRef.current);
          }
          setComboActive(true);
          comboTimerRef.current = setTimeout(() => {
            comboTimerRef.current = null;
            setComboActive(false);
          }, 1150);
        }

        controllerRef.current?.triggerBlinkNow();
        if (useLiveStore) {
          store.dispatch({ type: "MASCOT_CLICK" });
        }
        onClick?.(e);
      },
      [interactive, onClick, store, useLiveStore],
    );

    const handleKeyDown = useCallback(
      (e: React.KeyboardEvent<HTMLSpanElement>) => {
        if (!interactive) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          triggerClickAction(e);
        }
      },
      [interactive, triggerClickAction],
    );

    const spec = getEmotionGeometrySpec(activeEmotion);
    const isTrackingPointer = trackingEngagedRef.current && activeEmotion !== "sleeping";
    const gazeOffsets = isTrackingPointer
      ? computeGazeGeometryFromSpring(springStateRef.current)
      : null;

    const effectiveOffset: EyeOffset = gazeOffsets
      ? { x: gazeOffsets.eyeOffsetX, y: gazeOffsets.eyeOffsetY }
      : animSnapshot.eyeOffset;

    const gazeVertical: "up" | "down" | "center" = gazeOffsets ? gazeOffsets.gazeVertical : "center";

    const headPointerTilt = gazeOffsets
      ? ` rotate(${gazeOffsets.headRotateDeg}deg) translate(${gazeOffsets.headTranslateX}px, ${gazeOffsets.headTranslateY}px)`
      : "";

    const earsPointerFollow = gazeOffsets
      ? ` translate(${gazeOffsets.earsTranslateX}px, ${gazeOffsets.earsTranslateY}px) scaleY(${(1 + gazeOffsets.earsScaleYBoost).toFixed(3)})`
      : "";

    const leftEarTiltTransform = gazeOffsets ? `rotate(${gazeOffsets.leftEarTiltDeg}deg)` : "rotate(0deg)";
    const rightEarTiltTransform = gazeOffsets ? `rotate(${gazeOffsets.rightEarTiltDeg}deg)` : "rotate(0deg)";

    const leftVibrissaRotate =
      spec.leftVibrissaRotateDeg + (gazeOffsets ? gazeOffsets.leftVibrissaShiftDeg : 0);
    const rightVibrissaRotate =
      spec.rightVibrissaRotateDeg + (gazeOffsets ? gazeOffsets.rightVibrissaShiftDeg : 0);

    const leftEyeTransform = buildEyeTransform(
      Number((spec.leftEyeScaleX + (gazeOffsets ? gazeOffsets.eyeScaleXBoost : 0)).toFixed(3)),
      Number((spec.leftEyeScaleY + (gazeOffsets ? gazeOffsets.eyeScaleYBoost : 0)).toFixed(3)),
      Number((spec.leftEyeRotateDeg - (gazeOffsets ? gazeOffsets.eyeTiltDeg : 0)).toFixed(2)),
      effectiveOffset,
      animSnapshot.isBlinking,
    );
    const rightEyeTransform = buildEyeTransform(
      Number((spec.rightEyeScaleX + (gazeOffsets ? gazeOffsets.eyeScaleXBoost : 0)).toFixed(3)),
      Number((spec.rightEyeScaleY + (gazeOffsets ? gazeOffsets.eyeScaleYBoost : 0)).toFixed(3)),
      Number((spec.rightEyeRotateDeg + (gazeOffsets ? gazeOffsets.eyeTiltDeg : 0)).toFixed(2)),
      effectiveOffset,
      animSnapshot.isBlinking,
    );

    const headClassName = isTrackingPointer
      ? "nx-mascot-head nx-mascot-head--tracking"
      : "nx-mascot-head";

    const earsClassName = isTrackingPointer
      ? "nx-mascot-ears nx-mascot-ears--tracking"
      : "nx-mascot-ears";

    const earClassName = isTrackingPointer
      ? "nx-mascot-ear nx-mascot-ear--tracking"
      : "nx-mascot-ear";

    const vibrissaClassName = isTrackingPointer
      ? "nx-mascot-vibrissa nx-mascot-vibrissa--tracking"
      : "nx-mascot-vibrissa";

    const eyeClassName = animSnapshot.isBlinking
      ? "nx-mascot-eye nx-mascot-eye--blinking"
      : isTrackingPointer
      ? "nx-mascot-eye nx-mascot-eye--tracking"
      : "nx-mascot-eye";

    const isClickable = interactive && (useLiveStore || Boolean(onClick));

    return (
      <span
        ref={rootRef}
        data-testid="nexarion-mascot"
        data-emotion={activeEmotion}
        data-welcome={welcomeReactions || undefined}
        data-welcome-gesture={gesture ?? undefined}
        data-interactive={interactive ? "true" : "false"}
        data-blinking={animSnapshot.isBlinking ? "true" : "false"}
        data-tracking={isTrackingPointer ? "true" : "false"}
        data-gaze-vertical={gazeVertical}
        data-combo={comboActive ? "true" : "false"}
        data-waking={wakingActive ? "true" : "false"}
        onPointerEnter={handlePointerEnter}
        onPointerMove={handlePointerMove}
        onPointerLeave={handlePointerLeave}
        onClick={isClickable ? triggerClickAction : undefined}
        onKeyDown={isClickable ? handleKeyDown : undefined}
        tabIndex={isClickable ? 0 : undefined}
        role={isClickable ? "button" : "img"}
        aria-label={`${ariaLabel} (${MASCOT_EMOTION_LABELS[activeEmotion]})`}
        title={`${ariaLabel} • ${MASCOT_EMOTION_LABELS[activeEmotion]}${isClickable ? " · Tap to play" : ""}`}
        style={{
          ...(size ? { width: size, height: size } : undefined),
          background: "transparent",
        }}
        className={`nx-mascot-root ${isClickable ? "nx-mascot-root--clickable" : ""} ${className}`.trim()}
      >
        <span
          className={`nx-mascot-motion-shell ${
            clickPulseActive ? "nx-mascot-motion-shell--clicked" : ""
          }`.trim()}
        >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 100 100"
          fill="none"
          aria-hidden="true"
          className="nx-mascot-svg"
          style={{ background: "transparent" }}
        >
          <defs>
            <clipPath id={leftClipId}>
              <rect x="0" y="0" width="29.6" height="100" />
            </clipPath>
            <clipPath id={centerClipId}>
              <rect x="29.2" y="0" width="41.6" height="100" />
            </clipPath>
            <clipPath id={rightClipId}>
              <rect x="70.4" y="0" width="29.6" height="100" />
            </clipPath>
            <clipPath id={leftEarClipId}>
              <rect x="0" y="0" width="41.0" height="100" />
            </clipPath>
            <clipPath id={centerEarClipId}>
              <rect x="40.6" y="0" width="18.8" height="100" />
            </clipPath>
            <clipPath id={rightEarClipId}>
              <rect x="59.0" y="0" width="41.0" height="100" />
            </clipPath>
          </defs>
          <g transform="translate(50 50)">
            <g
              ref={headGroupRef}
              data-mascot-head="true"
              className={headClassName}
              style={{
                transform: `${spec.headTransform}${headPointerTilt}`,
                opacity: spec.headOpacity,
              }}
            >
              <g transform="translate(-50 -50)">
                {/* Independent Ears & Brow Layer */}
                <g transform="translate(50 32)">
                  <g
                    ref={earsGroupRef}
                    data-mascot-ears="true"
                    className={earsClassName}
                    style={{ transform: `${spec.earsTransform}${earsPointerFollow}` }}
                  >
                    <g transform="translate(-50 -32)">
                      {/* Center Brow Bridge */}
                      <path
                        d={NEXARION_EARS_PATH}
                        fill="currentColor"
                        clipPath={`url(#${centerEarClipId})`}
                      />

                      {/* Independent Left Ear */}
                      <g transform={`translate(${LEFT_EAR_PIVOT.x} ${LEFT_EAR_PIVOT.y})`}>
                        <g
                          ref={leftEarRef}
                          data-mascot-ear="left"
                          className={earClassName}
                          style={{ transform: leftEarTiltTransform }}
                        >
                          <g className="nx-mascot-ear-anim--left">
                            <g transform={`translate(${-LEFT_EAR_PIVOT.x} ${-LEFT_EAR_PIVOT.y})`}>
                              <path
                                d={NEXARION_EARS_PATH}
                                fill="currentColor"
                                clipPath={`url(#${leftEarClipId})`}
                              />
                            </g>
                          </g>
                        </g>
                      </g>

                      {/* Independent Right Ear */}
                      <g transform={`translate(${RIGHT_EAR_PIVOT.x} ${RIGHT_EAR_PIVOT.y})`}>
                        <g
                          ref={rightEarRef}
                          data-mascot-ear="right"
                          className={earClassName}
                          style={{ transform: rightEarTiltTransform }}
                        >
                          <g className="nx-mascot-ear-anim--right">
                            <g transform={`translate(${-RIGHT_EAR_PIVOT.x} ${-RIGHT_EAR_PIVOT.y})`}>
                              <path
                                d={NEXARION_EARS_PATH}
                                fill="currentColor"
                                clipPath={`url(#${rightEarClipId})`}
                              />
                            </g>
                          </g>
                        </g>
                      </g>
                    </g>
                  </g>
                </g>

                {/* Center Muzzle & Jawline (Curious Sniff / Breath Micro-Motion) */}
                <g data-mascot-muzzle="true" className="nx-mascot-muzzle">
                  <path
                    d={NEXARION_CHEEKS_PATH}
                    fill="currentColor"
                    clipPath={`url(#${centerClipId})`}
                  />
                </g>

                {/* Independent Left Vibrissae / Whiskers Layer */}
                <g transform={`translate(${LEFT_VIBRISSA_PIVOT.x} ${LEFT_VIBRISSA_PIVOT.y})`}>
                  <g
                    ref={leftVibrissaRef}
                    data-mascot-vibrissa="left"
                    className={vibrissaClassName}
                    style={{ transform: `rotate(${leftVibrissaRotate.toFixed(2)}deg)` }}
                  >
                    <g className="nx-mascot-vibrissa-anim--left">
                      <g transform={`translate(${-LEFT_VIBRISSA_PIVOT.x} ${-LEFT_VIBRISSA_PIVOT.y})`}>
                        <path
                          d={NEXARION_CHEEKS_PATH}
                          fill="currentColor"
                          clipPath={`url(#${leftClipId})`}
                        />
                      </g>
                    </g>
                  </g>
                </g>

                {/* Independent Right Vibrissae / Whiskers Layer */}
                <g transform={`translate(${RIGHT_VIBRISSA_PIVOT.x} ${RIGHT_VIBRISSA_PIVOT.y})`}>
                  <g
                    ref={rightVibrissaRef}
                    data-mascot-vibrissa="right"
                    className={vibrissaClassName}
                    style={{ transform: `rotate(${rightVibrissaRotate.toFixed(2)}deg)` }}
                  >
                    <g className="nx-mascot-vibrissa-anim--right">
                      <g transform={`translate(${-RIGHT_VIBRISSA_PIVOT.x} ${-RIGHT_VIBRISSA_PIVOT.y})`}>
                        <path
                          d={NEXARION_CHEEKS_PATH}
                          fill="currentColor"
                          clipPath={`url(#${rightClipId})`}
                        />
                      </g>
                    </g>
                  </g>
                </g>

                {activeEmotion === "bashful" && !gesture && (
                  <g data-mascot-cue="blush" className="nx-fox-blush" aria-hidden="true"
                    stroke="currentColor" strokeWidth="2.8" strokeLinecap="round">
                    <path d="M26 69l-2 4m7-3-2 4m7-2-2 4M75 69l-2 4m-3-3-2 4m-3-2-2 4" />
                  </g>
                )}
                {/* Independent Left Eye Layer */}
                <g transform={`translate(${LEFT_EYE_CENTER.x} ${LEFT_EYE_CENTER.y})`}>
                  <g
                    ref={leftEyeRef}
                    data-mascot-eye="left"
                    className={eyeClassName}
                    style={{
                      transform: leftEyeTransform,
                      opacity: spec.eyeOpacity,
                    }}
                  >
                    <g className="nx-mascot-eye-anim">
                      <g transform={`translate(${-LEFT_EYE_CENTER.x} ${-LEFT_EYE_CENTER.y})`}>
                        <path d={NEXARION_LEFT_EYE_PATH} fill="currentColor" />
                      </g>
                    </g>
                  </g>
                </g>

                {/* Independent Right Eye Layer */}
                <g transform={`translate(${RIGHT_EYE_CENTER.x} ${RIGHT_EYE_CENTER.y})`}>
                  <g
                    ref={rightEyeRef}
                    data-mascot-eye="right"
                    className={eyeClassName}
                    style={{
                      transform: rightEyeTransform,
                      opacity: spec.eyeOpacity,
                    }}
                  >
                    <g className="nx-mascot-eye-anim">
                      <g transform={`translate(${-RIGHT_EYE_CENTER.x} ${-RIGHT_EYE_CENTER.y})`}>
                        <path d={NEXARION_RIGHT_EYE_PATH} fill="currentColor" />
                      </g>
                    </g>
                  </g>
                </g>
              </g>
            </g>
          </g>
          {activeEmotion === "exploring" && (
            <g data-mascot-cue="search" className="nx-fox-search" aria-hidden="true"
              stroke="currentColor" strokeWidth="3.5" strokeLinecap="round">
              <circle cx="48" cy="9" r="7" />
              <path d="m53 14 6 6" />
            </g>
          )}
          {activeEmotion === "determined" && (
            <g data-mascot-cue="resolve" className="nx-fox-resolve" aria-hidden="true"
              stroke="currentColor" strokeWidth="3.5" strokeLinecap="round">
              <path d="m3 33 5 5M1 45h6m90-12-5 5m7 7h-6" />
            </g>
          )}
          {activeEmotion === "grateful" && (
            <path data-mascot-cue="heart" className="nx-fox-heart" aria-hidden="true"
              fill="currentColor" d="M50 20 41 11C34 3 45-4 50 4 55-4 66 3 59 11Z" />
          )}
          {(activeEmotion === "inspired" || (activeEmotion === "winking" && !gesture)) && (
            <g data-mascot-cue="sparkle" fill="currentColor" aria-hidden="true">
              <path className="nx-fox-star" d="M91 16Q92 27 101 28 92 29 91 40 90 29 81 28 90 27 91 16Z" />
              {activeEmotion === "inspired" && (
                <path className="nx-fox-star nx-fox-star--small" d="M8 33Q9 41 15 42 9 43 8 51 7 43 1 42 7 41 8 33Z" />
              )}
            </g>
          )}
          {(activeEmotion === "thinking" ||
            activeEmotion === "focused" ||
            activeEmotion === "attentive" ||
            activeEmotion === "investigating") && (
            <g
              data-mascot-thinking="true"
              className="nx-mascot-thinking-trail"
              aria-hidden="true"
            >
              <circle
                cx="79"
                cy="24"
                r="2.3"
                fill="currentColor"
                className="nx-mascot-thought-dot nx-mascot-thought-dot--1"
              />
              <circle
                cx="85"
                cy="15"
                r="3.1"
                fill="currentColor"
                className="nx-mascot-thought-dot nx-mascot-thought-dot--2"
              />
              <circle
                cx="92"
                cy="5"
                r="4.0"
                fill="currentColor"
                className="nx-mascot-thought-dot nx-mascot-thought-dot--3"
              />
            </g>
          )}
          {activeEmotion === "concerned" && (
            <g data-mascot-cue="alert" className="nx-mascot-cue" aria-hidden="true">
              <text
                x="84"
                y="22"
                fill="currentColor"
                fontSize="18"
                fontWeight="800"
                className="nx-mascot-cue-glyph nx-mascot-cue-glyph--alert"
              >
                !
              </text>
            </g>
          )}
          {activeEmotion === "dubious" && (
            <g data-mascot-cue="question" className="nx-mascot-cue" aria-hidden="true">
              <text
                x="84"
                y="22"
                fill="currentColor"
                fontSize="17"
                fontWeight="700"
                className="nx-mascot-cue-glyph nx-mascot-cue-glyph--question"
              >
                ?
              </text>
            </g>
          )}
          {(activeEmotion === "relieved" || activeEmotion === "proud") && (
            <g data-mascot-cue="check" className="nx-mascot-cue" aria-hidden="true">
              <path
                d="M 79 16 L 84 21 L 94 9"
                stroke="currentColor"
                strokeWidth="2.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                fill="none"
                className="nx-mascot-cue-glyph nx-mascot-cue-glyph--check"
              />
            </g>
          )}
          {activeEmotion === "sleeping" && (
            <g data-mascot-zzz="true" className="nx-mascot-zzz" aria-hidden="true">
              <text
                x="78"
                y="24"
                fill="currentColor"
                fontSize="9.5"
                fontWeight="700"
                className="nx-mascot-z nx-mascot-z--1"
              >
                z
              </text>
              <text
                x="80"
                y="22"
                fill="currentColor"
                fontSize="11.5"
                fontWeight="700"
                className="nx-mascot-z nx-mascot-z--2"
              >
                z
              </text>
              <text
                x="82"
                y="20"
                fill="currentColor"
                fontSize="13.5"
                fontWeight="700"
                className="nx-mascot-z nx-mascot-z--3"
              >
                z
              </text>
              <text
                x="84"
                y="18"
                fill="currentColor"
                fontSize="15.5"
                fontWeight="700"
                className="nx-mascot-z nx-mascot-z--4"
              >
                Z
              </text>
            </g>
          )}
        </svg>
        </span>
      </span>
    );
  },
);

NexarionMascot.displayName = "NexarionMascot";
