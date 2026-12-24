// Appunti finti per i test.
import type { Note } from '../api/notes';

export const note = (over: Partial<Note> = {}): Note => ({
  id: 'note_1',
  text: 'Imparare a fare il pane',
  origin: 'web',
  origin_thread: null,
  origin_name: null,
  label: 'internal',
  untrusted: false,
  status: 'open',
  project_slug: null,
  created_at: '2026-12-20T10:00:00+00:00',
  updated_at: '2026-12-20T10:00:00+00:00',
  ...over,
});

/** `count` appunti, dal più recente: `note_0` è il primo dell'elenco. */
export const manyNotes = (count: number, over: Partial<Note> = {}): Note[] =>
  Array.from({ length: count }, (_, i) =>
    note({ id: `note_${i}`, text: `Appunto numero ${i}`, created_at: new Date(Date.UTC(2026, 11, 20) - i * 60_000).toISOString(), ...over }),
  );
