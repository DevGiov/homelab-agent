import React, { useCallback, useEffect, useId, useState } from 'react';
import { Inbox, Loader2, Menu, RefreshCw } from 'lucide-react';
import { listDevices, type Device } from '../../api/devices';
import type { Proposal, ProposalEdits } from '../../api/perception';
import { notifyProposalsChanged } from '../../hooks/proposalEvents';
import { useConfirm } from '../../hooks/useConfirm';
import { notesExitQuestion } from '../../utils/exitQuestion';
import { sourceName } from '../../utils/sourceName';
import { ConfirmDialog } from '../ConfirmDialog';
import { touchButtonClass } from '../settings/touchStyles';
import { ProposalCard } from './ProposalCard';
import { ProposalsEmpty } from './ProposalsEmpty';
import { ReviewBox } from './ReviewBox';
import { useProposalList, type ProposalTab } from './useProposalList';

const TABS: Array<[ProposalTab, string]> = [
  ['pending', 'Da decidere'],
  ['decided', 'Decise'],
];

interface ProposalsViewProps {
  onOpenConversation: (threadId: string) => void;
  onOpenMobileSidebar?: () => void;
}

/** «Proposte»: ciò che l'ascolto, gli appunti e la revisione suggeriscono, e l'utente decide una per volta. */
export const ProposalsView: React.FC<ProposalsViewProps> = ({ onOpenConversation, onOpenMobileSidebar }) => {
  const panelId = useId();
  const [tab, setTab] = useState<ProposalTab>('pending');
  const [devices, setDevices] = useState<Device[]>([]);
  const list = useProposalList(tab);
  const { confirm, dialog } = useConfirm();
  const accept = (proposal: Proposal, edits: ProposalEdits) =>
    list.accept(proposal, edits, (reason) =>
      confirm(proposal.type === 'project' ? notesExitQuestion(reason) : { message: reason, confirmLabel: 'Invia lo stesso' }),
    );

  // La revisione ha finito: ciò che ha trovato si vede qui e nel numero della navigazione
  const { reload } = list;
  const reviewed = useCallback(() => {
    void reload();
    notifyProposalsChanged();
  }, [reload]);

  useEffect(() => {
    // Servono solo a dare un nome alle fonti: senza, si vede il loro id
    listDevices().then(setDevices, () => {});
  }, []);

  return (
    <div className="flex-1 flex flex-col h-full overflow-hidden bg-background">
      <ConfirmDialog {...dialog} />
      <div className="p-2.5 sm:p-3.5 border-b border-border bg-panel-header/40 backdrop-blur-md flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 sm:gap-3 min-w-0">
          {onOpenMobileSidebar && (
            <button type="button" onClick={onOpenMobileSidebar} className={`md:hidden shrink-0 ${touchButtonClass}`} title="Apri menu principale">
              <Menu size={20} />
            </button>
          )}
          <div className="w-9 h-9 rounded-xl bg-accent/15 border border-accent/30 hidden sm:flex items-center justify-center text-accent-text shadow-xs shrink-0">
            <Inbox size={18} />
          </div>
          <div className="min-w-0">
            <h2 className="font-semibold text-sm text-fg leading-tight truncate">Proposte</h2>
            <p className="text-xs text-fg-muted mt-0.5 hidden md:block">Ciò che l'ascolto, gli appunti e la revisione suggeriscono: niente si fa senza il tuo sì</p>
          </div>
        </div>
        <button type="button" onClick={list.reload} className={touchButtonClass} title="Aggiorna" aria-label="Aggiorna le proposte">
          <RefreshCw size={14} className={list.loading ? 'animate-spin' : ''} />
        </button>
      </div>

      <div className="flex gap-1 border-b border-border px-3 sm:px-4 shrink-0" role="tablist" aria-label="Quali proposte">
        {TABS.map(([value, label]) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={tab === value}
            aria-controls={panelId}
            onClick={() => setTab(value)}
            className={`min-h-10 px-3 text-xs font-semibold border-b-2 -mb-px cursor-pointer ${tab === value ? 'border-accent text-fg' : 'border-transparent text-fg-muted hover:text-fg'}`}
          >
            {label}
          </button>
        ))}
      </div>

      <div id={panelId} role="tabpanel" className="flex-1 overflow-y-auto p-3 sm:p-4 custom-scrollbar">
        <div className="max-w-2xl mx-auto stack-y-3">
          {tab === 'pending' && <ReviewBox onFinished={reviewed} />}

          {list.loadError && (
            <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
              <p className="[overflow-wrap:anywhere]">Proposte non caricate: {list.loadError}</p>
              <button type="button" onClick={list.reload} className={touchButtonClass}>
                Riprova
              </button>
            </div>
          )}

          {list.items.length > 0 && (
            <ul aria-label={tab === 'pending' ? 'Proposte da decidere' : 'Proposte decise'} className="stack-y-3">
              {list.items.map((proposal) => (
                <ProposalCard
                  key={proposal.id}
                  proposal={proposal}
                  source={sourceName(proposal.source_id ?? '', devices)}
                  state={list.cards[proposal.id] ?? {}}
                  onAccept={(edits) => void accept(proposal, edits)}
                  onDismiss={() => list.dismiss(proposal.id)}
                  onUndo={() => list.undo(proposal.id)}
                  onReload={list.reload}
                  onOpenConversation={onOpenConversation}
                />
              ))}
            </ul>
          )}

          {list.loading && list.items.length === 0 && (
            <p className="flex items-center justify-center gap-2 py-12 text-xs text-fg-muted">
              <Loader2 size={14} className="animate-spin" aria-hidden="true" /> Caricamento...
            </p>
          )}

          {!list.loading && !list.loadError && list.items.length === 0 && !list.hasMore &&
            (tab === 'pending' ? <ProposalsEmpty /> : <p className="py-12 text-center text-xs text-fg-muted">Non hai ancora deciso niente.</p>)}

          {list.hasMore && (
            <button type="button" onClick={list.loadMore} disabled={list.loading} className={`w-full ${touchButtonClass}`}>
              Mostra altre
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
