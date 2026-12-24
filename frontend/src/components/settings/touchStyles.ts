// Comandi delle schede «Casa e servizi» e «Dispositivi»: si usano col dito, quindi con bersagli alti almeno 40 px.

export const touchButtonClass =
  'inline-flex items-center justify-center gap-1.5 min-h-10 px-3 rounded-lg border border-border text-xs text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50 disabled:cursor-default';
export const touchPrimaryClass =
  'inline-flex items-center justify-center gap-1.5 min-h-10 px-3 rounded-lg bg-accent hover:bg-accent-hover text-accent-contrast text-xs font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-default';
export const touchFieldClass =
  'w-full min-h-10 bg-input-bg border border-input-border rounded-lg px-2.5 text-xs text-fg focus:border-accent disabled:opacity-50';
/** Allarga l'area toccabile di un `Toggle`, che da solo è alto 20 px. */
export const touchToggleClass = 'before:absolute before:-inset-3';
