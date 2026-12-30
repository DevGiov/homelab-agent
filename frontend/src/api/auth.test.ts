// Quale pagina tocca a chi è entrato (docs/users/U4_ROLES_CONTRACT.md): solo il ruolo `admin` ha l'app.
import { describe, expect, it } from 'vitest';
import { roleOf, type Me } from './auth';

const me = (login: boolean, role: string | null): Me => ({ login, session_id: 's1', user: null, role });

describe('roleOf', () => {
  it('senza un utente è l\'amministratore', () => {
    expect(roleOf(me(false, null))).toBe('admin');
  });

  it('con un utente, l\'app è solo di `admin`', () => {
    expect(roleOf(me(true, 'admin'))).toBe('admin');
    for (const role of ['guest', 'r_ab12cd34', 'Admin', '', null]) expect(roleOf(me(true, role))).toBe('guest');
  });
});
