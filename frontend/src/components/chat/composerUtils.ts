export interface ViewportBounds {
  viewportWidth: number;
  viewportHeight: number;
}

export interface TextareaHeightBounds {
  minHeight: number;
  maxHeight: number;
  isMobile: boolean;
}

export interface TextareaMetrics {
  heightPx: number;
  overflowY: "auto" | "hidden";
  isOverflowing: boolean;
  minHeight: number;
  maxHeight: number;
}

export function getCurrentViewportBounds(): ViewportBounds {
  if (typeof window === "undefined") {
    return { viewportWidth: 1280, viewportHeight: 800 };
  }
  return {
    viewportWidth: window.innerWidth || 1280,
    viewportHeight: window.visualViewport?.height || window.innerHeight || 800,
  };
}

export function getComposerHeightBounds(bounds: ViewportBounds): TextareaHeightBounds {
  const isMobile = bounds.viewportWidth < 640;
  if (isMobile) {
    const mobileCap = Math.floor(bounds.viewportHeight * 0.28);
    return {
      isMobile: true,
      minHeight: 44,
      maxHeight: Math.max(96, Math.min(180, mobileCap)),
    };
  }
  const desktopCap = Math.floor(bounds.viewportHeight * 0.32);
  return {
    isMobile: false,
    minHeight: 48,
    maxHeight: Math.max(140, Math.min(220, desktopCap)),
  };
}

export function computeNextTextareaMetrics(params: {
  scrollHeight: number;
  rawValue: string;
  viewportWidth: number;
  viewportHeight: number;
}): TextareaMetrics {
  const { minHeight, maxHeight } = getComposerHeightBounds({
    viewportWidth: params.viewportWidth,
    viewportHeight: params.viewportHeight,
  });

  if (!params.rawValue || (!params.rawValue.includes("\n") && !params.rawValue.trim())) {
    return {
      heightPx: minHeight,
      overflowY: "hidden",
      isOverflowing: false,
      minHeight,
      maxHeight,
    };
  }

  const measured = Math.max(params.scrollHeight, minHeight);
  const clamped = Math.min(measured, maxHeight);
  const isOverflowing = measured > maxHeight;

  return {
    heightPx: clamped,
    overflowY: isOverflowing ? "auto" : "hidden",
    isOverflowing,
    minHeight,
    maxHeight,
  };
}

export function resizeTextareaElement(
  textarea: HTMLTextAreaElement | null,
  rawValue: string,
  viewport: ViewportBounds = getCurrentViewportBounds(),
  overrideBounds?: { minHeight: number; maxHeight: number }
): TextareaMetrics {
  const bounds = overrideBounds || getComposerHeightBounds(viewport);

  if (!textarea) {
    return {
      heightPx: bounds.minHeight,
      overflowY: "hidden",
      isOverflowing: false,
      minHeight: bounds.minHeight,
      maxHeight: bounds.maxHeight,
    };
  }

  if (!rawValue || (!rawValue.includes("\n") && !rawValue.trim())) {
    textarea.style.minHeight = `${bounds.minHeight}px`;
    textarea.style.maxHeight = `${bounds.maxHeight}px`;
    textarea.style.height = `${bounds.minHeight}px`;
    textarea.style.overflowY = "hidden";
    if (typeof textarea.scrollTop === "number" && textarea.scrollTop !== 0) {
      textarea.scrollTop = 0;
    }
    return {
      heightPx: bounds.minHeight,
      overflowY: "hidden",
      isOverflowing: false,
      minHeight: bounds.minHeight,
      maxHeight: bounds.maxHeight,
    };
  }

  // Collapse to "auto" to read exact content scrollHeight without clipping
  textarea.style.minHeight = `${bounds.minHeight}px`;
  textarea.style.maxHeight = `${bounds.maxHeight}px`;
  textarea.style.height = "auto";
  const measured = Math.max(textarea.scrollHeight, bounds.minHeight);
  const nextHeight = Math.min(measured, bounds.maxHeight);
  const isOverflowing = measured > bounds.maxHeight;

  textarea.style.height = `${nextHeight}px`;
  textarea.style.overflowY = isOverflowing ? "auto" : "hidden";
  if (!isOverflowing && typeof textarea.scrollTop === "number" && textarea.scrollTop !== 0) {
    textarea.scrollTop = 0;
  }

  return {
    heightPx: nextHeight,
    overflowY: isOverflowing ? "auto" : "hidden",
    isOverflowing,
    minHeight: bounds.minHeight,
    maxHeight: bounds.maxHeight,
  };
}
