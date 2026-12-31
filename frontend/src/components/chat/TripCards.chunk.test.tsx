import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { trip, tripStep } from '../../test/trips';
import { MessageTripCards } from './TripCards';

// Il pezzo della mappa non c'è più sul server, come dopo un aggiornamento
vi.mock('./TripMap', () => {
  throw new Error('Failed to fetch dynamically imported module');
});

afterEach(cleanup);

it('se il pezzo della mappa non arriva restano le tappe, senza errori rossi', async () => {
  mockBackend({}, [[/^\/v1\/trips\//, () => jsonResponse(trip())]]);
  render(<MessageTripCards trace={[tripStep()]} />);
  await screen.findByText("Qui la mappa non si vede. Le tappe sono nell'elenco.");
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(screen.queryByRole('alert')).toBeNull();
});
