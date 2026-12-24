import React, { useEffect, useState } from 'react';
import type { ArcSize, ArcState } from '../utils/arcState';

// Preload only the ready poses needed for first paint
import ready72 from '../assets/arc-poses/arc-ready-72.webp';
import ready112 from '../assets/arc-poses/arc-ready-112.webp';
import ready320 from '../assets/arc-poses/arc-ready-320.webp';

type PoseSizeKey = '72' | '112' | '320';

const SIZE_KEY_MAP: Record<ArcSize, PoseSizeKey> = {
  header: '72',
  launcher: '112',
  welcome: '320',
};

const DISPLAY_PX: Record<ArcSize, number> = {
  header: 36,
  launcher: 56,
  welcome: 140,
};

const PRELOADED_READY: Record<PoseSizeKey, string> = {
  '72': ready72,
  '112': ready112,
  '320': ready320,
};

const LAZY_POSE_LOADERS: Record<Exclude<ArcState, 'ready'>, Record<PoseSizeKey, () => Promise<{ default: string }>>> = {
  listening: {
    '72': () => import('../assets/arc-poses/arc-listening-72.webp'),
    '112': () => import('../assets/arc-poses/arc-listening-112.webp'),
    '320': () => import('../assets/arc-poses/arc-listening-320.webp'),
  },
  checking: {
    '72': () => import('../assets/arc-poses/arc-checking-72.webp'),
    '112': () => import('../assets/arc-poses/arc-checking-112.webp'),
    '320': () => import('../assets/arc-poses/arc-checking-320.webp'),
  },
  matched: {
    '72': () => import('../assets/arc-poses/arc-matched-72.webp'),
    '112': () => import('../assets/arc-poses/arc-matched-112.webp'),
    '320': () => import('../assets/arc-poses/arc-matched-320.webp'),
  },
  review: {
    '72': () => import('../assets/arc-poses/arc-review-72.webp'),
    '112': () => import('../assets/arc-poses/arc-review-112.webp'),
    '320': () => import('../assets/arc-poses/arc-review-320.webp'),
  },
  offline: {
    '72': () => import('../assets/arc-poses/arc-offline-72.webp'),
    '112': () => import('../assets/arc-poses/arc-offline-112.webp'),
    '320': () => import('../assets/arc-poses/arc-offline-320.webp'),
  },
};

export interface ArcProps {
  state: ArcState;
  size: ArcSize;
  interactive?: boolean;
  className?: string;
}

export const Arc: React.FC<ArcProps> = ({
  state,
  size,
  interactive = false,
  className = '',
}) => {
  const sizeKey = SIZE_KEY_MAP[size];
  const px = DISPLAY_PX[size];
  const [src, setSrc] = useState<string>(PRELOADED_READY[sizeKey]);
  const [animSeq, setAnimSeq] = useState(0);

  useEffect(() => {
    setAnimSeq((n) => n + 1);
    if (state === 'ready') {
      setSrc(PRELOADED_READY[sizeKey]);
      return;
    }
    let cancelled = false;
    LAZY_POSE_LOADERS[state][sizeKey]()
      .then((mod) => {
        if (!cancelled) setSrc(mod.default);
      })
      .catch(() => {
        if (!cancelled) setSrc(PRELOADED_READY[sizeKey]);
      });
    return () => {
      cancelled = true;
    };
  }, [state, sizeKey]);

  return (
    <span
      className={`arc-wrap arc-size-${size}${interactive ? ' arc-interactive' : ''}${className ? ` ${className}` : ''}`}
      data-arc-state={state}
      style={{ width: px, height: px }}
    >
      <img
        key={`${state}-${animSeq}`}
        src={src}
        alt=""
        aria-hidden="true"
        width={px}
        height={px}
        decoding="async"
        className={`arc-img arc-anim-${state}`}
      />
    </span>
  );
};
