import { lazy, useCallback, useState, useEffect, useRef } from 'react';
import { ThreadList } from './ThreadList';
import { Chat } from './components/chat/Chat';
import { ToolLog } from './ToolLog';
import { useThreads } from './hooks/useThreads';
import { useChat } from './hooks/useChat';
import { useConversationChoices } from './hooks/useConversationChoices';
import { navigate, useRoute } from './hooks/useRoute';
import { documentTitle, formatRoute, HOME, viewRoute, type AppView, type Route } from './utils/route';
import { useDiagnosticsPanel } from './hooks/useDiagnosticsPanel';
import { usePendingProposals } from './hooks/usePendingProposals';
import { useUnreadWatches } from './hooks/useUnreadWatches';
import { useMediaQuery } from './hooks/useMediaQuery';
import { AssistantNameContext, useAssistantName, useLoadAssistantName } from './hooks/useAssistantName';
import { useModalFocus } from './hooks/useModalFocus';
import { useAccess } from './hooks/useAccess';
import { AuthGate } from './components/auth/AuthGate';
import { ThemeProvider } from './theme/ThemeContext';
import { AmbientBackground } from './components/AmbientBackground';
import { ErrorBoundary } from './components/ErrorBoundary';
import { LazyBoundary } from './components/LazyBoundary';

const AutomationsView = lazy(() =>
  import('./components/automations/AutomationsView').then((m) => ({ default: m.AutomationsView })),
);
const ProjectsView = lazy(() =>
  import('./components/projects/ProjectsView').then((m) => ({ default: m.ProjectsView })),
);
const CalendarView = lazy(() =>
  import('./components/calendar/CalendarView').then((m) => ({ default: m.CalendarView })),
);
const ProposalsView = lazy(() =>
  import('./components/proposals/ProposalsView').then((m) => ({ default: m.ProposalsView })),
);
const MemoryView = lazy(() =>
  import('./components/memory/MemoryView').then((m) => ({ default: m.MemoryView })),
);
const TaskPage = lazy(() => import('./components/tasks/TaskPage').then((m) => ({ default: m.TaskPage })));
const MetricsView = lazy(() =>
  import('./components/metrics/MetricsView').then((m) => ({ default: m.MetricsView })),
);

// Ogni quanto si riprova a controllare una conversazione che né l'elenco né la cronologia hanno confermato
const CHECK_RETRY_MS = 3000;

