import React, { useId, useRef, useState, type KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { AudioLines, Bot, Boxes, Brain, ChevronDown, Cpu, Ear, House, ListChecks, Lock, Palette, Smile, Search, Send, Server, Settings as SettingsIcon, Shield, Speaker, X, type LucideIcon } from 'lucide-react';
import { AccessTab } from './access/AccessTab';
import { AgentTab } from './agent/AgentTab';
import { AppearanceTab } from './AppearanceTab';
import { AssistantTab } from './assistant/AssistantTab';
import { ChannelsTab } from './channels/ChannelsTab';
import { DevicesTab } from './devices/DevicesTab';
import { GeneralTab } from './GeneralTab';
import { HomeTab } from './home/HomeTab';
import { McpTab } from './mcp/McpTab';
import { MemoryTab } from './memory/MemoryTab';
import { PerceptionTab } from './perception/PerceptionTab';
import { ProvidersTab } from './providers/ProvidersTab';
import { SearchTab } from './search/SearchTab';
import { SecurityTab } from './SecurityTab';
import { TaskTab } from './tasks/TaskTab';
import { VoiceTab } from './voice/VoiceTab';
import { useModalFocus } from '../../hooks/useModalFocus';
import { notifyModelCatalogChanged } from '../../hooks/useModelCatalog';
import { navigate } from '../../hooks/useRoute';
import { viewRoute } from '../../utils/route';

type SettingsTab = 'assistant' | 'general' | 'providers' | 'appearance' | 'security' | 'access' | 'mcp' | 'channels' | 'home' | 'devices' | 'perception' | 'tasks' | 'memory' | 'search' | 'agent' | 'voice';

/** Modale delle impostazioni; ogni scheda carica i propri dati quando viene aperta. */
export const SettingsModal: React.FC<{ onClose: () => void; initialTab?: SettingsTab }> = ({ onClose: onCloseModal, initialTab = 'general' }) => {
  // Le impostazioni cambiano provider e modello predefinito: chiudendole la chat rilegge il catalogo
  const onClose = () => {
    notifyModelCatalogChanged();
    onCloseModal();
  };
  const openAutomations = () => {
    onClose();
    navigate(viewRoute('automations'));
  };
  const titleId = useId();
  const baseId = useId();
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab);
  const dialogRef = useRef<HTMLDivElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  useModalFocus(dialogRef, { onClose });

  const tabs: Array<{ id: SettingsTab; label: string; icon: LucideIcon; iconColor?: string }> = [
    { id: 'assistant', label: 'Assistente', icon: Smile, iconColor: 'text-amber-400' },
    { id: 'general', label: 'Generale', icon: Cpu },
    { id: 'providers', label: 'Provider', icon: Boxes, iconColor: 'text-emerald-400' },
    { id: 'appearance', label: 'Aspetto', icon: Palette },
    { id: 'security', label: 'Sicurezza', icon: Shield, iconColor: 'text-amber-400' },
    { id: 'access', label: 'Accesso', icon: Lock, iconColor: 'text-emerald-400' },
    { id: 'mcp', label: 'Server MCP', icon: Server, iconColor: 'text-sky-400' },
    { id: 'channels', label: 'Canali', icon: Send, iconColor: 'text-indigo-400' },
    { id: 'home', label: 'Casa e servizi', icon: House, iconColor: 'text-amber-400' },
    { id: 'devices', label: 'Dispositivi', icon: Speaker, iconColor: 'text-sky-400' },
    { id: 'perception', label: 'Ascolto e sensori', icon: Ear, iconColor: 'text-emerald-400' },
    { id: 'tasks', label: 'Task', icon: ListChecks, iconColor: 'text-purple-400' },
    { id: 'memory', label: 'Memoria', icon: Brain, iconColor: 'text-cyan-400' },
    { id: 'search', label: 'Ricerca web', icon: Search, iconColor: 'text-rose-400' },
    { id: 'agent', label: 'Agente', icon: Bot, iconColor: 'text-sky-400' },
    { id: 'voice', label: 'Voce e modelli', icon: AudioLines, iconColor: 'text-emerald-400' },
  ];

  const { icon: ActiveIcon, iconColor: activeColor } = tabs.find((t) => t.id === activeTab)!;
  const tabId = (id: SettingsTab) => `${baseId}-tab-${id}`;
  const panelId = `${baseId}-panel`;

  // Schede secondo il modello WAI-ARIA: frecce, Home e Fine spostano il focus e attivano la scheda (attivazione automatica)
  const onTabKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const current = tabs.findIndex((t) => t.id === activeTab);
    const next =
      e.key === 'ArrowRight' ? (current + 1) % tabs.length
      : e.key === 'ArrowLeft' ? (current - 1 + tabs.length) % tabs.length
      : e.key === 'Home' ? 0
      : e.key === 'End' ? tabs.length - 1
      : -1;
    if (next < 0) return;
    e.preventDefault();
    setActiveTab(tabs[next].id);
    tabRefs.current[next]?.focus();
  };

  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div onClick={onClose} className="absolute inset-0 bg-bg/80 backdrop-blur-md transition-opacity" />

      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} className="relative glass-panel border border-border rounded-2xl shadow-2xl w-full max-w-2xl p-4 sm:p-5 stack-y-4 text-fg max-h-[90vh] flex flex-col z-10">
        <div className="flex items-center justify-between shrink-0">
          <div className="flex items-center gap-2 text-fg">
            <SettingsIcon size={16} className="text-accent-text" />
            <h2 id={titleId} className="font-semibold text-sm">Impostazioni & Personalizzazione</h2>
          </div>
          <button type="button" onClick={onClose} aria-label="Chiudi" className="p-1 text-fg-muted hover:text-fg hover:bg-panel rounded-lg transition cursor-pointer">
            <X size={16} />
          </button>
        </div>

        {/* Sotto sm le schede in griglia prendevano mezzo schermo: una riga con quella aperta, e l'elenco è quello del telefono */}
        <div className="relative shrink-0 sm:hidden">
          <ActiveIcon size={15} aria-hidden="true" className={`pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 ${activeColor ?? 'text-fg-muted'}`} />
          <select
            aria-label="Sezione delle impostazioni"
            aria-controls={panelId}
            value={activeTab}
            onChange={(e) => setActiveTab(e.target.value as SettingsTab)}
            className="w-full min-h-11 appearance-none bg-input-bg border border-input-border rounded-xl pl-9 pr-9 text-sm font-semibold text-fg cursor-pointer focus:border-accent"
          >
            {tabs.map(({ id, label }) => (
              <option key={id} value={id}>{label}</option>
            ))}
          </select>
          <ChevronDown size={15} aria-hidden="true" className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-fg-muted" />
        </div>

        <div role="tablist" aria-label="Sezioni delle impostazioni" onKeyDown={onTabKeyDown} className="hidden sm:grid grid-cols-4 gap-1 bg-panel/80 rounded-xl p-1 border border-border shrink-0">
          {tabs.map(({ id, label, icon: Icon, iconColor }, i) => {
            const isActive = activeTab === id;
            return (
              <button
                key={id}
                ref={(el) => {
                  tabRefs.current[i] = el;
                }}
                type="button"
                role="tab"
                id={tabId(id)}
                aria-selected={isActive}
                aria-controls={panelId}
                tabIndex={isActive ? 0 : -1}
                onClick={() => setActiveTab(id)}
                className={`min-w-0 flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-xs leading-tight font-semibold transition cursor-pointer ${
                  isActive ? 'bg-accent text-accent-contrast shadow-xs shadow-accent/25' : 'text-fg-muted hover:text-fg'
                }`}
              >
                <Icon size={13} className={`shrink-0 ${isActive ? 'text-accent-contrast' : iconColor ?? ''}`} />
                <span className="max-w-full text-center leading-tight">{label}</span>
              </button>
            );
          })}
        </div>

        <div role="tabpanel" id={panelId} aria-labelledby={tabId(activeTab)} className="flex-1 overflow-y-auto stack-y-4 pr-1 custom-scrollbar">
          {activeTab === 'assistant' && <AssistantTab onClose={onClose} />}
          {activeTab === 'general' && <GeneralTab onSaved={onClose} />}
          {activeTab === 'providers' && <ProvidersTab />}
          {activeTab === 'appearance' && <AppearanceTab />}
          {activeTab === 'security' && <SecurityTab />}
          {activeTab === 'access' && <AccessTab />}
          {activeTab === 'mcp' && <McpTab />}
          {activeTab === 'channels' && <ChannelsTab />}
          {activeTab === 'home' && (
            <HomeTab onOpenAutomations={openAutomations} />
          )}
          {activeTab === 'devices' && <DevicesTab />}
          {activeTab === 'perception' && <PerceptionTab onOpenAutomations={openAutomations} />}
          {activeTab === 'tasks' && <TaskTab />}
          {activeTab === 'memory' && <MemoryTab />}
          {activeTab === 'search' && <SearchTab />}
          {activeTab === 'agent' && <AgentTab />}
          {activeTab === 'voice' && <VoiceTab />}
        </div>
      </div>
    </div>,
    document.body
  );
};
