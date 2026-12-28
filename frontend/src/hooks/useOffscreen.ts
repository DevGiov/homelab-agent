import { useEffect, useState, type RefObject } from 'react';

/**
 * L'elemento `selector` dentro `root` è fuori dalla vista. Senza un elemento da guardare, o dove il browser non lo sa dire,
 * vale come fuori vista. `content`: cambia quando l'elemento può essere stato ridisegnato.
 */
export function useOffscreen(root: RefObject<HTMLElement | null>, selector: string | null, content: unknown): boolean {
  const [seen, setSeen] = useState<string | null>(null);

  useEffect(() => {
    if (!selector || typeof IntersectionObserver === 'undefined') return;
    const target = root.current?.querySelector(selector);
    if (!target) return;
    const observer = new IntersectionObserver((entries) => setSeen(entries.at(-1)?.isIntersecting ? selector : null), { root: root.current });
    observer.observe(target);
    return () => observer.disconnect();
  }, [root, selector, content]);

  return selector === null || seen !== selector;
}
