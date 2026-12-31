import { listProposals } from '../api/perception';
import { subscribeProposalsChanged } from './proposalEvents';
import { COUNT_REFRESH_MS, usePolledCount } from './usePolledCount';

export const PENDING_REFRESH_MS = COUNT_REFRESH_MS;

const read = () => listProposals({ status: 'pending', limit: 1 }).then((page) => page.total);

/** Quante proposte aspettano una decisione, per il numero nella navigazione. */
export const usePendingProposals = (): number => usePolledCount(read, subscribeProposalsChanged);
