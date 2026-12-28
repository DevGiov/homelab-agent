import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { setLogin } from '../../api/access';
import { initApiConfig } from '../../api/http';
import { jsonResponse, mockBackend } from '../../test/backend';
import { GeneralTab } from './GeneralTab';

beforeEach(async () => {
  localStorage.clear();
  mockBackend({ 'GET /config.json': () => jsonResponse({ apiKey: 'di-prova' }) });
  await initApiConfig();
});
afterEach(cleanup);

describe('scheda Generale', () => {
  it('la chiave API c\'è finché non c\'è il login', () => {
    render(<GeneralTab onSaved={() => {}} />);
    expect(screen.getByLabelText(/Chiave API/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Salva impostazioni' })).toBeTruthy();

    act(() => setLogin(true));

    expect(screen.queryByLabelText(/Chiave API/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Salva impostazioni' })).toBeNull();
    expect(screen.getByText('Accesso')).toBeTruthy();
  });
});