function MainLayout() {
  const appName = useAssistantName();
  const route = useRoute();
  const currentView = route.view;
  const pendingProposals = usePendingProposals();
  const unreadWatches = useUnreadWatches();
  const {
    threads,
    isLoadingThreads,
    isBackendHealthy,
    error: threadError,
    setError: setThreadError,
    loadThreads,
    refreshAfterTurn,
    registerThread,
    forgetThread,
    isKnownThread,
    isMissingThread,
    markEmpty,
    deleteThread,
    deleteAllThreads,
  } = useThreads();

  // Conversazione della chat: quella della URL. Sulle altre viste resta l'ultima aperta, così "Chat" ci torna e lo stream
  // in corso non si ricarica. Una che non esiste più (eliminata, o un link vecchio) vale come una conversazione nuova.
  const urlThreadId = route.view === 'chat' ? route.threadId : null;
  const isUrlThreadMissing = urlThreadId !== null && isMissingThread(urlThreadId);
  const [lastChatThreadId, setLastChatThreadId] = useState<string | null>(urlThreadId);
  if (route.view === 'chat' && lastChatThreadId !== urlThreadId) setLastChatThreadId(urlThreadId);
  const shownThreadId = route.view === 'chat' ? urlThreadId : lastChatThreadId;
  const currentThreadId = shownThreadId !== null && isMissingThread(shownThreadId) ? null : shownThreadId;

  // La URL di una conversazione che non c'è torna alla pagina iniziale senza lasciare la voce morta nella cronologia
  useEffect(() => {
    if (isUrlThreadMissing) navigate(HOME, { replace: true });
  }, [isUrlThreadMissing]);

  // Le modalità e il livello mostrati: stanno qui perché la chat si smonta passando a un'altra vista
  const choices = useConversationChoices(currentThreadId);

  // Il primo messaggio dà l'id alla conversazione nuova: / diventa /c/<id> al posto della voce corrente, così
  // indietro non riporta a una chat vuota
  const handleThreadCreated = useCallback(
    (threadId: string, firstMessage: string, incognito?: boolean) => {
      registerThread(threadId, firstMessage, true, incognito);
      navigate({ view: 'chat', threadId }, { replace: true });
    },
    [registerThread],
  );

  const {
    currentMessages,
    currentTasks,
    savedHistory,
    isIncognitoThread,
    queuedMessages,
    handleRemoveQueued,
    currentThreadTitle,
    threadLevel,
    threadModel,
    setThreadLevel,
    isLoadingChat,
    isPaused,
    chatError,
    clearChatError,
    handleSendMessage,
    handleRegenerateMessage,
    handleEditPrompt,
    handleSwitchVersion,
    handleStop,
    handlePause,
    handleResume,
    loadThreadHistory,
    handleApprovalResolved,
    diagnostics,
  } = useChat(currentThreadId, handleThreadCreated, refreshAfterTurn, forgetThread, choices);

  // Senza l'elenco, di una URL non si sa se sia una conversazione salvata o un incognito ricaricato: finché la cronologia
  // non lo dice non ci si scrive
  const isUnverified = currentThreadId !== null && !isKnownThread(currentThreadId) && savedHistory[currentThreadId] !== 'saved';
  useEffect(() => {
    if (isUnverified && savedHistory[currentThreadId!] === 'empty') markEmpty(currentThreadId!);
  }, [isUnverified, currentThreadId, savedHistory, markEmpty]);
  useEffect(() => {
    if (!isUnverified) return;
    const timer = setInterval(() => void loadThreadHistory(currentThreadId!), CHECK_RETRY_MS);
    return () => clearInterval(timer);
  }, [isUnverified, currentThreadId, loadThreadHistory]);
  // Le conversazioni in incognito non si elencano: servono solo a tenere aperta la loro URL
  const listedThreads = threads.filter((t) => !t.incognito);

  // Dove porta ogni vista: la chat riapre l'ultima conversazione
  const routeForView = (view: AppView): Route => (view === 'chat' ? { view, threadId: currentThreadId } : viewRoute(view));
  const openThread = (threadId: string) => {
    setThreadError(null);
    navigate({ view: 'chat', threadId });
  };

  // Il pulsante "Nuova conversazione" e i comandi `/new` e `/clear`
  const startNewThread = () => {
    setThreadError(null);
    navigate(HOME);
    setIsMobileSidebarOpen(false);
  };

  // La conversazione nata da una proposta non è ancora nell'elenco di questa pagina: lo si rilegge prima di aprirla, o la
  // URL di una conversazione sconosciuta tornerebbe alla pagina iniziale
  const openListedThread = async (threadId: string) => {
    await loadThreads(true);
    openThread(threadId);
  };

  // Titolo della scheda: il posto, con il titolo della conversazione appena si conosce
  const threadTitle = currentThreadTitle || threads.find((t) => t.thread_id === currentThreadId)?.title;
  useEffect(() => {
    document.title = documentTitle(route.view === 'chat' ? { view: 'chat', threadId: currentThreadId } : route, threadTitle, appName);
  }, [route, currentThreadId, threadTitle, appName]);

  // Rientrati dopo una sessione finita: si rilegge ciò che il rifiuto ha lasciato vuoto. La cronologia solo se non ce n'è:
  // rileggerla toglierebbe un messaggio scritto e non arrivato
  const { restored } = useAccess();
  const seenRestored = useRef(restored);
  useEffect(() => {
    if (seenRestored.current === restored) return;
    seenRestored.current = restored;
    setThreadError(null);
    clearChatError();
    void loadThreads();
    if (currentThreadId && currentMessages.length === 0) void loadThreadHistory(currentThreadId);
  }, [restored, currentThreadId, currentMessages.length, loadThreads, loadThreadHistory, setThreadError, clearChatError]);

  // Mobile Drawers Navigation state
  const [isMobileSidebarOpen, setIsMobileSidebarOpen] = useState<boolean>(false);
  const [isMobileToolLogOpen, setIsMobileToolLogOpen] = useState<boolean>(false);
  const diagnosticsPanel = useDiagnosticsPanel();
  const [selectedMessageId, setSelectedMessageId] = useState<string | null>(null);

  // Sotto `md` le barre laterali sono cassetti fuori schermo: chiusi sono `inert` (fuori dal Tab e dagli screen reader),
  // aperti tengono il focus come una finestra modale. Da `md` in su sono sempre visibili e interattive.
  const isDesktop = useMediaQuery('(min-width: 768px)', true);
  const sidebarRef = useRef<HTMLDivElement>(null);
  const toolLogRef = useRef<HTMLDivElement>(null);
  useModalFocus(sidebarRef, { active: !isDesktop && isMobileSidebarOpen, onClose: () => setIsMobileSidebarOpen(false) });
  useModalFocus(toolLogRef, { active: !isDesktop && isMobileToolLogOpen, onClose: () => setIsMobileToolLogOpen(false) });

  // Passando a uno schermo largo i cassetti si chiudono: tornando stretti non riappaiono aperti
  useEffect(() => {
    if (!isDesktop) return;
    setIsMobileSidebarOpen(false);
    setIsMobileToolLogOpen(false);
  }, [isDesktop]);

  // Cambiando posto, anche con indietro e avanti del browser, i cassetti si chiudono: la cronologia ha solo i posti
  const routeUrl = formatRoute(route);
  useEffect(() => {
    setIsMobileSidebarOpen(false);
    setIsMobileToolLogOpen(false);
  }, [routeUrl]);

  // Reset selected message when thread changes
  useEffect(() => {
    setSelectedMessageId(null);
  }, [currentThreadId]);

  const activeError = threadError || chatError;
  const clearErrors = () => {
    setThreadError(null);
    clearChatError();
  };

  return (
    <div className="flex h-dvh w-screen bg-bg text-fg overflow-hidden font-sans relative transition-colors duration-300">
      {/* Ambient Animated Glow Background (behind all glass panels) */}
      <AmbientBackground />

      {/* Mobile Backdrop Overlay */}
      {(isMobileSidebarOpen || isMobileToolLogOpen) && (
        <div
          onClick={() => {
            setIsMobileSidebarOpen(false);
            setIsMobileToolLogOpen(false);
          }}
          className="fixed inset-0 bg-bg/80 backdrop-blur-md z-40 md:hidden transition-opacity duration-300"
        />
      )}

      {/* Left Sidebar: Threads & Navigation (Responsive Drawer) */}
      <div
        ref={sidebarRef}
        inert={!isDesktop && !isMobileSidebarOpen}
        className={`fixed md:relative inset-y-0 left-0 z-50 md:z-auto transform ${
          isMobileSidebarOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'
        } transition-transform duration-300 ease-in-out flex shrink-0`}
      >
        <ThreadList
          threads={listedThreads}
          currentThreadId={currentThreadId}
          onSelectThread={(id) => {
            openThread(id);
            setIsMobileSidebarOpen(false);
          }}
          onNewThread={startNewThread}
          onDeleteThread={deleteThread}
          onDeleteAllThreads={deleteAllThreads}
          onRefresh={() => {
            loadThreads();
            if (currentThreadId) loadThreadHistory(currentThreadId);
          }}
          isLoading={isLoadingThreads}
          isBackendHealthy={isBackendHealthy}
          onCloseMobile={() => setIsMobileSidebarOpen(false)}
          currentView={currentView === 'task' ? 'chat' : currentView}
          pendingProposals={pendingProposals}
          unreadWatches={unreadWatches}
          viewHref={(v) => formatRoute(routeForView(v))}
          onViewChange={(v) => {
            navigate(routeForView(v));
            setIsMobileSidebarOpen(false);
          }}
        />
      </div>

      {/* Area centrale: la chat o una delle viste, l'unico <main> della pagina */}
      <main className="flex-1 min-w-0 flex">
        {/* Il titolo dell'app sta qui e non nella barra laterale: su mobile, chiusa, è inert e il titolo sparirebbe con lei */}
        <h1 className="sr-only">{appName}</h1>
        {currentView === 'chat' ? (
          <Chat
            onNewThread={startNewThread}
            currentThreadId={currentThreadId}
            currentThreadTitle={threadTitle}
            threadLevel={threadLevel}
            threadModel={threadModel}
            onThreadLevelSaved={setThreadLevel}
            incognitoThread={isIncognitoThread}
            choices={choices}
            unverified={isUnverified}
            onThreadModesSaved={() => void loadThreads(true)}
            messages={currentMessages}
            taskSummaries={currentTasks}
            queuedMessages={queuedMessages}
            onRemoveQueued={handleRemoveQueued}
            onSendMessage={handleSendMessage}
            onRegenerate={handleRegenerateMessage}
            onAnswerLocally={(id: string, provider: string) => handleRegenerateMessage(id, undefined, { provider })}
            onRedoWithProvider={(id, redo) => handleRegenerateMessage(id, undefined, redo)}
            onEditPrompt={handleEditPrompt}
            onSwitchVersion={handleSwitchVersion}
            onStop={handleStop}
            onPause={handlePause}
            onResume={handleResume}
            onApprovalResolved={handleApprovalResolved}
            onTaskFinished={() => currentThreadId && void loadThreadHistory(currentThreadId)}
            onCallTurn={(threadId, words) => {
              if (threadId === currentThreadId) void loadThreadHistory(threadId);
              else handleThreadCreated(threadId, words);
            }}
            onOpenNewThread={(threadId, title) => {
              // Una conversazione nata dal riepilogo non ha ancora messaggi: l'elenco del backend non la porta, la si registra qui
              registerThread(threadId, title, false);
              openThread(threadId);
            }}
            isPaused={isPaused}
            isLoading={isLoadingChat}
            error={activeError}
            onClearError={clearErrors}
            onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)}
            onOpenMobileToolLog={() => {
              diagnosticsPanel.reveal();
              setIsMobileToolLogOpen(true);
            }}
            onInspectMessage={(msgId) => {
              setSelectedMessageId(msgId);
              diagnosticsPanel.reveal();
              setIsMobileToolLogOpen(true);
            }}
          />
        ) : currentView === 'automations' ? (
          <LazyBoundary title="Errore nella vista automazioni">
            <AutomationsView
              initialArtifactId={route.view === 'automations' ? route.artifactId ?? null : null}
              openWatches={route.view === 'automations' && route.tab === 'watches'}
              unreadWatches={unreadWatches}
              onClearInitialRoute={() => navigate(viewRoute('automations'), { replace: true })}
              onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)}
              onOpenConversation={(threadId) => {
                // Quella già aperta non si ricarica da sola tornandoci
                if (threadId === currentThreadId) void loadThreadHistory(threadId);
                void openListedThread(threadId);
              }}
              onApprovalResolved={(requestId, action, res) => {
                // Solo la conversazione aperta va fatta riprendere qui: le altre si rileggono quando si aprono
                if (res.thread_id === currentThreadId) void handleApprovalResolved(requestId, action, res);
              }}
            />
          </LazyBoundary>
        ) : currentView === 'proposals' ? (
          <LazyBoundary title="Errore nella vista proposte">
            <ProposalsView
              onOpenConversation={(threadId) => void openListedThread(threadId)}
              onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)}
            />
          </LazyBoundary>
        ) : currentView === 'memory' ? (
          <LazyBoundary title="Errore nella vista memoria">
            <MemoryView
              threads={listedThreads}
              onOpenThread={openThread}
              onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)}
            />
          </LazyBoundary>
        ) : route.view === 'projects' ? (
          <LazyBoundary title="Errore nella vista progetti">
            <ProjectsView
              slug={route.slug}
              tab={route.tab}
              onOpenConversation={(threadId) => void openListedThread(threadId)}
              onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)}
            />
          </LazyBoundary>
        ) : route.view === 'task' ? (
          <LazyBoundary title="Errore nella pagina dell'attività">
            <TaskPage key={route.taskId} taskId={route.taskId} onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)} />
          </LazyBoundary>
        ) : currentView === 'metrics' ? (
          <LazyBoundary title="Errore nella vista metriche">
            <MetricsView onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)} />
          </LazyBoundary>
        ) : (
          <LazyBoundary title="Errore nella vista calendario">
            <CalendarView
              initialEventUid={route.view === 'calendar' ? route.eventUid : null}
              onClearInitialEvent={() => navigate(viewRoute('calendar'), { replace: true })}
              onOpenMobileSidebar={() => setIsMobileSidebarOpen(true)}
            />
          </LazyBoundary>
        )}
      </main>

      {/* Right Sidebar: Tool & Plan Log (Responsive Drawer), solo nella chat */}
      {currentView === 'chat' && (
        <div
          ref={toolLogRef}
          inert={!isDesktop && !isMobileToolLogOpen}
          className={`fixed md:relative inset-y-0 right-0 z-50 md:z-auto transform ${
            isMobileToolLogOpen ? 'translate-x-0' : 'translate-x-full md:translate-x-0'
          } transition-transform duration-300 ease-in-out flex shrink-0`}
        >
          <ToolLog
            toolUsed={diagnostics.activeTool}
            planSteps={diagnostics.activePlan}
            planStructure={diagnostics.activePlanStructure}
            executionTrace={diagnostics.activeExecutionTrace}
            rollbackTrace={diagnostics.activeRollbackTrace}
            mode={diagnostics.activeMode}
            webPrefetch={diagnostics.activeWebPrefetch}
            currentThreadId={currentThreadId}
            isOpen={diagnosticsPanel.open}
            onToggle={diagnosticsPanel.toggle}
            onCloseMobile={() => setIsMobileToolLogOpen(false)}
            messages={currentMessages}
            selectedMessageId={selectedMessageId}
            onSelectMessageId={setSelectedMessageId}
            onApprovalResolved={handleApprovalResolved}
          />
        </div>
      )}
    </div>
  );
}


/** Il nome dell'assistente, letto una volta per tutta l'interfaccia. */
function NamedLayout() {
  return (
    <AssistantNameContext.Provider value={useLoadAssistantName()}>
      <MainLayout />
    </AssistantNameContext.Provider>
  );
}

export function App() {
  return (
    <ErrorBoundary title="Errore nell'applicazione">
      <ThemeProvider>
        <AuthGate>
          <NamedLayout />
        </AuthGate>
      </ThemeProvider>
    </ErrorBoundary>
  );
}

export default App;
