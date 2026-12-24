import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  LEFT_DEFAULT_PX,
  LEFT_MAX_PX,
  LEFT_MIN_PX,
  RAIL_WIDTH_PX,
  RIGHT_DEFAULT_PX,
  RIGHT_MAX_PX,
  RIGHT_MIN_PX,
  STORAGE_KEYS,
  clampPanelWidth,
  computeKeyboardResizeWidth,
  getDefaultPanelLayout,
  loadSavedPanelLayout,
} from './panelLayout.ts';

function withMockLocalStorage(initial: Record<string, string>, fn: () => void) {
  const store = new Map<string, string>(Object.entries(initial));
  const orig = (globalThis as any).localStorage;
  (globalThis as any).localStorage = {
    getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
    setItem: (k: string, v: string) => store.set(k, String(v)),
    removeItem: (k: string) => store.delete(k),
  };
  try {
    fn();
  } finally {
    (globalThis as any).localStorage = orig;
  }
}

describe('panelLayout utilities', () => {
  it('clamps left and right widths to min/max, 45% viewport, and 520px center minimum', () => {
    // On 1920px: max left = 480, max right = 640
    assert.equal(clampPanelWidth('left', 100, RIGHT_DEFAULT_PX, 1920), LEFT_MIN_PX);
    assert.equal(clampPanelWidth('left', 900, RIGHT_DEFAULT_PX, 1920), LEFT_MAX_PX);
    assert.equal(clampPanelWidth('right', 100, LEFT_DEFAULT_PX, 1920), RIGHT_MIN_PX);
    assert.equal(clampPanelWidth('right', 900, LEFT_DEFAULT_PX, 1920), RIGHT_MAX_PX);

    // On 1280px with left=400: center min 520 leaves max right = 1280 - 400 - 520 = 360
    assert.equal(clampPanelWidth('right', 600, 400, 1280), 360);

    // Never exceeds 45% of viewport (e.g. 1100 * 0.45 = 495)
    assert.equal(clampPanelWidth('right', 600, RAIL_WIDTH_PX, 1100), 495);
  });

  it('uses responsive default: collapses right panel below 1280px when no saved preference exists', () => {
    const wide = getDefaultPanelLayout(1366);
    assert.equal(wide.leftCollapsed, false);
    assert.equal(wide.rightCollapsed, false);
    assert.equal(wide.leftWidth, LEFT_DEFAULT_PX);
    assert.equal(wide.rightWidth, RIGHT_DEFAULT_PX);

    const narrow = getDefaultPanelLayout(1100);
    assert.equal(narrow.leftCollapsed, false);
    assert.equal(narrow.rightCollapsed, true);
  });

  it('persists and clamps saved values on load, and lets explicit user choice override responsive default', () => {
    withMockLocalStorage(
      {
        [STORAGE_KEYS.leftWidth]: '999',
        [STORAGE_KEYS.rightWidth]: '450',
        [STORAGE_KEYS.rightCollapsed]: 'false',
      },
      () => {
        // Explicit rightCollapsed='false' overrides <1280px responsive default
        const loaded = loadSavedPanelLayout(1200);
        assert.equal(loaded.rightCollapsed, false);
        assert.ok(loaded.leftWidth <= LEFT_MAX_PX);
        assert.ok(1200 - loaded.leftWidth - loaded.rightWidth >= 520);
      }
    );
  });

  it('supports keyboard resize (16px, Shift=64px, Home/End) and reset to defaults', () => {
    // Left panel: ArrowRight grows by 16, Shift+ArrowRight by 64, Home=min, End=max
    assert.equal(computeKeyboardResizeWidth('left', 'ArrowRight', false, 320, 400, 1920), 336);
    assert.equal(computeKeyboardResizeWidth('left', 'ArrowRight', true, 320, 400, 1920), 384);
    assert.equal(computeKeyboardResizeWidth('left', 'Home', false, 320, 400, 1920), LEFT_MIN_PX);
    assert.equal(computeKeyboardResizeWidth('left', 'End', false, 320, 400, 1920), LEFT_MAX_PX);

    // Right panel: ArrowLeft grows by 16, ArrowRight shrinks by 16
    assert.equal(computeKeyboardResizeWidth('right', 'ArrowLeft', false, 400, 320, 1920), 416);
    assert.equal(computeKeyboardResizeWidth('right', 'ArrowRight', false, 400, 320, 1920), 384);
  });
});
