import React, { useCallback, useEffect, useState } from 'react';
import { listUsers, type Account } from '../../../api/auth';
import { listRoles, type RoleInfo, type RoleTool } from '../../../api/roles';
import type { Notify } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { RoleList } from './RoleList';
import { UserList } from './UserList';

/** «Utenti» e «Ruoli»: stanno insieme perché ognuno cambia ciò che l'altro mostra (il ruolo di un utente, quanti lo hanno). */
export const UsersSection: React.FC<{ notify: Notify }> = ({ notify }) => {
  const [users, setUsers] = useState<Account[] | null>(null);
  const [data, setData] = useState<{ roles: RoleInfo[]; tools: RoleTool[] } | null>(null);

  const reload = useCallback(async () => {
    await Promise.all([
      listUsers().then(setUsers, (err) => notify('error', `Utenti non caricati: ${formatApiError(err)}`)),
      listRoles().then(setData, (err) => notify('error', `Ruoli non caricati: ${formatApiError(err)}`)),
    ]);
  }, [notify]);

  useEffect(() => {
    reload();
  }, [reload]);

  return (
    <>
      <UserList users={users} roles={data?.roles ?? []} notify={notify} reload={reload} />
      <RoleList data={data} notify={notify} reload={reload} />
    </>
  );
};
