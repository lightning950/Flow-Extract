export const LEFT_DEFAULT_PX = 320;
export const LEFT_MIN_PX = 240;
export const LEFT_MAX_PX = 480;

export const RIGHT_DEFAULT_PX = 400;
export const RIGHT_MIN_PX = 320;
export const RIGHT_MAX_PX = 640;

export const RAIL_WIDTH_PX = 48;
export const CENTER_MIN_PX = 520;
export const RESPONSIVE_COLLAPSE_RIGHT_PX = 1280;
export const MOBILE_OVERLAY_PX = 900;

export const STORAGE_KEYS = {
  leftWidth: 'flowextract_left_panel_w',
  leftCollapsed: 'flowextract_left_panel_collapsed',
  rightWidth: 'flowextract_right_panel_w',
  rightCollapsed: 'flowextract_right_panel_collapsed',
} as const;

export interface PanelLayoutState {
  leftWidth: number;
  rightWidth: number;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
}

export function clampPanelWidth(
  side: 'left' | 'right',
  rawWidth: number,
  otherEffectiveWidth: number,
  viewportWidth: number
): number {
  const minW = side === 'left' ? LEFT_MIN_PX : RIGHT_MIN_PX;
  const hardMaxW = side === 'left' ? LEFT_MAX_PX : RIGHT_MAX_PX;
  const viewport45 = Math.floor(viewportWidth * 0.45);
  const centerAvail = Math.floor(viewportWidth - otherEffectiveWidth - CENTER_MIN_PX);
  const maxW = Math.max(minW, Math.min(hardMaxW, viewport45, centerAvail));
  if (!Number.isFinite(rawWidth)) {
    return Math.min(maxW, Math.max(minW, side === 'left' ? LEFT_DEFAULT_PX : RIGHT_DEFAULT_PX));
  }
  return Math.round(Math.min(maxW, Math.max(minW, rawWidth)));
}

export function getDefaultPanelLayout(viewportWidth: number): PanelLayoutState {
  const rightCollapsed = viewportWidth < RESPONSIVE_COLLAPSE_RIGHT_PX;
  const rightEff = rightCollapsed ? RAIL_WIDTH_PX : RIGHT_DEFAULT_PX;
  const leftWidth = clampPanelWidth('left', LEFT_DEFAULT_PX, rightEff, viewportWidth);
  const rightWidth = clampPanelWidth('right', RIGHT_DEFAULT_PX, leftWidth, viewportWidth);
  return {
    leftWidth,
    rightWidth,
    leftCollapsed: false,
    rightCollapsed,
  };
}

export function loadSavedPanelLayout(viewportWidth: number): PanelLayoutState {
  const defaults = getDefaultPanelLayout(viewportWidth);
  try {
    const rawLW = localStorage.getItem(STORAGE_KEYS.leftWidth);
    const rawLC = localStorage.getItem(STORAGE_KEYS.leftCollapsed);
    const rawRW = localStorage.getItem(STORAGE_KEYS.rightWidth);
    const rawRC = localStorage.getItem(STORAGE_KEYS.rightCollapsed);

    const leftCollapsed = rawLC === 'true' ? true : rawLC === 'false' ? false : defaults.leftCollapsed;
    const rightCollapsed = rawRC === 'true' ? true : rawRC === 'false' ? false : defaults.rightCollapsed;

    const parsedLW = rawLW !== null ? Number(rawLW) : defaults.leftWidth;
    const parsedRW = rawRW !== null ? Number(rawRW) : defaults.rightWidth;

    const rightEff = rightCollapsed ? RAIL_WIDTH_PX : (Number.isFinite(parsedRW) ? parsedRW : RIGHT_DEFAULT_PX);
    const leftWidth = clampPanelWidth('left', parsedLW, rightEff, viewportWidth);
    const leftEff = leftCollapsed ? RAIL_WIDTH_PX : leftWidth;
    const rightWidth = clampPanelWidth('right', parsedRW, leftEff, viewportWidth);

    return { leftWidth, rightWidth, leftCollapsed, rightCollapsed };
  } catch {
    return defaults;
  }
}

export function savePanelPreference(
  key: keyof typeof STORAGE_KEYS,
  value: number | boolean
): void {
  try {
    localStorage.setItem(STORAGE_KEYS[key], String(value));
  } catch {
    // Ignore storage quota or disabled-storage errors
  }
}

export function computeKeyboardResizeWidth(
  side: 'left' | 'right',
  key: string,
  shiftKey: boolean,
  currentWidth: number,
  otherEffectiveWidth: number,
  viewportWidth: number
): number | null {
  const step = shiftKey ? 64 : 16;
  const minW = side === 'left' ? LEFT_MIN_PX : RIGHT_MIN_PX;
  const hardMaxW = side === 'left' ? LEFT_MAX_PX : RIGHT_MAX_PX;
  const viewport45 = Math.floor(viewportWidth * 0.45);
  const centerAvail = Math.floor(viewportWidth - otherEffectiveWidth - CENTER_MIN_PX);
  const maxW = Math.max(minW, Math.min(hardMaxW, viewport45, centerAvail));

  if (key === 'Home') return minW;
  if (key === 'End') return maxW;

  // Left handle: ArrowRight grows left panel, ArrowLeft shrinks.
  // Right handle: ArrowLeft grows right panel, ArrowRight shrinks.
  let delta = 0;
  if (key === 'ArrowLeft') {
    delta = side === 'left' ? -step : step;
  } else if (key === 'ArrowRight') {
    delta = side === 'left' ? step : -step;
  } else {
    return null;
  }
  return clampPanelWidth(side, currentWidth + delta, otherEffectiveWidth, viewportWidth);
}
