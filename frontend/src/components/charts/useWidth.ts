import type React from 'react';
import { useLayoutEffect, useRef, useState } from 'react';

/** La larghezza dell'elemento (almeno 200 px), che segue il ridimensionamento; 600 finché non si misura (e dove non c'è ResizeObserver). */
export function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(600);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(200, entry.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}
