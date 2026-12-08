import { useEffect, useState } from 'react';

/** Phone layout of the simulation workspace (keep in sync with App.css). */
export const MOBILE_QUERY = '(max-width: 760px)';

const matches = (q) => typeof window !== 'undefined' && !!window.matchMedia?.(q).matches;

/** True while the media query matches; follows resizes and rotation. */
export function useMedia(query = MOBILE_QUERY) {
  const [on, setOn] = useState(() => matches(query));
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return undefined;
    const update = () => setOn(mq.matches);
    update();
    mq.addEventListener('change', update);
    return () => mq.removeEventListener('change', update);
  }, [query]);
  return on;
}

export const isMobileNow = () => matches(MOBILE_QUERY);
