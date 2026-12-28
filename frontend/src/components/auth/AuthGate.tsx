import React from 'react';
import { useAccess } from '../../hooks/useAccess';
import { LoginPage } from './LoginPage';

/**
 * La pagina di login quando serve. Se l'app era in uso resta montata sotto (bozze, finestre aperte e turno in corso si
 * ritrovano); se non lo era, o dopo «Esci», si monta da capo appena entrati, sulla stessa URL.
 */
export const AuthGate: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { locked, covering } = useAccess();
  return (
    <>
      {(!locked || covering) && children}
      {locked && <LoginPage sessionEnded={covering} />}
    </>
  );
};
