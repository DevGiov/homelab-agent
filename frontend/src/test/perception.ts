// Proposte finte per i test della percezione.
import type { Proposal } from '../api/perception';

export const proposal = (over: Partial<Proposal> = {}): Proposal => ({
  id: 'prp_1',
  type: 'task',
  status: 'pending',
  title: 'Comprare il pane',
  details: 'Per la cena',
  quote: 'ricordati il pane',
  date_said: '',
  date: '',
  reason: 'Qualcuno lo ha chiesto',
  source_id: 'sensore_finto',
  observed_at: '2026-12-20T10:00:00+00:00',
  created_at: '2026-12-20T10:00:05+00:00',
  decided_at: null,
  merged: 0,
  interrupt: false,
  expires_at: null,
  result: null,
  ...over,
});
