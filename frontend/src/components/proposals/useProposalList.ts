import { useCallback, useEffect, useRef, useState } from 'react';
import {
  acceptProposal,
  dismissProposal,
  dismissProposalOnLeave,
  listProposals,
  type Proposal,
  type ProposalEdits,
} from '../../api/perception';
import { errorCode } from '../../api/http';
import { PROJECT_ERROR_MESSAGES, withExitConfirm } from '../../api/projects';
import { notifyProposalsChanged } from '../../hooks/proposalEvents';
import { formatApiError } from '../../utils/error';

export type ProposalTab = 'pending' | 'decided';

export const PAGE_SIZE = 20;
/** Per tanto si può annullare uno «scarta»; poi parte la richiesta. */
export const UNDO_MS = 6000;

/** Gli errori che dicono che la proposta non è più com'era: si può solo rileggere l'elenco. */
const STALE = new Set(['dismissed', 'accepted', 'not_found']);

export interface CardState {
  busy?: boolean;
  error?: { code: string | null; message: string };
  stale?: boolean;
  /** Era già accettata (un secondo clic, un'altra scheda). */
  already?: boolean;
  dismissal?: 'waiting' | 'sending';
}

interface Loaded {
  items: Proposal[];
  /** Quante ne ha il server: per «Decise» sono tutte, anche quelle in attesa che qui non si mostrano. */
  total: number;
  /** Solo per «Decise»: da dove riprendere. */
  next: number;
}

const decided = (p: Proposal) => p.status === 'accepted' || p.status === 'dismissed';

async function fetchPage(tab: ProposalTab, offset: number): Promise<Loaded> {
  if (tab === 'pending') {
    const page = await listProposals({ status: 'pending', limit: PAGE_SIZE, offset });
    return { items: page.proposals, total: page.total, next: 0 };
  }
  // Il backend filtra per un solo stato: si leggono tutte e si tolgono quelle ancora da decidere
  const items: Proposal[] = [];
  let next = offset;
  let total: number;
  do {
    const page = await listProposals({ limit: PAGE_SIZE, offset: next });
    total = page.total;
    next += page.proposals.length;
    items.push(...page.proposals.filter(decided));
    if (page.proposals.length === 0) break;
  } while (items.length < PAGE_SIZE && next < total);
  return { items, total, next };
}

/** L'elenco delle proposte di una delle due schede, e ciò che si può fare su ognuna. */
export function useProposalList(tab: ProposalTab) {
  const [loaded, setLoaded] = useState<(Loaded & { tab: ProposalTab }) | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [cards, setCards] = useState<Record<string, CardState>>({});
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  // Una lettura superata (si è cambiata scheda, o si è riletto) non scrive sopra quella nuova
  const sequence = useRef(0);

  const setCard = useCallback((id: string, state: CardState | null) => {
    setCards(({ [id]: _previous, ...rest }) => (state ? { ...rest, [id]: state } : rest));
  }, []);

  /** La proposta esce dall'elenco delle cose da decidere: il totale scende di uno. */
  const countOut = useCallback((id: string, remove: boolean) => {
    setLoaded((current) => {
      if (!current || current.tab !== 'pending' || !current.items.some((p) => p.id === id)) return current;
      return { ...current, total: current.total - 1, items: remove ? current.items.filter((p) => p.id !== id) : current.items };
    });
  }, []);

  const reload = useCallback(async () => {
    const mine = ++sequence.current;
    setLoading(true);
    setLoadError(null);
    // Gli errori rimasti sulle schede sono di prima; gli «scarta» in attesa restano
    setCards((current) => Object.fromEntries(Object.entries(current).filter(([, card]) => card.dismissal)));
    try {
      const page = await fetchPage(tab, 0);
      if (mine === sequence.current) setLoaded({ ...page, tab });
    } catch (err) {
      if (mine === sequence.current) setLoadError(formatApiError(err));
    } finally {
      if (mine === sequence.current) setLoading(false);
    }
  }, [tab]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const items = loaded?.tab === tab ? loaded.items : [];
  // Il server salta le sue: quelle accettate o superate che sono ancora a schermo non contano
  const offset = items.filter((p) => p.status === 'pending' && !cards[p.id]?.stale).length;
  const hasMore = loaded?.tab === tab && (tab === 'pending' ? offset < loaded.total : loaded.next < loaded.total);

  const loadMore = async () => {
    const mine = sequence.current;
    setLoading(true);
    setLoadError(null);
    try {
      const page = await fetchPage(tab, tab === 'pending' ? offset : (loaded?.next ?? 0));
      if (mine !== sequence.current) return;
      setLoaded((current) => {
        const before = current?.items ?? [];
        const known = new Set(before.map((p) => p.id));
        return { ...page, tab, items: [...before, ...page.items.filter((p) => !known.has(p.id))] };
      });
    } catch (err) {
      if (mine === sequence.current) setLoadError(formatApiError(err));
    } finally {
      if (mine === sequence.current) setLoading(false);
    }
  };

  /** `ask`: la domanda quando il controllo delle uscite chiede un sì; con un no la proposta resta com'era. */
  const accept = async (proposal: Proposal, edits: ProposalEdits, ask: (reason: string) => Promise<boolean>) => {
    const { id } = proposal;
    setCard(id, { busy: true });
    try {
      const answer = await withExitConfirm((allowExit) => acceptProposal(id, allowExit ? { ...edits, allow_exit: true } : edits), ask);
      if (!answer) {
        setCard(id, null);
        return;
      }
      setLoaded((current) => current && { ...current, items: current.items.map((p) => (p.id === id ? answer.proposal : p)) });
      setCard(id, { already: answer.already });
      if (answer.proposal.status !== 'pending') countOut(id, false);
      notifyProposalsChanged();
    } catch (err) {
      const code = errorCode(err);
      const stale = code !== null && STALE.has(code);
      // Un progetto accettato passa dal runner: i suoi errori hanno le parole di quelli dei progetti
      const message = (proposal.type === 'project' && code && PROJECT_ERROR_MESSAGES[code]) || formatApiError(err);
      setCard(id, { error: { code, message }, stale });
      if (stale) {
        countOut(id, false);
        notifyProposalsChanged();
      }
    }
  };

  const send = async (id: string) => {
    timers.current.delete(id);
    setCard(id, { dismissal: 'sending' });
    try {
      await dismissProposal(id);
      countOut(id, true);
      setCard(id, null);
      notifyProposalsChanged();
    } catch (err) {
      const code = errorCode(err);
      const stale = code !== null && STALE.has(code);
      setCard(id, { error: { code, message: formatApiError(err) }, stale });
      if (stale) countOut(id, false);
    }
  };

  const dismiss = (id: string) => {
    setCard(id, { dismissal: 'waiting' });
    timers.current.set(id, setTimeout(() => void send(id), UNDO_MS));
  };

  const undo = (id: string) => {
    clearTimeout(timers.current.get(id));
    timers.current.delete(id);
    setCard(id, null);
  };

  // Lasciando la pagina (un'altra vista, la scheda del browser chiusa) gli «scarta» in attesa partono subito
  useEffect(() => {
    const waiting = timers.current;
    const flush = () => {
      for (const [id, timer] of waiting) {
        clearTimeout(timer);
        void dismissProposalOnLeave(id).then(notifyProposalsChanged);
        countOut(id, true);
        setCard(id, null);
      }
      waiting.clear();
    };
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, [countOut, setCard]);

  return { items, cards, loading, loadError, hasMore, reload, loadMore, accept, dismiss, undo };
}
