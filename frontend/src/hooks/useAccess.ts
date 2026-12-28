import { useSyncExternalStore } from 'react';
import { getAccess, subscribeAccess, type Access } from '../api/access';

/** Lo stato dell'accesso della pagina. */
export const useAccess = (): Access => useSyncExternalStore(subscribeAccess, getAccess);
