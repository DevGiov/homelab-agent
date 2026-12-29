import type { UiTone } from '../../api/ui';

export const TONE_TEXT: Record<UiTone, string> = { neutral: 'text-fg', good: 'text-emerald-300', warning: 'text-amber-300', bad: 'text-rose-300' };
export const TONE_BAR: Record<UiTone, string> = { neutral: 'bg-accent', good: 'bg-emerald-600', warning: 'bg-amber-600', bad: 'bg-rose-600' };
/** Il colore non basta: a chi non lo vede lo si dice. */
export const TONE_NAME: Record<UiTone, string | null> = { neutral: null, good: 'bene', warning: 'attenzione', bad: 'problema' };
