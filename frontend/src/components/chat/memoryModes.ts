// Le modalità di memoria di una conversazione (docs/memory/CHAT_MODES_DESIGN.md): nomi, icone e frasi, in un posto solo
import { Box, EyeOff, Sparkles, type LucideIcon } from 'lucide-react';

export type MemoryMode = 'isolated' | 'clean' | 'incognito';

export interface ModeFlags {
  isolated: boolean;
  clean: boolean;
  incognito: boolean;
}

export const MODE_NAMES: Record<MemoryMode, string> = { isolated: 'Isolata', clean: 'Pulita', incognito: 'Incognito' };

export const MODE_HINTS: Record<MemoryMode, string> = {
  isolated: 'Le altre chat e la memoria non leggono questa. Le azioni chiedono sempre conferma.',
  clean: 'Risponde senza usare profilo, ricordi e altre chat.',
  incognito: 'Isolata e pulita, e non viene salvata.',
};

export const MODE_ICONS: Record<MemoryMode, LucideIcon> = { isolated: Box, clean: Sparkles, incognito: EyeOff };

export const MODE_TONE = 'bg-purple-500/15 border-purple-500/40 text-purple-300';

/** Le modalità da mostrare: l'incognito comprende le altre due. */
export function activeModes({ isolated, clean, incognito }: ModeFlags): MemoryMode[] {
  if (incognito) return ['incognito'];
  return [...(isolated ? ['isolated' as const] : []), ...(clean ? ['clean' as const] : [])];
}

/** La riga sopra la chat: una frase sola per le modalità attive; null se la conversazione è normale. */
export function modeSentence(flags: ModeFlags): string | null {
  if (flags.incognito) return 'Incognito: non viene salvata e non scambia nulla con le altre chat.';
  if (flags.isolated && flags.clean) return 'Isolata e pulita: non scambia nulla con le altre chat.';
  if (flags.isolated) return 'Isolata: le altre chat e la memoria non leggono questa.';
  if (flags.clean) return 'Pulita: risponde senza profilo, ricordi e altre chat.';
  return null;
}
