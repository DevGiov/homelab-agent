import { useCallback, useEffect, useRef, useState } from 'react';
import type { Route } from '../utils/route';

export type FeedbackType = 'success' | 'error';
export type Notify = (type: FeedbackType, text: string, link?: FeedbackLink) => void;
/** Dove andare da un messaggio di esito. */
export interface FeedbackLink {
  label: string;
  route: Route;
}
export interface Feedback {
  type: FeedbackType;
  text: string;
  link?: FeedbackLink;
}

const SHOWN_MS = 4000;
/** Con un link serve il tempo di leggerlo e toccarlo. */
const LINKED_MS = 8000;

/** Messaggio di esito di un'azione, visibile per qualche secondo. */
export function useFeedback() {
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => clearTimeout(timer.current), []);

  const notify: Notify = useCallback((type, text, link) => {
    setFeedback({ type, text, link });
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setFeedback(null), link ? LINKED_MS : SHOWN_MS);
  }, []);

  const clear = useCallback(() => {
    clearTimeout(timer.current);
    setFeedback(null);
  }, []);

  return { feedback, notify, clear };
}
